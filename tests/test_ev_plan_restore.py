"""EV side plan: restore after a restart, pinning, clearing, save-on-change."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.execution.ev_executor import (
    EV_PLAN_RESTORE_NEED_TOLERANCE_KWH,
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
    assert fresh.ev_planner_calls == (0 if kept else 1)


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
