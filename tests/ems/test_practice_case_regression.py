"""Practice-case regression with invented values: blocked vs confirmed tariffs.

Shape of the case: a 20 kWh battery at 90 % SoC, a 96-quarter price curve whose
current quarter is mid-priced with a clearly cheaper window later, and a
household load. Every number is an invented round figure.

* Unconfirmed tariffs: nothing is bought from the grid for the battery and the
  runner publishes no target (``blocked_unconfirmed_tariffs``).
* Confirmed tariffs: the LP maximises net return. The tests assert that return
  (objective against the best alternative), never "battery full".
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import STEERING_EMS_LP
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_shadow_runner import (  # noqa: F401
    CONFIG_FIELDS,
    _coordinator,
    _view,
    no_registry_cache,
)
from tests.test_ems_shadow_runner import NOW as RUNNER_NOW

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

REASON = "blocked_unconfirmed_tariffs"
T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)
NOW_INDEX = 40  # the quarter containing NOW in the day series
MID, LOW, PEAK = 0.10, 0.00, 0.30  # market EUR/kWh, invented
CHEAP_STEPS = range(24, 40)  # four hours, six hours after the current quarter
PEAK_STEPS = range(44, 56)
MARGIN = 0.5  # EUR: the planned gain is far above solver tie-breaking


def market_curve(n: int = 400) -> tuple[float, ...]:
    """Mid-priced now, a clearly cheaper window later, then an evening peak."""
    prices = [MID] * n
    for step in CHEAP_STEPS:
        prices[NOW_INDEX + step] = LOW
    for step in PEAK_STEPS:
        prices[NOW_INDEX + step] = PEAK
    return tuple(prices)


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(**kw) -> b.BridgeSnapshot:
    base = {
        "now": NOW,
        "soc_kwh": 18.0,  # 90 % of 20 kWh
        "battery_capacity_kwh": 20.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "wear_options": {"battery_throughput_cost_eur_per_kwh": 0.01},
        "market_prices": market_curve(),
        "prices_start": T0,
        "load_forecast": _fc(400, 0.25),
        "pv_forecast": _fc(400, 0.0),
        "tariff": TariffRules(
            energy_tax=0.1, purchase_margin=0.02, export_adjustment=0.0182, vat=0.2
        ),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _solve(snap):
    result = b.build_problem_inputs(snap)
    assert result.reason == "ok" and result.inputs is not None
    problem = result.inputs.problem
    return problem, solve_plan(problem, time_limit_s=60.0)


def _grid_charge(plan, steps=None):
    return [s.grid_charge_kwh for s in plan.steps if steps is None or s.step in steps]


# --- LP level ---------------------------------------------------------------


def test_lp_unconfirmed_tariffs_never_charge_from_the_grid():
    snap = _snap(tariffs_confirmed=False, tariff_reasons=("no_tariff_options",))
    problem, plan = _solve(snap)
    assert problem.block_arbitrage is True
    assert problem.steps >= 96
    assert plan.status == "Optimal"
    assert max(_grid_charge(plan)) == pytest.approx(0.0, abs=1e-6)
    assert max(s.export_kwh for s in plan.steps) == pytest.approx(0.0, abs=1e-6)


def test_lp_confirmed_tariffs_do_not_charge_in_the_mid_priced_quarter():
    problem, plan = _solve(_snap())
    assert problem.block_arbitrage is False
    assert plan.status == "Optimal"
    assert plan.steps[0].grid_charge_kwh == pytest.approx(0.0, abs=1e-6)


def test_lp_confirmed_plan_returns_more_than_the_blocked_alternative():
    snap = _snap()
    _, plan = _solve(snap)
    _, blocked = _solve(dataclasses.replace(snap, tariffs_confirmed=False))
    # Net return of the plan against the best alternative of not trading.
    assert plan.objective_eur <= blocked.objective_eur - MARGIN
    # Charging happens in the cheap window only, and only because that return
    # is higher after wear and losses (the objective already contains both).
    assert sum(_grid_charge(plan, set(CHEAP_STEPS))) > 1.0
    assert sum(_grid_charge(plan, set(range(0, CHEAP_STEPS.start)))) == (
        pytest.approx(0.0, abs=1e-6)
    )


def test_lp_without_a_price_gap_the_confirmed_plan_does_not_charge():
    # No cheaper window: charging only pays wear and losses, so the LP rests.
    flat = _snap(market_prices=(MID,) * 400)
    _, plan = _solve(flat)
    assert max(_grid_charge(plan)) == pytest.approx(0.0, abs=1e-6)


# --- runner level -----------------------------------------------------------

R_CHEAP = range(4, 20)  # runner curve: cheap window right after the current quarter
R_PEAK = range(28, 40)


def _runner_view():
    """The shared 192-quarter view with the invented market curve and 18 kWh stored."""
    view = _view()
    first = ems_runner._quarter_floor(RUNNER_NOW)
    shifted = {}
    for day, forecast in view.price_forecasts.items():
        ivs = []
        for iv in forecast.intervals:
            step = round((iv.start_utc - first).total_seconds() / 900)
            market = MID
            if step in R_CHEAP:
                market = LOW
            elif step in R_PEAK:
                market = PEAK
            # The runner derives the final prices from the market price.
            ivs.append(dataclasses.replace(iv, market_price_eur_kwh=market))
        shifted[day] = dataclasses.replace(forecast, intervals=tuple(ivs))
    plan = SimpleNamespace(state=SimpleNamespace(energy_kwh=18.0))
    return dataclasses.replace(view, price_forecasts=shifted, plan=plan)


def _runner_coordinator():
    coord = _coordinator(lambda p, s: solve_plan(p, time_limit_s=s))
    coord.config = SimpleNamespace(
        **{**CONFIG_FIELDS, "battery_capacity_kwh": 20.0}  # tariff options unset
    )
    return coord


def _plan_via_async_run(coord):
    outcome = asyncio.run(coord.ems_shadow.async_run(coord, RUNNER_NOW, _runner_view()))
    assert outcome is not None and outcome.plan is not None
    return outcome


@pytest.mark.usefixtures("no_registry_cache")
def test_runner_blocks_unset_tariffs_through_async_run():
    coord = _runner_coordinator()
    outcome = _plan_via_async_run(coord)  # real assessment, nothing faked
    assert coord.ems_shadow.tariff_assessment.confirmed is False
    assert max(_grid_charge(outcome.plan)) == pytest.approx(0.0, abs=1e-6)
    selector = ems_runner.LiveSelector()
    targets = selector.select(
        STEERING_EMS_LP,
        outcome,
        RUNNER_NOW + timedelta(minutes=30),
        tariffs=coord.ems_shadow.tariff_assessment,
    )
    assert targets == ()
    assert selector.reason == REASON
    assert selector.blocked_reason == REASON


@pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")
def test_runner_confirmed_tariffs_wait_for_the_cheap_window():
    coord = _runner_coordinator()
    outcome = _plan_via_async_run(coord)
    assert coord.ems_shadow.tariff_assessment.confirmed is True
    plan = outcome.plan
    assert plan.steps[0].grid_charge_kwh == pytest.approx(0.0, abs=1e-6)
    assert sum(_grid_charge(plan, set(R_CHEAP))) > 1.0
    selector = ems_runner.LiveSelector()
    at_start = selector.select(
        STEERING_EMS_LP, outcome, RUNNER_NOW, tariffs=TariffAssessment(True)
    )
    assert selector.blocked_reason is None
    assert not [t for t in at_start if t.get("action") == "grid_charge"]
    # Inside the cheap window the same plan dispatches a grid charge ...
    later = RUNNER_NOW + timedelta(minutes=15 * 8)
    open_ = selector.select(
        STEERING_EMS_LP, outcome, later, tariffs=TariffAssessment(True)
    )
    assert open_
    # ... and the dispatch safeguard still refuses it on unconfirmed tariffs.
    refused = selector.select(
        STEERING_EMS_LP, outcome, later, tariffs=TariffAssessment(False, ("x",))
    )
    assert refused == () and selector.blocked_reason == REASON
