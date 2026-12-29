"""Shadow-only EV session recording through the coordinator cycle (#3546).

Synthetic data only. Each minute is one cycle: ``_sample`` (the quarter
energy) and ``record_ev_connection`` (the connected value of the cycle).
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import ServiceRegistry
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.ev.connection import ConnectionTracker
from custom_components.alpha_ems_manager.ems.ev.sessions import (
    MAX_SESSIONS,
    ChargeSession,
    merge_sessions,
    open_run_to_payload,
    sessions_to_payload,
)
from custom_components.alpha_ems_manager.quarter import (
    EvCounterTracker,
    QuarterAccumulator,
    sanitize_ev_w,
)

from .conftest import EV_POWER, HOUSE_LOAD, set_sensor


async def _setup(hass, setup_integration, monkeypatch):
    await hass.async_block_till_done()
    coordinator = setup_integration.runtime_data
    coordinator.config = dataclasses.replace(
        coordinator.config, ev_power_entity=EV_POWER, ev_energy_added_entity=None
    )
    tz = dt_util.get_default_time_zone()
    coordinator._ev_accumulator = QuarterAccumulator(tz, sanitizer=sanitize_ev_w)
    coordinator._accumulator = QuarterAccumulator(tz)
    coordinator._ev_counter = EvCounterTracker()
    coordinator._ev_registered_kwh = {}
    coordinator.svc = AsyncMock()
    monkeypatch.setattr(ServiceRegistry, "async_call", coordinator.svc)
    coordinator._ev_session_store.async_save_sessions = AsyncMock()
    return coordinator, datetime(2026, 6, 2, 9, 50, tzinfo=tz)


def _cycles(hass, coordinator, start, minutes, power_w, connected):
    """One cycle per minute; ``power_w``/``connected`` take the minute offset."""
    set_sensor(hass, HOUSE_LOAD, "500", "W")
    for minute in range(minutes + 1):
        set_sensor(hass, EV_POWER, str(power_w(minute)), "W")
        moment = start + timedelta(minutes=minute)
        coordinator._sample(moment)
        coordinator.record_ev_connection(moment, connected(minute))


# Offsets from 09:50: plug-in at 10:00 (+10), charge 10:00-11:00 (+10..+70),
# unplug at 12:00 (+130).
def _power(minute):
    return 3000 if 10 <= minute < 70 else 0


async def test_plug_charge_unplug_gives_one_complete_session(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-1/AC-2/AC-7: first stored with unknown window, then completed."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    conn = lambda m: m >= 10 and m < 130  # noqa: E731
    # Not connected at 09:50..09:59 so the plug-in time is known.
    _cycles(hass, coordinator, start, 100, _power, conn)
    (early,) = coordinator.ev_sessions
    assert early.kwh == pytest.approx(3.0, abs=0.1)
    assert early.available_min is None  # run first, unplug later
    assert early.plug_in == start + timedelta(minutes=10)
    _cycles(hass, coordinator, start + timedelta(minutes=101), 40, _power_zero, _unp)
    (session,) = coordinator.ev_sessions
    assert session.start == early.start
    assert session.plug_in == start + timedelta(minutes=10)
    assert session.unplug == start + timedelta(minutes=130)
    assert session.available_min == pytest.approx(120.0)
    assert session.charging_min == pytest.approx(60.0)
    assert session.kwh == pytest.approx(3.0, abs=0.1)
    coordinator.svc.assert_not_called()


def _power_zero(minute):
    return 0


def _unp(minute):
    # Continues from +101: connected until +130, then unplugged.
    return (101 + minute) < 130


async def test_save_only_when_changed(hass, setup_integration, monkeypatch) -> None:
    """AC-5: no save while nothing changes; the list stays bounded."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    conn = lambda m: 10 <= m < 130  # noqa: E731
    _cycles(hass, coordinator, start, 100, _power, conn)
    # The registered kWh is part of the saved payload (#4205): the settling
    # refresh prunes the synthetic past day, so let that change be saved first.
    await hass.async_block_till_done()
    coordinator.record_ev_connection(start + timedelta(minutes=100), True)
    await hass.async_block_till_done()
    saves = coordinator._ev_session_store.async_save_sessions
    count = saves.await_count
    assert 0 < count < 10  # not one save per cycle (101 cycles)
    coordinator.record_ev_connection(start + timedelta(minutes=100, seconds=1), True)
    coordinator.record_ev_connection(start + timedelta(minutes=100, seconds=2), True)
    await hass.async_block_till_done()
    assert saves.await_count == count
    many = [
        ChargeSession(datetime(2026, 1, 1) + timedelta(hours=i), 0, 0, 1.0, 1.0, "w")
        for i in range(MAX_SESSIONS + 10)
    ]
    assert len(merge_sessions([], many)) == MAX_SESSIONS


