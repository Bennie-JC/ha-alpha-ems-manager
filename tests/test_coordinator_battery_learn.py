"""Tests for the daily learned-battery hook on the coordinator."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import coordinator as coord
from custom_components.alpha_ems_manager.const import EMS_STORE_DATA_KEY
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    BatteryEstimate,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod

Coordinator = coord.AlphaEmsCoordinator
EST = BatteryEstimate(standby_w=30.0, round_trip=0.9, capacity_kwh=9.0)


class FakeStore:
    def __init__(self, state, fail=False):
        self.state, self.fail, self.saved = state, fail, []

    def async_save(self, state):
        if self.fail:
            raise RuntimeError("boom")
        self.saved.append(state)


class FakeHass:
    def __init__(self, store):
        self.data = {EMS_STORE_DATA_KEY: {"e1": store}} if store else {}
        self.tasks = []

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)

    def async_create_task(self, task):
        self.tasks.append(task)
        task.close()


def _make(store, learned=None, state=None):
    return SimpleNamespace(
        ems_learned=state if state is not None else LearnedState(),
        hass=FakeHass(store),
        entry=SimpleNamespace(entry_id="e1"),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        store=SimpleNamespace(days={}),
        learned_battery=learned,
        _battery_learn_day=None,
    )


async def test_hook_sets_estimate_and_keeps_other_sections():
    state = LearnedState(load={"a": 1}, pv={"b": 2}, thermal={"c": 3}, extra={"z": 4})
    store = FakeStore(state)
    me = _make(store, state=state)
    with patch.object(learned_mod, "estimate", return_value=EST):
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery == EST
    (saved,) = store.saved
    assert saved == dataclasses.replace(state, battery=dataclasses.asdict(EST))
    assert saved.load == {"a": 1} and saved.extra == {"z": 4}


@pytest.mark.parametrize("failing", ["estimator", "store"])
async def test_failures_leave_the_value_unchanged(failing):
    store = FakeStore(LearnedState(), fail=failing == "store")
    me = _make(store, learned=EST)
    before = me.ems_learned
    if failing == "estimator":
        with patch.object(learned_mod, "estimate", side_effect=ValueError("x")):
            await Coordinator.async_learn_battery(me)
    else:
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery == EST
    assert me.ems_learned is before


async def test_missing_store_is_a_no_op():
    me = _make(None)
    await Coordinator.async_learn_battery(me)
    assert me.learned_battery is None


def test_runs_at_most_once_per_local_day():
    me = _make(FakeStore(LearnedState()))
    me.async_learn_battery = lambda: coro()

    async def coro():
        return None

    Coordinator._schedule_battery_learning(me)
    Coordinator._schedule_battery_learning(me)
    assert len(me.hass.tasks) == 1
    me._battery_learn_day = None
    Coordinator._schedule_battery_learning(me)
    assert len(me.hass.tasks) == 2


async def test_learn_battery_identical_on_old_and_new_store():
    from tests.test_storage_reader import VERIFIED, _coord_for, _healthy

    records = _healthy()
    today = records[-1].day
    assert any(r.day == today and r.is_learned is not None for r in records)
    results = []
    seen = []
    for marker in (None, VERIFIED):
        base = _coord_for(records, marker)
        state = LearnedState()
        store = FakeStore(state)
        c = _make(store, state=state)
        c.store, c.storage_marker = base.store, base.storage_marker
        c.quarter_store, c.daily_rows = base.quarter_store, base.daily_rows
        with patch.object(
            learned_mod,
            "samples_from_records",
            wraps=learned_mod.samples_from_records,
        ) as spy:
            await learned_mod.learn_battery(c)
        recs = spy.call_args.args[0]
        seen.append([(r.day, r.to_dict()) for r in recs])
        results.append((c.learned_battery, len(store.saved)))
    assert seen[0] == seen[1]
    assert today in {d for d, _ in seen[0]}
    assert results[0] == results[1] and results[0][1] == 1
