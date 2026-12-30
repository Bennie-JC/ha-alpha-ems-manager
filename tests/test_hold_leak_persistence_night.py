"""Hold-leak persistence has no influence on planning or control (shadow).

The same synthetic night inputs run with the store absent and with the store
wired and restored (as ``async_setup_entry`` does). Plan inputs, the executed
night plan rows, plan-execution traces, control-path spies and inverter writes
must be identical. Synthetic data only.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_store import PlanExecutionHoldStore

from .ems.test_plan_execution_runner_wiring import (
    _flows,
    _planned,
    _real_step_solver,
)
from .test_ems_shadow_runner import NOW, _coordinator, _view
from .test_investment_plan_unchanged import _night_problem

SLOT = ems_runner._quarter_floor(NOW)
WRITE_NAMES = (
    "async_write_boiler_setpoint",
    "async_write_ev",
    "async_write_ev_limit",
    "async_write_airco_setpoint",
)
SOLUTION_FIELDS = (
    "charge_ac_kwh",
    "discharge_ac_kwh",
    "soc_kwh",
    "emergency_floor_kwh",
    "physical_floor_kwh",
)
STORED = {
    "version": 1,
    "leaks": {
        "2030-01-01": [
            {
                "quarter_start": "2030-01-01T02:00:00+00:00",
                "kwh_lost": 0.4,
                "kwh_excluded": 0.0,
                "adjustment": "applied",
                "price_eur_kwh": 0.2,
                "soc_start_pct": 60.0,
                "soc_end_pct": 58.0,
            }
        ]
    },
}


def _night() -> dict:
    solved = build_and_solve(_night_problem(0.05))
    return {
        name: np.asarray(getattr(solved, name)).tolist() for name in SOLUTION_FIELDS
    }


def _run(monkeypatch, wired: bool) -> dict:
    problems: list[str] = []
    inner = _real_step_solver(0.1, 0.0, 0.0)

    def solver(problem, limit):
        problems.append(repr(problem))
        return inner(problem, limit)

    coord = _coordinator(solver, writes=MagicMock())
    coord.plan_execution_hold_store = None
    runner = _planned(coord)
    saves = MagicMock()
    if wired:
        fake = MagicMock()
        fake.async_load = AsyncMock(return_value=json.loads(json.dumps(STORED)))
        fake.async_delay_save = saves
        store = PlanExecutionHoldStore(MagicMock(), "e")
        store._store = fake
        coord.plan_execution_hold_store = store
        runner.plan_execution.restore_leaks(asyncio.run(store.async_load()))
        runner.plan_execution.on_leak_added = coord.schedule_hold_leak_save
    spy = MagicMock()
    for name in WRITE_NAMES:
        monkeypatch.setattr(ems_runner, name, lambda *a, _n=name, **k: spy(_n))
    coord._async_dispatch = lambda *a, **k: spy("_async_dispatch")
    coord._async_send_locked = lambda *a, **k: spy("_async_send_locked")
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    for minute in range(16):
        runner.feed_net_return(coord, SLOT + timedelta(minutes=minute), _view())
    asyncio.run(coord.ems_shadow.async_run(coord, NOW + timedelta(minutes=16), _view()))
    return {
        "problems": problems,
        "night": _night(),
        "traces": [repr(t) for t in runner.plan_execution.traces],
        "calls": list(spy.mock_calls),
        "writes": coord.writes.mock_calls,
        "leaks": runner.plan_execution.hold_leak()["days"],
        "saves": saves.call_count,
    }


def test_store_and_restore_change_nothing_in_plan_or_control(monkeypatch) -> None:
    with monkeypatch.context() as m:
        absent = _run(m, False)
    with monkeypatch.context() as m:
        wired = _run(m, True)
    assert wired["problems"] and wired["night"]["charge_ac_kwh"]
    for key in ("problems", "night", "traces", "calls", "writes"):
        assert wired[key] == absent[key], key
    assert wired["calls"] == [] and wired["writes"] == []
    # the restored evidence is really there, and only in the wired run
    assert absent["leaks"] == {}
    assert wired["leaks"]["2030-01-01"]["count"] == 1
    # no leak quarter was added on these ticks, so no save was scheduled
    assert wired["saves"] == 0


def test_a_leak_added_through_the_coordinator_schedules_one_delayed_save() -> None:
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0), writes=MagicMock())
    fake = MagicMock()
    store = PlanExecutionHoldStore(MagicMock(), "e")
    store._store = fake
    coord.plan_execution_hold_store = store
    trace = coord.ems_shadow.plan_execution
    trace.on_leak_added = coord.schedule_hold_leak_save
    trace.on_leak_added()
    fake.async_delay_save.assert_called_once()
    data_func = fake.async_delay_save.call_args.args[0]
    assert data_func() == trace.export_leaks()
    coord.plan_execution_hold_store = None
    coord.schedule_hold_leak_save()  # no store: nothing happens
    fake.async_delay_save.assert_called_once()
