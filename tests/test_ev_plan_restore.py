"""EV side plan: restore after a restart, pinning, clearing, save-on-change."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.execution.ev_executor import (
    EV_PLAN_RESTORE_NEED_TOLERANCE_KWH,
    EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT,
)
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

from .test_ems_shadow_runner import NOW

PRICES = tuple(0.30 - 0.01 * (i % 7) for i in range(96))


def _quarters(now):
    return int((now - NOW.replace(minute=0)) / timedelta(minutes=15))


def _spec(now, need=10.0, dep_shift=0):
    # The departure step counts down with the quarters since the 10:00 plan.
    dep = max(0, 60 - _quarters(now) + dep_shift)
    return EvCharger(
        steps=96,
        plugged_in=True,
        departure_step=dep,
        required_kwh=need,
        power_min_kw=1.4,
        power_max_kw=11.0,
        efficiency=0.9,
    )


def _state(connected=True):
    return SimpleNamespace(connected=connected, delivered_kwh=None)


class _Store:
    def __init__(self):
        self.saved = []

    async def async_save(self, data):
        self.saved.append(data)


def _cycle(runner, store, now, state=None, prices=PRICES, **spec_kw):
    spec = _spec(now, **spec_kw)
    prices = prices[max(0, _quarters(now)) :]  # the series starts at this quarter
    runner._ev_spec = spec
    st = _state() if state is None else state
    plan = runner._ev_side_plan(spec, prices, st, now)
    asyncio.run(runner._persist_ev_plan(SimpleNamespace(ev_plan_store=store)))
    return plan


def _planned_runner(monkeypatch=None):
    runner, store = ShadowRunner(), _Store()
    _cycle(runner, store, NOW + timedelta(minutes=7))
    return runner, store


def _fresh(stored):
    runner = ShadowRunner()
    runner.restore_ev_plan(stored)
    return runner


def test_first_plan_is_quarter_aligned_and_saved_once():  # AC-7, AC-6
    runner, store = _planned_runner()
    at = runner._ev_side_cache[0]
    assert at.minute % 15 == 0 and at.second == 0 and at.microsecond == 0
    assert len(store.saved) == 1
    for i in range(1, 5):
        _cycle(runner, store, NOW + timedelta(minutes=7 + i))
    assert len(store.saved) == 1 and runner.ev_planner_calls == 1


def test_restore_gives_same_plan_without_planner_and_pins():  # AC-1, AC-2, AC-6
    runner, store = _planned_runner()
    first = runner._ev_side_cache
    snap = store.saved[0]
    fresh, store2 = _fresh(snap), _Store()
    now = NOW + timedelta(minutes=19)
    base = _cycle(runner, _Store(), now)
    plan = _cycle(fresh, store2, now)
    assert plan == base
    assert fresh.ev_planner_calls == 0
    assert fresh._ev_side_cache[0] == first[0]
    assert fresh._ev_plan_stored is None
    for i in range(25):
        again = _cycle(fresh, store2, now + timedelta(seconds=8 * i))
        assert again == base
    assert fresh.ev_planner_calls == 0
    assert store2.saved == []


@pytest.mark.parametrize(
    ("delta", "kept"),
    [
        (EV_PLAN_RESTORE_NEED_TOLERANCE_KWH - 0.1, True),
        (EV_PLAN_RESTORE_NEED_TOLERANCE_KWH + 0.1, False),
    ],
)
def test_need_tolerance(delta, kept):  # AC-3
    _, store = _planned_runner()
    fresh = _fresh(store.saved[0])
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10), need=10.0 + delta)
    # Kept still replans: the seeded stored total moved beyond REPLAN_NEED_KWH.
    assert fresh._ev_plan_restore_outcome == (
        "restored" if kept else "rejected:need_delta"
    )
    assert fresh.ev_planner_calls == 1


def _mutated(snap, **kw):
    return {**snap, **kw}


def test_rejections():  # AC-4
    _, store = _planned_runner()
    snap = store.saved[0]
    now = NOW + timedelta(minutes=10)
    cases = [
        (snap, {}, _state(False), now),
        (_mutated(snap, key=[1.0, 11.0, 0.9]), {}, _state(), now),
        (snap, {"dep_shift": 1}, _state(), now),
        (_mutated(snap, version=99), {}, _state(), now),
        (_mutated(snap, at="garbage"), {}, _state(), now),
        (_mutated(snap, plan="x"), {}, _state(), now),
        (snap, {}, _state(), NOW - timedelta(hours=2)),  # future snapshot
        (snap, {}, _state(), NOW + timedelta(days=3)),  # beyond the series
    ]
    for stored, spec_kw, state, t in cases:
        fresh = _fresh(stored)
        _cycle(fresh, _Store(), t, state=state, **spec_kw)
        assert fresh.ev_planner_calls == 1, stored
        assert fresh._ev_plan_stored is None


def test_rejected_plan_replans_and_overwrites_disk():  # AC-6
    _, store = _planned_runner()
    fresh, store2 = _fresh(store.saved[0]), _Store()
    _cycle(fresh, store2, NOW + timedelta(minutes=10), state=_state(False))
    assert len(store2.saved) == 1 and store2.saved[0]


def test_unplug_clears_and_saves_empty():  # AC-5
    runner, store = _planned_runner()
    runner._clear_ev_side_cache(persisted=True)
    runner._ev_spec = None
    asyncio.run(runner._persist_ev_plan(SimpleNamespace(ev_plan_store=store)))
    assert runner._ev_side_cache is None and store.saved[-1] == {}


def test_unknown_state_clears_memory_only():  # AC-5
    runner, _ = _planned_runner()
    runner._ev_plan_dirty = False
    runner._clear_ev_side_cache(persisted=False)
    assert runner._ev_side_cache is None and runner._ev_plan_dirty is False


def test_startup_without_spec_keeps_stored_plan_then_restores():  # AC-8
    _, store = _planned_runner()
    snap = store.saved[0]
    fresh, store2 = _fresh(snap), _Store()
    for _ in range(5):
        fresh._clear_ev_side_cache(persisted=True)  # spec is None, unplugged
        assert fresh._ev_plan_dirty is False
        asyncio.run(fresh._persist_ev_plan(SimpleNamespace(ev_plan_store=store2)))
    assert store2.saved == [] and fresh._ev_plan_stored == snap
    _cycle(fresh, store2, NOW + timedelta(minutes=10))
    assert fresh.ev_planner_calls == 0 and store2.saved == []


def _with_target(runner, pct):
    runner._ev_planned_target_pct = pct
    return runner


def _target_runner(pct=80.0):
    runner, store = ShadowRunner(), _Store()
    _with_target(runner, pct)
    _cycle(runner, store, NOW + timedelta(minutes=7))
    return runner, store


def test_snapshot_stores_target_and_total_need():  # #4179
    runner, store = _target_runner(80.0)
    snap = store.saved[0]
    assert snap["target_pct"] == 80.0
    assert snap["need_total_kwh"] == runner._ev_side_cache[6]
    _unknown, store2 = _target_runner(None)
    assert store2.saved[0]["target_pct"] is None


def test_car_soc_step_restores_then_replans_on_moved_need():  # #4179
    _, store = _target_runner(80.0)
    fresh = _with_target(_fresh(store.saved[0]), 80.0)
    # need halves (SoC 70 -> 75 %), far above the 1.5 kWh tolerance
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10), need=4.0)
    assert fresh.ev_planner_calls == 1  # need moved > REPLAN_NEED_KWH: replans
    assert fresh.ev_last_replan != "none"
    assert fresh._ev_plan_restore_outcome == "restored"


def test_restored_need_within_replan_threshold_is_not_replanned():  # #4179
    _, store = _target_runner(80.0)
    total = store.saved[0]["need_total_kwh"]
    fresh = _with_target(_fresh(store.saved[0]), 80.0)
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10), need=total + 0.1)
    assert fresh._ev_plan_restore_outcome == "restored"
    assert fresh.ev_planner_calls == 0


@pytest.mark.parametrize(
    ("current", "kept"),
    [
        (80.0 + EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT, True),  # equal is kept
        (80.0 - EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT, True),
        (80.0 + EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT + 0.1, False),
        (70.0, False),
    ],
)
def test_target_tolerance(current, kept):  # #4179
    _, store = _target_runner(80.0)
    fresh = _with_target(_fresh(store.saved[0]), current)
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10))
    expected = "restored" if kept else "rejected:target_changed"
    assert fresh._ev_plan_restore_outcome == expected


@pytest.mark.parametrize("stored_pct", [None, 80.0])
def test_missing_target_falls_back_to_need_compare(stored_pct):  # #4179
    _, store = _target_runner(stored_pct)
    current = None if stored_pct is not None else 80.0
    fresh = _with_target(_fresh(store.saved[0]), current)
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10), need=10.0 + 3.0)
    assert fresh._ev_plan_restore_outcome == "rejected:need_delta"


def test_legacy_snapshot_without_new_keys_restores():  # #4179
    _, store = _planned_runner()
    legacy = {
        k: v
        for k, v in store.saved[0].items()
        if k not in ("target_pct", "need_total_kwh")
    }
    fresh = _with_target(_fresh(legacy), 80.0)
    _cycle(fresh, _Store(), NOW + timedelta(minutes=10))
    assert fresh._ev_plan_restore_outcome == "restored"
    assert fresh.ev_planner_calls == 0


def test_restore_outcomes_and_log(caplog):  # #4178
    _, store = _planned_runner()
    snap = store.saved[0]
    now = NOW + timedelta(minutes=10)
    cases = [
        ("version", _mutated(snap, version=99), {}, _state(), now),
        ("malformed", _mutated(snap, at="garbage"), {}, _state(), now),
        ("malformed", _mutated(snap, at="2026-12-26T10:00:00"), {}, _state(), now),
        ("malformed", _mutated(snap, plan="x"), {}, _state(), now),
        ("clock_back", snap, {}, _state(), NOW - timedelta(hours=2)),
        ("plan_exhausted", snap, {}, _state(), NOW + timedelta(days=3)),
        ("key", _mutated(snap, key=[1.0, 11.0, 0.9]), {}, _state(), now),
        ("departure_step", snap, {"dep_shift": 1}, _state(), now),
        ("not_connected", snap, {}, _state(False), now),
        ("need_delta", snap, {"need": 14.0}, _state(), now),
    ]
    for reason, stored, spec_kw, state, t in cases:
        fresh = _fresh(stored)
        caplog.clear()
        with caplog.at_level("INFO"):
            _cycle(fresh, _Store(), t, state=state, **spec_kw)
            _cycle(fresh, _Store(), t, state=state, **spec_kw)  # consumed once
        assert fresh._ev_plan_restore_outcome == f"rejected:{reason}", reason
        lines = [r for r in caplog.records if "EV plan restore" in r.getMessage()]
        assert len(lines) == 1 and f"rejected:{reason}" in lines[0].getMessage()


def test_restored_and_empty_outcomes_log_nothing(caplog):  # #4178
    _, store = _planned_runner()
    fresh = _fresh(store.saved[0])
    assert fresh._ev_plan_restore_outcome is None
    with caplog.at_level("INFO"):
        _cycle(fresh, _Store(), NOW + timedelta(minutes=10))
    assert fresh._ev_plan_restore_outcome == "restored"
    for stored in (None, {}):
        runner = _fresh(stored)
        with caplog.at_level("INFO"):
            _cycle(runner, _Store(), NOW + timedelta(minutes=10))
        assert runner._ev_plan_restore_outcome == "empty"
    assert not [r for r in caplog.records if "EV plan restore" in r.getMessage()]


# --- session persistence (#4180) -------------------------------------------

import logging  # noqa: E402
from datetime import UTC, datetime  # noqa: E402

from custom_components.alpha_ems_manager import ems_runner  # noqa: E402
from custom_components.alpha_ems_manager.ems.ev.running import (  # noqa: E402
    EV_SESSION_RESTORE_MAX_GAP_S,
)
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (  # noqa: E402
    EvState,
)

S0 = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)  # real session start
SNOW = S0 + timedelta(hours=1)


def _session(gap=120, kwh=3.0):
    return {
        "running_since": S0.isoformat(),
        "anchor": S0.isoformat(),
        "last": (SNOW - timedelta(seconds=gap + 5)).isoformat(),
        "kwh": kwh,
        "saved_at": (SNOW - timedelta(seconds=gap)).isoformat(),
    }


def _with_ev_runner(
    monkeypatch, stored, charging=True, since=None, power_kw=0.0, price_history=None
):
    opts = {
        "ev_planning_enabled": True,
        "ev_departure_time": "23:00:00",
        "ev_required_energy_kwh": 10.0,
        "ev_power_min_w": 1400.0,
        "ev_power_max_w": 7000.0,
        "ev_control_stage": "live",
    }
    since = since or SNOW - timedelta(minutes=1)  # fresh last_changed
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: opts)
    state = EvState(
        True,
        soc=None,
        charging_now=charging,
        running_since=since if charging else None,
        power_kw=power_kw,
    )
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: state)
    runner = ShadowRunner()
    runner.restore_ev_plan(stored)
    coordinator = SimpleNamespace(
        data=None, ev_charge_now=False, hass=None, price_history=price_history
    )

    @dataclass(frozen=True)
    class P:
        steps: int = 4
        step_h: float = 0.25
        loads: tuple = ()
        max_import_kw: float | None = None
        discharge_house_only_steps: tuple | None = None

    @dataclass(frozen=True)
    class Inp:
        problem: P
        fallback_problem: object = None

    runner._cycle = lambda at=SNOW: runner._with_ev(coordinator, at, Inp(P()))
    return runner


def test_session_restored_after_restart(monkeypatch):  # AC-1, AC-2
    runner = _with_ev_runner(monkeypatch, {"session": _session()})
    runner._cycle()
    assert runner._ev_energy.kwh == pytest.approx(3.0)
    assert runner._ev_energy.anchor == S0
    assert runner._ev_delivered_kwh == pytest.approx(3.0)
    assert runner._ev_session["running_since"] == S0.isoformat()


def test_session_cost_and_kwh_continue_after_restart(monkeypatch):  # AC-2
    stored = {
        **_session(),
        "session_kwh": 4.0,
        "session_cost_eur": 1.0,
        "priced_kwh": 4.0,
        "coverage": 1.0,
    }
    runner = _with_ev_runner(monkeypatch, {"session": stored})
    runner._cycle()
    assert runner._ev_energy.session_kwh == pytest.approx(4.0)
    assert runner._ev_energy.session_cost_eur == pytest.approx(1.0)
    snap = runner._ev_session
    assert snap["session_kwh"] == pytest.approx(4.0)
    assert snap["session_cost_eur"] == pytest.approx(1.0)
    assert snap["coverage"] == 1.0
    assert runner._ev_session_figure("session_kwh") == pytest.approx(4.0)


def test_old_session_record_loads_with_defaults(monkeypatch):  # AC-4
    runner = _with_ev_runner(monkeypatch, {"session": _session()})
    runner._cycle()
    assert runner._ev_energy.kwh == pytest.approx(3.0)
    assert runner._ev_session["session_kwh"] == 0.0
    assert runner._ev_session["session_cost_eur"] == 0.0
    assert runner._ev_session["coverage"] is None


def test_malformed_session_totals_ignore_record(monkeypatch):  # AC-4
    bad = {**_session(), "session_cost_eur": "x"}
    runner = _with_ev_runner(monkeypatch, {"session": bad})
    runner._cycle()
    assert runner._ev_energy.kwh == 0.0


def test_runner_cycles_accumulate_session_cost_and_coverage(monkeypatch):  # AC-1, AC-3
    q0 = SNOW.replace(minute=0)
    # Quarter 23:00 priced, quarter 23:15 (the third cycle) unknown.
    runner = _with_ev_runner(
        monkeypatch, {}, power_kw=6.0, price_history={q0: 0.25}, since=S0
    )
    runner._cycle(SNOW)  # starts the counter
    runner._cycle(SNOW + timedelta(seconds=120))  # 6 kW * 120 s = 0.2 kWh, priced
    runner._cycle(SNOW + timedelta(minutes=16))  # capped 300 s = 0.5 kWh, unknown
    energy = runner._ev_energy
    assert energy.session_kwh == pytest.approx(0.7)
    assert energy.session_cost_eur == pytest.approx(0.2 * 0.25)
    assert energy.priced_kwh == pytest.approx(0.2)
    # The persisted dict and the diagnostics accessors carry the same figures.
    snap = runner._ev_session
    assert snap["session_kwh"] == pytest.approx(0.7)
    assert snap["session_cost_eur"] == pytest.approx(0.05)
    assert snap["coverage"] == pytest.approx(0.2 / 0.7, abs=1e-3)
    assert runner._ev_session_figure("session_kwh") == pytest.approx(0.7)
    assert runner._ev_session_figure("session_cost_eur") == pytest.approx(0.05)
    assert runner._ev_session_figure("coverage") == snap["coverage"]


def test_runner_without_prices_counts_kwh_but_no_cost(monkeypatch):  # AC-3
    runner = _with_ev_runner(monkeypatch, {}, power_kw=6.0, price_history={}, since=S0)
    runner._cycle(SNOW)
    runner._cycle(SNOW + timedelta(seconds=120))
    runner._cycle(SNOW + timedelta(minutes=16))
    assert runner._ev_energy.session_kwh == pytest.approx(0.7)
    assert runner._ev_energy.session_cost_eur == 0.0
    assert runner._ev_session["coverage"] == 0.0


def test_runner_prices_quarter_from_history():  # AC-1, AC-3
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner as R

    q = SNOW.replace(minute=0)
    coord = SimpleNamespace(price_history={q: 0.25})
    assert R._ev_session_price(coord, SNOW + timedelta(minutes=7)) == 0.25
    assert R._ev_session_price(coord, SNOW + timedelta(minutes=20)) is None
    assert R._ev_session_price(SimpleNamespace(), SNOW) is None
    bad = SimpleNamespace(price_history={q: float("nan")})
    assert R._ev_session_price(bad, SNOW) is None


def test_session_restore_keeps_running_since_for_soc_estimate(monkeypatch):  # AC-1
    runner = _with_ev_runner(monkeypatch, {"session": _session()})
    seen = []
    orig = runner._with_soc_estimate
    runner._with_soc_estimate = lambda s, o, n: (seen.append(s), orig(s, o, n))[1]
    runner._cycle()
    assert seen[0].running_since == S0
    assert seen[0].delivered_kwh == pytest.approx(3.0)


@pytest.mark.parametrize(
    ("gap", "ok"),
    [
        (EV_SESSION_RESTORE_MAX_GAP_S, True),
        (EV_SESSION_RESTORE_MAX_GAP_S + 1, False),
        (-60, False),  # saved_at in the future
    ],
)
def test_session_gap_boundary(monkeypatch, gap, ok):  # AC-3
    runner = _with_ev_runner(monkeypatch, {"session": _session(gap=gap)})
    runner._cycle()
    assert (runner._ev_energy.kwh == pytest.approx(3.0)) is ok
    assert (runner._ev_energy.anchor == S0) is ok


def test_session_ignored_when_not_charging_or_malformed_or_stale_change(
    monkeypatch,
):  # AC-3
    runner = _with_ev_runner(monkeypatch, {"session": _session()}, charging=False)
    runner._cycle()
    assert runner._ev_energy.kwh == 0.0
    assert runner._ev_session is None  # cleared: nothing runs
    bad = {**_session(), "kwh": -1}
    runner = _with_ev_runner(monkeypatch, {"session": bad})
    runner._cycle()
    assert runner._ev_energy.kwh == 0.0
    # last_changed not later than the stored start: a different session.
    runner = _with_ev_runner(monkeypatch, {"session": _session()}, since=S0)
    runner._cycle()
    assert runner._ev_energy.kwh == 0.0
    assert runner._ev_session["running_since"] == S0.isoformat()


def test_session_only_dict_is_empty_without_log_or_dirty(monkeypatch, caplog):  # AC-8
    runner = _with_ev_runner(monkeypatch, {"session": _session()})
    runner._cycle()  # session applied
    runner._ev_plan_dirty = False
    runner._ev_plan_stored = {"session": _session()}
    calls = []
    runner._restore_ev_side_cache = lambda *a: calls.append(a)
    spec = _spec(SNOW)
    with caplog.at_level(logging.INFO):
        runner._ev_side_plan(spec, PRICES[:20], _state(), SNOW)
    assert runner._ev_plan_restore_outcome == "empty"
    assert calls == [] and not caplog.records
    # The planning itself marks dirty (first plan); the restore alone did not.
    assert runner._ev_plan_stored is None


def test_wrong_version_with_plan_keys_still_rejected(caplog):  # AC-8 control
    _runner, store = _planned_runner()
    snap = dict(store.saved[0])
    snap["version"] = 99
    snap["session"] = _session()
    fresh = _fresh(snap)
    with caplog.at_level(logging.INFO):
        _cycle(fresh, _Store(), NOW + timedelta(minutes=19))
    assert fresh._ev_plan_restore_outcome == "rejected:version"
    assert any("rejected:version" in r.getMessage() for r in caplog.records)


def test_plan_restore_ignores_session_key():  # AC-5
    runner, store = _planned_runner()
    now = NOW + timedelta(minutes=19)
    base = _cycle(runner, _Store(), now)
    for extra in ({}, {"session": _session()}):
        fresh = _fresh({**store.saved[0], **extra})
        assert _cycle(fresh, _Store(), now) == base
        assert fresh._ev_plan_restore_outcome == "restored"
        assert fresh.ev_planner_calls == 0


def test_restored_counter_keeps_restored_plan_not_replanned():  # AC-6
    _runner, store = _planned_runner()
    # A plan stored with delivered0 = 3.0 kWh; the counter continues at 3.4.
    snap = dict(store.saved[0], delivered0=3.0, need_total_kwh=10.0 + 3.4 * 0.9)
    fresh = _fresh({**snap, "session": _session(kwh=3.4)})
    now = NOW + timedelta(minutes=19)
    state = SimpleNamespace(connected=True, delivered_kwh=3.4)
    _cycle(fresh, _Store(), now, state=state)
    assert fresh._ev_plan_restore_outcome == "restored"
    assert fresh.ev_planner_calls == 0
    # Without the persisted counter it restarts at 0 < delivered0: replanned.
    zero = _fresh({**snap})
    _cycle(
        zero, _Store(), now, state=SimpleNamespace(connected=True, delivered_kwh=0.0)
    )
    assert zero.ev_planner_calls == 1 and zero.ev_last_replan == "spec"


def test_shadow_save_restart_restore_reports_restored():  # P-2198 AC-1..AC-4
    _runner, store = _planned_runner()
    assert len(store.saved) == 1
    later = NOW + timedelta(minutes=22)
    fresh = _fresh(store.saved[0])
    _cycle(fresh, _Store(), later)
    assert fresh._ev_plan_restore_outcome == "restored"
    assert fresh.ev_exit_check_inputs()[1] == "restored"
    from custom_components.alpha_ems_manager.ems.ev.exit_checks import (
        plan_restore_check,
    )

    assert plan_restore_check(fresh.ev_exit_check_inputs()[1])["status"] == "ok"
    # A rejected stored plan keeps its rejection outcome, never ``restored``.
    stale = _fresh(store.saved[0])
    _cycle(stale, _Store(), NOW + timedelta(hours=30))
    assert stale._ev_plan_restore_outcome == "rejected:plan_exhausted"