async def test_unknown_connection_closes_no_window(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-4: unknown never closes or invents a window."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    conn = lambda m: None  # noqa: E731
    _cycles(hass, coordinator, start, 100, _power, conn)
    assert coordinator._ev_tracker.windows == []
    (session,) = coordinator.ev_sessions
    assert session.plug_in is None and session.unplug is None
    assert session.available_min is None


async def test_restart_keeps_plug_in_through_snapshot(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-3: with the snapshot the plug-in survives; without it it is unknown."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    conn = lambda m: m >= 10  # noqa: E731
    _cycles(hass, coordinator, start, 20, _power, conn)
    snapshot = coordinator._ev_tracker.snapshot()
    plug_in = start + timedelta(minutes=10)

    with_snapshot = ConnectionTracker.from_snapshot(snapshot)
    assert with_snapshot.open_window().plug_in == plug_in
    # Same store: the saved payload carries the tracker and loads back.
    store = coordinator._ev_session_store
    store.async_load = AsyncMock(return_value=sessions_to_payload([], snapshot))
    _, loaded = await store.async_load_state()
    assert loaded == snapshot
    store.async_load = AsyncMock(return_value=sessions_to_payload([]))
    assert await store.async_load_state() == ([], None)
    without = ConnectionTracker.from_snapshot(None)
    without.observe(start + timedelta(minutes=30), True)
    assert without.open_window().plug_in is None


async def test_unreadable_store_loads_empty(
    hass, setup_integration, monkeypatch
) -> None:
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    coordinator._ev_session_store.async_load = AsyncMock(side_effect=OSError("x"))
    assert await coordinator._ev_session_store.async_load_state() == ([], None)


def test_merge_never_lets_unknown_window_overwrite_known() -> None:
    t = datetime(2026, 1, 1, 10, 0)
    known = ChargeSession(t, 3, 10, 2.0, 1.0, "winter", available_min=90.0)
    unknown = ChargeSession(t, 3, 10, 2.5, 1.0, "winter")
    assert merge_sessions([known], [unknown])[0].available_min == 90.0
    assert merge_sessions([unknown], [known])[0].available_min == 90.0
    assert merge_sessions([unknown], [unknown])[0].kwh == 2.5


def test_payload_tracker_key_optional() -> None:
    assert "tracker" not in sessions_to_payload([])
    assert sessions_to_payload([], {"connected": True})["tracker"] == {
        "connected": True
    }


def test_runner_feeds_connected_value_from_read_ev_state(monkeypatch) -> None:
    """The runner hands the cycle's connected value to the coordinator."""
    calls = []
    monkeypatch.setattr(
        ems_runner, "ev_options", lambda c: {"ev_planning_enabled": True}
    )
    monkeypatch.setattr(
        ems_runner,
        "read_ev_state",
        lambda *a: ems_runner.EvState(True, connected_source="ev_state_entity"),
    )
    coordinator = SimpleNamespace(
        data=None,
        hass=None,
        ev_charge_now=False,
        record_ev_connection=lambda now, value, *rest: calls.append((now, value)),
    )
    now = datetime(2026, 6, 2, 10, 0)
    inputs = SimpleNamespace(
        problem=SimpleNamespace(steps=4, step_h=0.25),
    )
    ems_runner.ShadowRunner()._with_ev(coordinator, now, inputs)
    assert calls == [(now, True)]


async def test_closed_session_carries_power_profile_and_minutes_to_90(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-1/AC-2: profile from the run's samples; 90 % reached 40 minutes in."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    set_sensor(hass, HOUSE_LOAD, "500", "W")
    for minute in range(101):
        watts = _power(minute)
        set_sensor(hass, EV_POWER, str(watts), "W")
        moment = start + timedelta(minutes=minute)
        coordinator._sample(moment)
        # 3 kW for 10..39, 6 kW for 40..69; SoC 50 % rising to 91 % at +50.
        kw = 6.0 if 40 <= minute < 70 else watts / 1000.0
        soc = 50.0 + (minute - 10) if 10 <= minute < 70 else None
        coordinator.record_ev_connection(moment, minute >= 10, kw, soc)
    (session,) = coordinator.ev_sessions
    assert session.power_max_kw == 6.0
    assert session.power_avg_kw == pytest.approx(4.5)
    assert session.power_p10_kw == pytest.approx(3.0)
    assert session.minutes_to_90pct == pytest.approx(40.0)
    saved = coordinator._ev_session_store.async_save_sessions
    assert saved.await_args is None or all(
        s.power_max_kw in (None, 6.0) for s in saved.await_args.args[0]
    )


async def test_minutes_to_90_stays_none_when_soc_never_crosses(
    hass, setup_integration, monkeypatch
) -> None:
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    set_sensor(hass, HOUSE_LOAD, "500", "W")
    for minute in range(101):
        set_sensor(hass, EV_POWER, str(_power(minute)), "W")
        moment = start + timedelta(minutes=minute)
        coordinator._sample(moment)
        soc = 40.0 + 0.5 * minute if minute >= 10 else None
        coordinator.record_ev_connection(moment, True, _power(minute) / 1000.0, soc)
    (session,) = coordinator.ev_sessions
    assert session.power_avg_kw == pytest.approx(3.0)
    assert session.minutes_to_90pct is None


async def test_session_without_power_readings_has_no_profile(
    hass, setup_integration, monkeypatch
) -> None:
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    _cycles(hass, coordinator, start, 100, _power, lambda m: m >= 10)
    (session,) = coordinator.ev_sessions
    assert session.power_avg_kw is None and session.minutes_to_90pct is None


def test_runner_passes_healthy_power_and_soc_to_the_recording() -> None:
    """The runner hands the cycle's healthy readings to the coordinator."""
    import asyncio
    from dataclasses import replace
    from unittest.mock import MagicMock

    from . import test_ev_shadow as t

    real = ems_runner.read_ev_state
    states = iter(
        [
            {"power_kw": 7.0, "power_health": "ok", "soc": 55.0, "soc_health": "ok"},
            {
                "power_kw": 7.0,
                "power_health": "stale",
                "soc": 56.0,
                "soc_health": "stale",
            },
        ]
    )

    def fake(hass, options, now):
        return replace(real(hass, options, now), connected=True, **next(states))

    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(ems_runner, "read_ev_state", fake)
        t._fixed_side_plan(mp, 3.0)
        coord = t._coord(options={**t.OPTS, "ev_power_min_w": 1400.0})
        coord.record_ev_connection = MagicMock()
        for _ in range(2):
            asyncio.run(coord.ems_shadow.async_run(coord, t.NOW, t._view()))
    finally:
        mp.undo()
    calls = [c.args for c in coord.record_ev_connection.call_args_list]
    assert calls == [(t.NOW, True, 7.0, 55.0), (t.NOW, True, None, None)]
    # Only the healthy reading reaches the per-quarter charger power sample.
    assert list(coord.ems_shadow.plan_execution._ev_power.values()) == [(7.0, 1)]


PLAN = {
    "kwh": 7.75,
    "avg_kw": 7.75,
    "max_kw": 11.0,
    "start": "2026-06-02T10:30:00",
    "end": "2026-06-02T11:45:00",
    "duration_min": 60.0,
    "cost_eur": 1.3,
    "kwh_per_pct": 1.1,
    "kwh_per_pct_source": "model",
    "plan_source": "side",
    "unknown_reason": None,
}
PLAN_B = {**PLAN, "kwh": 9.0}


async def test_note_ev_plan_first_plan_wins_and_attaches(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-1, AC-4, AC-11: one snapshot per window; pending and stored carry it."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    plug = start + timedelta(minutes=10)
    conn = lambda m: 10 <= m < 130  # noqa: E731
    set_sensor(hass, HOUSE_LOAD, "500", "W")
    for minute in range(101):
        set_sensor(hass, EV_POWER, str(_power(minute)), "W")
        moment = start + timedelta(minutes=minute)
        coordinator._sample(moment)
        coordinator.record_ev_connection(moment, conn(minute))
        if minute == 12:
            coordinator.note_ev_plan(PLAN)
        if minute == 14:
            coordinator.note_ev_plan(PLAN_B)
        if minute == 12:
            assert coordinator._ev_plan_snapshots == {plug.isoformat(): PLAN}
    assert coordinator._ev_plan_snapshots == {}  # consumed
    (stored,) = coordinator.ev_sessions
    (pending,) = coordinator._ev_pending
    assert stored.plan == PLAN and pending.plan == PLAN
    _cycles(hass, coordinator, start + timedelta(minutes=101), 40, _power_zero, _unp)
    (stored,) = coordinator.ev_sessions
    assert stored.unplug is not None and stored.plan == PLAN
    assert coordinator._ev_pending == []
    coordinator.svc.assert_not_called()


async def test_note_ev_plan_unknown_plug_in_or_closed_window(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-2: nothing stored, nothing raised."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    coordinator.note_ev_plan(PLAN)  # no window at all
    coordinator.record_ev_connection(start, True)  # tracker started connected
    assert coordinator._ev_tracker.open_window().plug_in is None
    coordinator.note_ev_plan(PLAN)
    coordinator.record_ev_connection(start + timedelta(minutes=1), False)
    coordinator.note_ev_plan(PLAN)
    coordinator.note_ev_plan(None)
    assert coordinator._ev_plan_snapshots == {}


async def test_unmatched_snapshot_stays_and_is_bounded(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-5: kept without a session; evicted only by the EV_PENDING_LIMIT bound."""
    from custom_components.alpha_ems_manager.coordinator import EV_PENDING_LIMIT

    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    coordinator.record_ev_connection(start, False)
    first = None
    for i in range(EV_PENDING_LIMIT + 3):
        plug = start + timedelta(minutes=10 * (i + 1))
        coordinator.record_ev_connection(plug, True)
        coordinator.note_ev_plan(PLAN)
        first = first or plug.isoformat()
        assert first in coordinator._ev_plan_snapshots or i >= EV_PENDING_LIMIT
        coordinator.record_ev_connection(plug + timedelta(minutes=5), False)
    keys = list(coordinator._ev_plan_snapshots)
    assert len(keys) == EV_PENDING_LIMIT
    assert first not in keys


async def test_restart_attaches_stored_snapshot(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-7: after async_prepare a stored snapshot lands on the folded session."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    plug = start + timedelta(minutes=10)
    tracker = ConnectionTracker()
    tracker.observe(start, False)
    tracker.observe(plug, True)
    payload = sessions_to_payload([], tracker.snapshot(), {plug.isoformat(): PLAN})
    coordinator._ev_plan_snapshots = {}
    coordinator._ev_session_store.async_load = AsyncMock(return_value=payload)
    await coordinator.async_prepare()
    # The store drops unknown (None) values on load (sanitize_plan).
    loaded = {k: v for k, v in PLAN.items() if v is not None}
    assert coordinator._ev_plan_snapshots == {plug.isoformat(): loaded}
    conn = lambda m: m >= 10  # noqa: E731
    _cycles(hass, coordinator, start, 100, _power, conn)
    (session,) = coordinator.ev_sessions
    assert session.plan == loaded
    assert coordinator._ev_plan_snapshots == {}


def test_runner_hands_side_plan_to_coordinator_as_plan_dict(monkeypatch) -> None:
    """The runner converts the raw side plan; the coordinator gets the dict."""
    notes = []
    options = {"ev_battery_kwh": 60.0, "ev_charge_efficiency": 0.9}
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: options)
    runner = ems_runner.ShadowRunner()
    monkeypatch.setattr(runner, "_learned_kwh_per_pct", lambda c, o: None)
    at = datetime(2026, 6, 2, 10, 0)
    runner._ev_spec = SimpleNamespace(step_hours=0.25)
    runner._ev_side = ((0.0, 4.0, 11.0), (0.3, 0.1, 0.2))
    runner._ev_plan = (at, runner._ev_side[0])
    coordinator = SimpleNamespace(note_ev_plan=notes.append)
    runner._note_ev_plan_snapshot(coordinator)
    (plan,) = notes
    assert set(plan) == set(PLAN) | {"start_plan"}
    assert [(e["kwh"], e["price"]) for e in plan["start_plan"]] == [
        (0.0, 0.3),
        (1.0, 0.1),
        (2.75, 0.2),
    ]
    assert plan["start_plan"][1]["slot"] == (at + timedelta(minutes=15)).isoformat()
    assert plan["start"] == (at + timedelta(minutes=15)).isoformat()
    assert plan["kwh"] == pytest.approx(3.75)
    assert plan["kwh_per_pct"] == pytest.approx(60.0 / 100 / 0.9)
    assert plan["kwh_per_pct_source"] == "model"
    monkeypatch.setattr(runner, "_learned_kwh_per_pct", lambda c, o: 1.2)
    runner._note_ev_plan_snapshot(coordinator)
    assert (
        notes[1]["kwh_per_pct"] == 1.2 and notes[1]["kwh_per_pct_source"] == "learned"
    )
    runner._ev_side = None
    runner._note_ev_plan_snapshot(coordinator)
    assert len(notes) == 2


async def test_ev_open_run_is_a_pure_read_only_view(
    hass, setup_integration, monkeypatch
) -> None:
    """#4208: the open run is reported without touching any stored state."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    assert coordinator.ev_open_run() is None
    # Still charging at the last cycle: the run is open, nothing is recorded.
    _cycles(hass, coordinator, start, 50, _power, lambda m: m >= 10)
    sessions = list(coordinator.ev_sessions)
    samples = list(coordinator._ev_samples)
    folded = coordinator._ev_folded_until
    key = coordinator._ev_payload_key()
    run = coordinator.ev_open_run()
    assert run is not None
    assert run.kwh > 0
    assert run.start == start + timedelta(minutes=10)
    assert coordinator.ev_open_run() == run  # repeatable
    assert coordinator.ev_sessions == sessions
    assert coordinator._ev_samples == samples
    assert coordinator._ev_folded_until == folded
    assert coordinator._ev_payload_key() == key
    coordinator.svc.assert_not_called()
    # Charging stopped: the run closes and no run is open any more.
    _cycles(hass, coordinator, start + timedelta(minutes=51), 40, _power_zero, _unp)
    assert coordinator.ev_open_run() is None


async def test_shadow_actual_reads_the_real_coordinator_open_run(
    hass, setup_integration, monkeypatch
) -> None:
    """#4208: through the real ``ev_open_run`` hook of a real coordinator."""
    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    _cycles(hass, coordinator, start, 50, _power, lambda m: m >= 10)
    run = coordinator.ev_open_run()
    assert run is not None
    old = ChargeSession(start - timedelta(days=2), 0, 9, 0.6, 1.0, "w")
    coordinator.ev_sessions = [old]
    coordinator.price_history = {
        run.start + timedelta(minutes=15 * i): 0.20 for i in range(len(run.quarter_kwh))
    }
    now = start + timedelta(minutes=50)
    # Only the EV state read is stubbed (a healthy power sensor); the open-run
    # hook and the ChargeSession it returns are the coordinator's own.
    monkeypatch.setattr(
        ems_runner,
        "read_ev_state",
        lambda *a: SimpleNamespace(energy_kwh=None, power_health="ok"),
    )
    actual = ems_runner.ShadowRunner._shadow_actual(coordinator, now)
    assert actual["kwh"] == pytest.approx(run.kwh, abs=1e-3)
    assert actual["kwh"] > 2 * old.kwh
    assert actual["quarters"] == len(run.quarter_kwh)
    assert actual["cost_basis"] == "weighted"
    assert actual["cost_eur"] == pytest.approx(run.kwh * 0.20, abs=1e-3)
    assert coordinator.ev_sessions == [old]


async def test_registered_kwh_saved_and_restored(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-1/AC-4: accumulation is saved, and a restart restores it."""
    from datetime import date

    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    saves = coordinator._ev_session_store.async_save_sessions
    coordinator._ev_registered_kwh = {date(2026, 6, 2): 3.0}
    coordinator._ev_saved_payload = coordinator._ev_payload_key()
    base = coordinator._ev_payload_key()
    coordinator._ev_registered_kwh[date(2026, 6, 2)] = 3.004
    assert coordinator._ev_payload_key() == base  # under 0.01 kWh: same key
    coordinator._ev_registered_kwh[date(2026, 6, 2)] = 3.02
    assert coordinator._ev_payload_key() != base
    before = saves.await_count
    coordinator.record_ev_connection(start, False)
    await hass.async_block_till_done()
    assert saves.await_count == before + 1
    assert saves.await_args.args[3] == {date(2026, 6, 2): 3.02}
    coordinator.record_ev_connection(start + timedelta(seconds=1), False)
    await hass.async_block_till_done()
    assert saves.await_count == before + 1  # unchanged: no extra save

    store = coordinator._ev_session_store
    fresh = dt_util.utcnow() - timedelta(seconds=30)
    payload = sessions_to_payload(
        [], None, None, {dt_util.now().date(): 4.5, date(2000, 1, 1): 9.0}, fresh
    )
    store.async_load = AsyncMock(return_value=payload)
    await coordinator.async_prepare()
    assert coordinator._ev_registered_kwh == {dt_util.now().date(): 4.5}
    assert coordinator.ev_counter_reconciliation()["registered_kwh_today"] == 4.5

    stale = sessions_to_payload(
        [], None, None, {dt_util.now().date(): 4.5}, fresh - timedelta(hours=1)
    )
    store.async_load = AsyncMock(return_value=stale)
    await coordinator.async_prepare()
    assert coordinator._ev_registered_kwh == {}

    store.async_load = AsyncMock(side_effect=OSError("x"))
    await coordinator.async_prepare()
    assert coordinator._ev_registered_kwh == {}


async def test_start_plan_is_frozen_for_the_session_and_capped(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-1, AC-2: the first start plan is kept (cut to 96); a replan is ignored."""
    from custom_components.alpha_ems_manager.ems.ev.plan_compare import (
        start_plan_from_side,
    )

    coordinator, start = await _setup(hass, setup_integration, monkeypatch)
    at = datetime(2026, 6, 2, 10, 0)
    first = start_plan_from_side([1.0] * 120, [0.2] * 120, at, 0.25)
    assert len(first) == 96
    replan = start_plan_from_side([4.0] * 10, [0.9] * 10, at, 0.25)
    set_sensor(hass, HOUSE_LOAD, "500", "W")
    for minute in range(16):
        moment = start + timedelta(minutes=minute)
        set_sensor(hass, EV_POWER, str(_power(minute)), "W")
        coordinator._sample(moment)
        coordinator.record_ev_connection(moment, minute >= 10)
        if minute == 12:
            coordinator.note_ev_plan({**PLAN, "start_plan": first})
        if minute == 14:
            coordinator.note_ev_plan({**PLAN_B, "start_plan": replan})
    snapshot = coordinator.ev_start_plan_snapshot()
    assert snapshot["start_plan"] == first and len(snapshot["start_plan"]) == 96
    assert snapshot["kwh"] == PLAN["kwh"]


# --- #5036: the open run (samples, power points, folded_until) survives a restart


def _feed_quarters(coordinator, first, kwh_list, connected=True):
    """Feed one closed EV quarter per entry, then fold (one cycle per quarter)."""
    from custom_components.alpha_ems_manager.quarter import QuarterResult

    for i, kwh in enumerate(kwh_list):
        start = first + timedelta(minutes=15 * i)
        result = QuarterResult(start, start.astimezone().date(), 0, kwh, 1.0)
        coordinator._reconcile_ev_counter(start + timedelta(minutes=15), [result])
        coordinator.record_ev_connection(
            start + timedelta(minutes=15), connected, 10.4 if kwh else None
        )


async def _restart(coordinator):
    """Save the payload the coordinator would write and reload it (a restart)."""

    saves = coordinator._ev_session_store.async_save_sessions
    args = saves.await_args.args
    payload = sessions_to_payload(
        args[0], args[1], args[2], None, None, open_run=args[4]
    )
    store = coordinator._ev_session_store
    store.async_load = AsyncMock(return_value=payload)
    coordinator._ev_samples = []
    coordinator._ev_power_points = []
    coordinator._ev_folded_until = None
    coordinator.ev_sessions = []
    await coordinator.async_prepare()
    return payload


async def _flush(hass, coordinator):
    await hass.async_block_till_done()
    return coordinator._ev_session_store.async_save_sessions


async def test_restart_mid_session(hass, setup_integration, monkeypatch) -> None:
    """AC-1: a restart after quarter 14 of 15 still gives one 39.0 kWh session."""
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    tz = dt_util.get_default_time_zone()
    first = datetime(2026, 6, 3, 3, 0, tzinfo=tz)
    _feed_quarters(coordinator, first, [2.6] * 14)
    await _flush(hass, coordinator)
    assert coordinator.ev_sessions == []
    await _restart(coordinator)
    assert len(coordinator._ev_samples) == 14
    _feed_quarters(coordinator, first + timedelta(minutes=15 * 14), [2.6, 0.0])
    sessions = coordinator.ev_sessions
    assert len(sessions) == 1
    assert sessions[0].kwh == pytest.approx(39.0)
    assert sessions[0].start == first


async def test_restart_no_double_count(hass, setup_integration, monkeypatch) -> None:
    """AC-3: a quarter fed again after the restore is not counted twice."""
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    tz = dt_util.get_default_time_zone()
    first = datetime(2026, 6, 3, 3, 0, tzinfo=tz)
    _feed_quarters(coordinator, first, [2.6] * 14)
    await _flush(hass, coordinator)
    await _restart(coordinator)
    _feed_quarters(coordinator, first + timedelta(minutes=15 * 13), [2.6])  # again
    assert sum(k for _, k in coordinator._ev_samples) == pytest.approx(14 * 2.6)
    _feed_quarters(coordinator, first + timedelta(minutes=15 * 14), [2.6, 0.0])
    assert coordinator.ev_sessions[0].kwh == pytest.approx(39.0)
    assert len(coordinator.ev_sessions) == 1


async def test_restore_drops_samples_before_folded_until(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-3: samples and points older than ``folded_until`` are not restored."""
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    tz = dt_util.get_default_time_zone()
    first = datetime(2026, 6, 3, 3, 0, tzinfo=tz)
    folded = first + timedelta(minutes=30)
    run = open_run_to_payload(
        [(first + timedelta(minutes=15 * i), 2.6) for i in range(4)],
        [(first + timedelta(minutes=15 * i), 10.4) for i in range(4)],
        folded,
    )
    coordinator._ev_session_store.async_load = AsyncMock(
        return_value=sessions_to_payload([], open_run=run)
    )
    await coordinator.async_prepare()
    assert [m for m, _ in coordinator._ev_samples] == [
        first + timedelta(minutes=30),
        first + timedelta(minutes=45),
    ]
    assert [m for m, _ in coordinator._ev_power_points] == [
        first + timedelta(minutes=30),
        first + timedelta(minutes=45),
    ]
    assert coordinator._ev_folded_until == folded


async def test_session_over_midnight_with_restart(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-6: 23:00-01:00 local, restart after the 23:45 quarter: one session."""
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    tz = dt_util.get_default_time_zone()
    first = datetime(2026, 6, 2, 23, 0, tzinfo=tz)
    _feed_quarters(coordinator, first, [2.6] * 4)
    await _flush(hass, coordinator)
    await _restart(coordinator)
    _feed_quarters(coordinator, first + timedelta(minutes=60), [2.6] * 4 + [0.0])
    assert len(coordinator.ev_sessions) == 1
    assert coordinator.ev_sessions[0].kwh == pytest.approx(20.8)
    assert coordinator.ev_sessions[0].start == first


async def test_session_over_midnight_without_restart(
    hass, setup_integration, monkeypatch
) -> None:
    """AC-7: the same 8 quarters without a restart give the same session."""
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    tz = dt_util.get_default_time_zone()
    first = datetime(2026, 6, 2, 23, 0, tzinfo=tz)
    _feed_quarters(coordinator, first, [2.6] * 8 + [0.0])
    assert len(coordinator.ev_sessions) == 1
    assert coordinator.ev_sessions[0].kwh == pytest.approx(20.8)
    assert coordinator.ev_sessions[0].start == first


async def test_open_run_saved_when_a_quarter_arrives(
    hass, setup_integration, monkeypatch
) -> None:
    """The open run triggers a save per new quarter, and not on an idle cycle."""
    coordinator, _ = await _setup(hass, setup_integration, monkeypatch)
    tz = dt_util.get_default_time_zone()
    first = datetime(2026, 6, 3, 3, 0, tzinfo=tz)
    saves = coordinator._ev_session_store.async_save_sessions
    _feed_quarters(coordinator, first, [2.6])
    await hass.async_block_till_done()
    assert saves.await_count >= 1
    assert saves.await_args.args[4]["samples"]
    count = saves.await_count
    coordinator.record_ev_connection(first + timedelta(minutes=16), True)
    await hass.async_block_till_done()
    assert saves.await_count == count
