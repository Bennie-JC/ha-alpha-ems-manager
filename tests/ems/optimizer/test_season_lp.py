"""The season factor on the grid-charge margin reaches the single LP (invented data)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import result as result_mod
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.params import (
    SEASON_MARGIN_FACTOR,
)
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent

T0 = datetime(2026, 1, 15, tzinfo=UTC)
NOW = T0 + timedelta(hours=1, minutes=7)
N = 96
MIN_SOC_PERCENT = 12.0  # synthetic configured minimum


def _fc(v: float) -> ForecastSeries:
    p = (v,) * N
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(season: str, margin: float = 0.04, **kw) -> b.BridgeSnapshot:
    imports = tuple(0.10 if i < 40 else 0.16 for i in range(N))
    base = {
        "now": NOW,
        "soc_kwh": 2.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": MIN_SOC_PERCENT,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "import_prices": imports,
        "export_prices": tuple(0.02 for _ in range(N)),
        "prices_start": T0,
        "load_forecast": _fc(0.3),
        "pv_forecast": _fc(0.0),
        "grid_charge_margin_eur_per_kwh": margin,
        "strategy_season": season,
        # Wear is practically off here: these tests isolate the season margin. A
        # stored 0.0 is inert now (the fallback applies), so use a derived wear
        # of about 1e-11 EUR per kWh from a negligible investment.
        "wear_options": {"battery_investment_eur": 1e-6, "battery_subsidy_eur": 0.0},
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _problem(season: str, **kw):
    r = b.build_problem_inputs(_snap(season, **kw))
    assert r.inputs is not None
    return r.inputs.problem


@pytest.fixture
def factors(monkeypatch):
    def patch(winter: float, summer: float) -> None:
        monkeypatch.setitem(SEASON_MARGIN_FACTOR, "winter", winter)
        monkeypatch.setitem(SEASON_MARGIN_FACTOR, "summer", summer)

    return patch


def test_default_factors_give_identical_plans_in_both_seasons() -> None:
    w, s = _problem("winter"), _problem("summer")
    assert w.hurdle_eur_kwh == s.hurdle_eur_kwh
    assert w == s
    pw, ps = solve_plan(w), solve_plan(s)
    assert list(pw.raw.soc_kwh) == list(ps.raw.soc_kwh)


def test_unknown_season_keeps_the_margin() -> None:
    assert _problem("autumn").hurdle_eur_kwh == _problem("winter").hurdle_eur_kwh


def test_bridge_picks_the_factor_of_the_season(factors) -> None:
    factors(2.0, 1.0)
    w, s = _problem("winter"), _problem("summer")
    assert w.hurdle_eur_kwh > s.hurdle_eur_kwh
    zero = _problem("winter", margin=0.0).hurdle_eur_kwh
    assert w.hurdle_eur_kwh - zero == pytest.approx(
        2 * (s.hurdle_eur_kwh - zero), rel=1e-6
    )


def test_plans_differ_when_the_margin_binds(factors) -> None:
    factors(2.0, 1.0)
    pw, ps = solve_plan(_problem("winter")), solve_plan(_problem("summer"))
    assert list(pw.raw.soc_kwh) != list(ps.raw.soc_kwh)
    assert max(ps.raw.soc_kwh) > max(pw.raw.soc_kwh)


def test_one_solve_per_planning_cycle(monkeypatch, factors) -> None:
    factors(2.0, 1.0)
    calls = []
    real = result_mod.build_and_solve

    def spy(problem, **kw):
        calls.append(problem)
        return real(problem, **kw)

    monkeypatch.setattr(result_mod, "build_and_solve", spy)
    r = b.build_problem_inputs(_snap("winter"))
    assert calls == []  # building the inputs solves nothing
    solve_plan(r.inputs.problem)
    assert len(calls) == 1


# (reserve level floor in percent, or None while the reserve is off)
_RESERVE_STATES = [
    pytest.param(None, id="off"),
    pytest.param(MIN_SOC_PERCENT - 4.0, id="on-not-raised"),
    pytest.param(MIN_SOC_PERCENT + 30.0, id="on-raised"),
]


@pytest.mark.parametrize("season", ["winter", "summer"])
@pytest.mark.parametrize("reserve_percent", _RESERVE_STATES)
def test_the_season_never_lowers_a_floor(factors, season, reserve_percent) -> None:
    factors(2.0, 0.5)
    problem = _problem(season, soc_kwh=5.0)
    floor_percent = MIN_SOC_PERCENT
    if reserve_percent is not None:
        floor_percent = max(MIN_SOC_PERCENT, reserve_percent)
        problem = replace(
            problem,
            emergency_floor_frac=(reserve_percent / 100.0,) * problem.steps,
        )
    plan = solve_plan(problem)
    assert plan.status == "Optimal"
    floor_kwh = problem.battery.capacity_kwh * floor_percent / 100.0
    # The LP plans against the rounded write floor (#3627).
    assert problem.battery.min_soc_frac == pytest.approx(
        rounded_cutoff_percent(MIN_SOC_PERCENT) / 100.0
    )
    assert min(plan.raw.soc_kwh) >= floor_kwh - 1e-6


def test_no_floor_field_is_touched_by_the_season(factors) -> None:
    factors(2.0, 0.5)
    w, s = _problem("winter"), _problem("summer")
    assert w.battery.min_soc_frac == s.battery.min_soc_frac
    assert w.emergency_floor_frac == s.emergency_floor_frac
