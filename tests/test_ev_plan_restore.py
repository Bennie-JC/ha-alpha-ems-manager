"""EV side plan: restore after a restart, pinning, clearing, save-on-change."""

from __future__ import annotations

import asyncio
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
