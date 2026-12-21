"""Plan-input records written by the shadow runner (hourly plus price_set/season)."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.planner.timing import STATUS_OK

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view


class _Store:
    """Evidence-store stand-in with the real day/section layout."""

    def __init__(self, keep=True):
        self.days = {}
        self.keep = keep

    def append_plan_input(self, day, record):
        if not self.keep:
            return False
        self.days.setdefault(day, []).append(record)
        return True


def _run(coord, view, now=NOW):
    return asyncio.run(coord.ems_shadow.async_run(coord, now, view))


def _coord(store=None, trigger=None):
    coord = _coordinator(_lp_solver)
    coord.evidence_store = store
    if trigger is not None:
        real = coord.ems_shadow.loop.step
        coord.ems_shadow.loop.step = lambda now, inputs: dataclasses.replace(
            real(now, inputs), trigger=trigger
        )
    return coord


DAY = NOW.date().isoformat()


def test_first_solve_of_the_hour_stores_one_record_with_run_values():
    store = _Store()
    coord = _coord(store)
    out = _run(coord, _view())
    assert list(store.days) == [DAY]
    (rec,) = store.days[DAY]
    assert rec["t"] == NOW.isoformat()
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    problem = ems_runner.build_problem_inputs(snap).inputs.problem
    assert rec["steps"] == len(out.plan.steps)
    assert rec["rows"][0][0] == pytest.approx(problem.load_kwh[0], abs=1e-4)
    assert rec["rows"][0][2] == pytest.approx(problem.import_price[0], abs=1e-4)
    assert coord.ems_shadow.plan_inputs_written == 1


def test_second_quarter_solve_in_the_same_hour_stores_nothing_new():
    store = _Store()
    coord = _coord(store)
    _run(coord, _view())
    _run(coord, _view(), NOW + timedelta(minutes=15))
    assert len(store.days[DAY]) == 1
    assert coord.ems_shadow.plan_inputs_written == 1


def test_next_hour_stores_again():
    store = _Store()
    coord = _coord(store)
    _run(coord, _view())
    later = NOW + timedelta(hours=1)
    _run(coord, _view(), later)
    assert len(store.days[DAY]) == 2


@pytest.mark.parametrize("trigger", [ems_runner.PRICE_SET, ems_runner.SEASON])
def test_price_set_or_season_trigger_stores_an_extra_record(trigger):
    store = _Store()
    coord = _coord(store)
    _run(coord, _view())
    coord.ems_shadow.loop.step = (
        lambda real: (
            lambda now, inputs: dataclasses.replace(real(now, inputs), trigger=trigger)
        )
    )(coord.ems_shadow.loop.step)
    _run(coord, _view(), NOW + timedelta(minutes=15))
    assert len(store.days[DAY]) == 2
    assert store.days[DAY][1]["trigger"] == trigger


def _outcome_coord(status, plan, store):
    coord = _coordinator(_lp_solver)
    coord.evidence_store = store
    outcome = SimpleNamespace(
        status=status,
        plan=plan,
        trigger=None,
        solve_ms=1.0,
        reason=None,
        horizon_fallback=False,
        retry_after_s=None,
    )
    coord.ems_shadow.loop = SimpleNamespace(step=lambda now, inputs: outcome)
    return coord


@pytest.mark.parametrize("status", ["timeout", "error", "infeasible", "idle"])
def test_non_ok_status_stores_nothing(status):
    store = _Store()
    coord = _outcome_coord(status, _lp_solver(SimpleNamespace(steps=96), 1.0), store)
    _run(coord, _view())
    assert store.days == {}


def test_ok_without_plan_stores_nothing():
    store = _Store()
    _run(_outcome_coord(STATUS_OK, None, store), _view())
    assert store.days == {}


def test_missing_evidence_store_is_skipped_silently():
    coord = _coord(None)
    assert _run(coord, _view()).plan is not None
    assert coord.ems_shadow.plan_inputs_written == 0


def test_refused_append_is_counted_and_retried_in_the_same_hour():
    store = _Store(keep=False)
    coord = _coord(store)
    _run(coord, _view())
    _run(coord, _view(), NOW + timedelta(minutes=15))
    assert coord.ems_shadow.plan_inputs_refused == 2
    assert coord.ems_shadow._plan_input_hour is None


@pytest.mark.parametrize("target", ["builder", "append"])
def test_failure_leaves_planning_unchanged(monkeypatch, target):
    def boom(*a, **k):
        raise RuntimeError("x")

    store = _Store()
    if target == "builder":
        monkeypatch.setattr(ems_runner, "build_plan_input_record", boom)
    else:
        store.append_plan_input = boom
    coord = _coord(store)
    out = _run(coord, _view())
    assert out.plan is not None
    assert coord.ems_shadow.last_outcome is out
    assert store.days == {}
