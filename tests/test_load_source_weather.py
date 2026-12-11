"""The LP solves with the weather-driven house load as ``load_kwh``."""

from __future__ import annotations

import dataclasses

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.weather_select import learned_sigma_table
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


def _band(coord) -> float:
    series, source = ems_runner._load_series(coord, NOW, _view(), None)
    assert source == ems_runner.LOAD_SOURCE_WEATHER
    return sum(hi - lo for lo, hi in zip(series.p10, series.p90, strict=True))


def test_learned_sigma_table_widens_the_load_band():
    plain = _wcoord()
    learned = _wcoord()
    # Every lead bucket filled (n >= 48) with an invented, wide sigma.
    table = {
        str(lead): {"n": 60, "sigma_k": 6.0, "bias_k": 0.0}
        for lead in (0, 6, 12, 24, 48, 96)
    }
    learned.ems_learned = dataclasses.replace(
        learned.ems_learned, weather={"error_table": table}
    )
    assert learned_sigma_table(learned) is not None
    assert learned_sigma_table(plain) is None
    assert _band(learned) > _band(plain) > 0
