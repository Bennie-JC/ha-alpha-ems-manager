"""The LP solves with the weather-driven house load as ``load_kwh``."""

from __future__ import annotations

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from tests.test_ems_load_wiring import _wcoord
from tests.test_ems_shadow_runner import NOW, _view


def test_lp_solves_with_weather_load():
    sources: dict[str, str] = {}
    snapshot = ems_runner.snapshot_from_refresh(_wcoord(), NOW, _view(), sources)
    assert sources["load"] == ems_runner.LOAD_SOURCE_WEATHER
    problem = b.build_problem_inputs(snapshot).inputs.problem
    assert tuple(problem.load_kwh) == snapshot.load_forecast.p50[: problem.steps]
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
