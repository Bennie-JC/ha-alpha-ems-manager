"""End to end: the Problem the solver gets carries the learned forecasters.

Drives the real chain -- coordinator, ``ShadowRunner.async_run``,
``snapshot_from_refresh``, the forecasters, ``build_problem_inputs`` and the
planner loop -- and spies on the solve function of the loop, i.e. at the
``Problem`` level. Synthetic data only.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.forecast.load import (
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems.forecast.pv import (
    DEFAULT_RHO,
    ArrayCorrection,
    PvForecaster,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_history import FixedSeriesForecaster
from custom_components.alpha_ems_manager.ems_runner import (
    LOAD_SOURCE_LEARNED,
    LOAD_SOURCE_LEGACY,
    PV_SOURCE_CORRECTED,
    PV_SOURCE_LEGACY,
)
from tests.test_ems_load_wiring import _trained_state
from tests.test_ems_pv_wiring import _banded_view, _state
from tests.test_ems_shadow_runner import NOW, TZ, _coordinator


def _run(learned: LearnedState):
    """Run one shadow cycle; return the captured Problem, the coordinator."""
    problems: list = []

    def solve(problem, limit):
        problems.append(problem)
        return SimpleNamespace(steps=problem.steps)

    writes = MagicMock()
    coord = _coordinator(solve, writes)
    coord.store = MagicMock()
    coord.store.learned_days.return_value = []
    coord.ems_learned = learned
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _banded_view()))
    assert len(problems) == 1
    return problems[0], coord, writes


def _legacy_snapshot():
    coord = _coordinator()
    coord.store = MagicMock()
    coord.store.learned_days.return_value = []
    coord.ems_learned = LearnedState()
    return ems_runner.snapshot_from_refresh(coord, NOW, _banded_view())


def _offset(problem, series) -> int:
    # The problem starts at the quarter containing NOW (10:00 local).
    first = NOW.replace(minute=0, second=0, microsecond=0)
    return int((first - series.start.astimezone(TZ)) / timedelta(minutes=15))


def test_learned_state_reaches_the_problem():
    legacy = _legacy_snapshot()
    load_state, pv_state = _trained_state(ratio=1.5), _state(1.2)
    problem, coord, writes = _run(LearnedState(load=load_state, pv=pv_state))

    # The loads and the PV the solver sees are the learners' own output.
    base_load = dataclasses.replace(
        legacy.load_forecast, start=legacy.load_forecast.start.astimezone(TZ)
    )
    expected_load = BiasCorrectedLoadForecaster.from_state(
        load_state, FixedSeriesForecaster(base_load)
    ).forecast([], NOW, len(base_load.p50))
    base_pv = dataclasses.replace(
        legacy.pv_forecast, start=legacy.pv_forecast.start.astimezone(TZ)
    )
    expected_pv = PvForecaster.combine(
        {"total": base_pv}, ArrayCorrection.from_dict(pv_state), DEFAULT_RHO
    )
    off = _offset(problem, legacy.load_forecast)
    n = problem.steps
    assert list(problem.load_kwh) == pytest.approx(expected_load.p50[off : off + n])
    assert list(problem.pv_kwh) == pytest.approx(expected_pv.p50[off : off + n])
    # ... and they differ from the legacy series, so the wiring is not a no-op.
    assert list(problem.load_kwh) != pytest.approx(
        legacy.load_forecast.p50[off : off + n]
    )
    assert list(problem.pv_kwh) != pytest.approx(legacy.pv_forecast.p50[off : off + n])

    assert coord.ems_shadow.load_source == LOAD_SOURCE_LEARNED
    assert coord.ems_shadow.pv_source == PV_SOURCE_CORRECTED
    assert writes.mock_calls == []


def test_empty_state_gives_the_legacy_problem():
    legacy = _legacy_snapshot()
    problem, coord, writes = _run(LearnedState())
    off = _offset(problem, legacy.load_forecast)
    n = problem.steps
    assert list(problem.load_kwh) == list(legacy.load_forecast.p50[off : off + n])
    assert list(problem.pv_kwh) == list(legacy.pv_forecast.p50[off : off + n])
    assert coord.ems_shadow.load_source == LOAD_SOURCE_LEGACY
    assert coord.ems_shadow.pv_source == PV_SOURCE_LEGACY
    assert writes.mock_calls == []


def test_only_one_learner_active_flips_only_its_source():
    _, coord, writes = _run(LearnedState(pv=_state(1.2)))
    assert coord.ems_shadow.load_source == LOAD_SOURCE_LEGACY
    assert coord.ems_shadow.pv_source == PV_SOURCE_CORRECTED
    _, coord, _ = _run(LearnedState(load=_trained_state()))
    assert coord.ems_shadow.load_source == LOAD_SOURCE_LEARNED
    assert coord.ems_shadow.pv_source == PV_SOURCE_LEGACY
    assert writes.mock_calls == []
