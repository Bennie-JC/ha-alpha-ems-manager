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
