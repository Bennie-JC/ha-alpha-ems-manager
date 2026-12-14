"""One synthetic day: tariff registry, LP, comparison accounting and reserve floor."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.comparison.simulator import (
    simulate_annual_cost,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.cost import reserve_cost
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.tariffs.registry import profile_at
from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES
from tests.ems.lp_scenario_helpers import (
    battery,
    make_problem,
    resimulate_soc,
    simultaneous_quarters,
)

from .conftest import (
    CONTRACT,
    QUARTERS,
    SUPPLIER,
    requires_solver,
    synthetic_market,
)

pytestmark = requires_solver

BEFORE = date(2026, 6, 15)
AFTER = date(2027, 1, 15)
FLOOR_FRAC = tuple(0.5 if 68 <= q < 84 else 0.0 for q in range(QUARTERS))


def _flows():
    load = [0.1] * QUARTERS
    pv = [0.6 if 40 <= q < 60 else 0.0 for q in range(QUARTERS)]
    return load, pv


def _problem(tariffs, **extra):
    load, pv = _flows()
    return make_problem(
        [t.import_price for t in tariffs],
        [t.net_feed_in for t in tariffs],
        load,
        pv,
        battery(),
        soc0_kwh=4.0,
        **extra,
    )


@pytest.mark.parametrize("day", [BEFORE, AFTER])
def test_lp_vectors_equal_the_tariff_vectors(day, day_tariffs) -> None:
    tariffs = day_tariffs(day)
    problem = _problem(tariffs)
    for i, t in enumerate(tariffs):
        assert problem.import_price[i] == t.import_price
        assert problem.export_price[i] == t.net_feed_in


def test_registry_profile_carries_the_feed_in_compensation(bundled_registry) -> None:
    profile = profile_at(bundled_registry, SUPPLIER, CONTRACT, BEFORE)
    assert profile is not None
    kinds = {c.kind for c in profile.components}
    assert "feed_in_markup" in kinds
    assert "feed_in_fee_per_kwh" not in kinds


def test_negative_prices_solve_without_simultaneous_charge_and_discharge(
    day_tariffs,
) -> None:
    tariffs = day_tariffs(BEFORE)
    market = synthetic_market()
    assert min(market) < 0
    problem = _problem(tariffs)
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    assert simultaneous_quarters(sol) == []
    # Feed-in terms never raise the export price above the market price.
    for t, m in zip(tariffs, market, strict=True):
        assert t.net_feed_in <= m


def _accounting(day, tariffs, bundled_registry):
    profile = profile_at(bundled_registry, SUPPLIER, CONTRACT, day)
    assert profile is not None
    sol = build_and_solve(_problem(tariffs))
    return simulate_annual_cost(
        profile,
        local_date=day,
        market=synthetic_market(),
        import_kwh=[float(v) for v in sol.import_kwh],
        export_kwh=[float(v) for v in sol.export_kwh],
        years=[day.year] * QUARTERS,
        quarter_dates=[day] * QUARTERS,
    )


def test_netting_credit_present_before_the_end_date(
    day_tariffs, bundled_registry
) -> None:
    assert DUTCH_RULES.netting_ends > BEFORE
    result = _accounting(BEFORE, day_tariffs(BEFORE), bundled_registry)
    assert "netting_credit" in {c.name for c in result.components}


def test_netting_credit_absent_from_the_end_date(day_tariffs, bundled_registry) -> None:
    assert DUTCH_RULES.netting_ends <= AFTER
    result = _accounting(AFTER, day_tariffs(AFTER), bundled_registry)
    assert "netting_credit" not in {c.name for c in result.components}


def test_lp_respects_the_emergency_floor_and_reserve_cost_is_not_negative(
    day_tariffs,
) -> None:
    tariffs = day_tariffs(BEFORE)
    problem = _problem(tariffs, emergency_floor_frac=FLOOR_FRAC)
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    assert sol.emergency_floor_capped is False
    assert sol.emergency_floor_kwh is not None
    soc = resimulate_soc(problem, sol)
    assert len(soc) == len(sol.emergency_floor_kwh) == QUARTERS
    assert max(sol.emergency_floor_kwh) == pytest.approx(0.5 * 8.0)
    for s, floor in zip(soc, sol.emergency_floor_kwh, strict=True):
        assert s >= floor - 1e-6
    cost = reserve_cost(
        problem,
        build_and_solve,
        first_objective=sol.objective,
        elapsed_s=0.0,
        budget_s=60.0,
    )
    assert cost.reason == "ok"
    assert cost.value_eur is not None and cost.value_eur >= 0.0
