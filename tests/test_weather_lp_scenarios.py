"""Weather-series scenarios for the planner: cold night and hot day.

The same planning problem is built with different invented per-step outdoor
temperature series and solved with ``build_and_solve``. Only directions are
asserted (inequalities with an explicit margin, no golden values).

Limits: only the airco depends on temperature in this release, and the horizon
is 24-48 h. PV comes from a separate forecast input (the weather modules carry
no cloud-to-PV model), so a multi-day sunny scenario is not tested here.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
STEP_MIN = 15
N = 96  # one day at 15-minute resolution
MARGIN = 1e-3


def _hour(step: int) -> float:
    return step * STEP_MIN / 60.0


def _series(base: float, *, night: float | None = None, day: float | None = None):
    """Temperature per step: night is 22:00-07:00, day is 11:00-18:00."""
    out = []
    for i in range(N):
        h = _hour(i)
        if night is not None and (h < 7.0 or h >= 22.0):
            out.append(night)
        elif day is not None and 11.0 <= h < 18.0:
            out.append(day)
        else:
            out.append(base)
    return tuple(out)


MILD = _series(16.0)
COLD_NIGHT = _series(16.0, night=2.0)
HOT_DAY = _series(16.0, day=32.0)


def _fc(v: float) -> ForecastSeries:
    p = (v,) * N
    return ForecastSeries(T0, T0, STEP_MIN, p, p, p)


def _snap(t_out, **airco_kw) -> b.BridgeSnapshot:
    airco = {
        "t_out_c": t_out,
        "start_temp_c": 22.0,
        "power_max_kw": 2.0,
        "heat_below_c": 14.0,
        "cool_above_c": 18.0,
    }
    airco.update(airco_kw)
    return b.BridgeSnapshot(
        now=T0,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=T0,
        import_prices=(0.3,) * N,
        export_prices=(0.1,) * N,
        market_prices=(0.1,) * N,
        load_forecast=_fc(0.2),
        pv_forecast=_fc(0.1),
        airco=b.AircoInputs(**airco),
    )


def _solve(t_out, **airco_kw):
    """Return (build result, raw solution, heating sum, cooling sum)."""
    res = b.build_problem_inputs(_snap(t_out, **airco_kw))
    problem = res.inputs.problem
    (load,) = problem.loads
    raw = build_and_solve(problem)
    n = problem.steps
    assert n == N
    x = raw.load_values[load.name]
    return res, raw, sum(x[:n]), sum(x[n : 2 * n])


def test_cold_night_more_heating():
    _, _, mild_heat, _ = _solve(MILD)
    _, _, cold_heat, _ = _solve(COLD_NIGHT)
    assert abs(mild_heat) <= 1e-6
    assert cold_heat > mild_heat + MARGIN


def test_hot_day_more_cooling():
    _, _, _, mild_cool = _solve(MILD)
    _, _, _, hot_cool = _solve(HOT_DAY)
    assert abs(mild_cool) <= 1e-6
    assert hot_cool > mild_cool + MARGIN


def test_cold_night_below_threshold_equals_mild():
    _, _, mild_heat, mild_cool = _solve(MILD)
    _, _, heat, cool = _solve(COLD_NIGHT, heat_below_c=0.0)
    assert heat == pytest.approx(mild_heat, abs=MARGIN)
    assert cool == pytest.approx(mild_cool, abs=MARGIN)


@pytest.mark.parametrize(
    ("t_out", "kw"),
    [
        (MILD, {}),
        (COLD_NIGHT, {}),
        (HOT_DAY, {}),
        (COLD_NIGHT, {"heat_below_c": 0.0}),
    ],
    ids=["mild", "cold_night", "hot_day", "cold_night_low_threshold"],
)
def test_scenarios_are_feasible(t_out, kw):
    res, raw, _, _ = _solve(t_out, **kw)
    assert res.reason == "ok"
    assert raw.status == "Optimal"
