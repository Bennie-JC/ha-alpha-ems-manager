"""Decision benefit: chosen action versus the best alternative."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
    ActionCost,
    decision_benefit,
)
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    TariffAssessment,
)

mod = importlib.import_module(
    "custom_components.alpha_ems_manager.ems.insight.decision_benefit"
)
OK = TariffAssessment(True)


def test_positive_benefit_equals_cost_difference_and_names_alternative() -> None:
    chosen = ActionCost("charge", 1.0, 0.5, 0.1, 0.4)  # cost 0.2
    idle = ActionCost("idle", 1.0)  # cost 1.0
    other = ActionCost("export", 2.0, 0.5)  # cost 1.5
    r = decision_benefit(chosen, [other, idle], OK)
    assert r.benefit_eur == pytest.approx(0.8)
    assert r.alternative == "idle"
    assert r.reasons == ()


def test_equal_cost_gives_zero() -> None:
    r = decision_benefit(ActionCost("a", 1.0), [ActionCost("idle", 1.0)], OK)
    assert r.benefit_eur == 0.0
    assert r.reasons == ()


def test_unconfirmed_tariffs_give_none_with_reasons_never_zero() -> None:
    bad = TariffAssessment(False, ("missing_vat", "no_tariff_options"))
    r = decision_benefit(ActionCost("a", 0.0), [ActionCost("idle", 5.0)], bad)
    assert r.benefit_eur is None
    assert r.reasons == ("missing_vat", "no_tariff_options")
    # equal cost must not turn into 0.0 either
    r = decision_benefit(ActionCost("a", 1.0), [ActionCost("idle", 1.0)], bad)
    assert r.benefit_eur is None


def test_solver_tolerance_negative_is_clamped_and_noted() -> None:
    r = decision_benefit(ActionCost("a", 1.0 + 1e-9), [ActionCost("idle", 1.0)], OK)
    assert r.benefit_eur == 0.0
    assert r.reasons == (mod.CLAMPED_REASON,)


def test_clearly_worse_choice_is_reported_not_hidden() -> None:
    r = decision_benefit(ActionCost("a", 2.0), [ActionCost("idle", 1.0)], OK)
    assert r.benefit_eur == pytest.approx(-1.0)
    assert r.reasons == (mod.NEGATIVE_BENEFIT_REASON,)


def test_no_alternative_claims_nothing() -> None:
    r = decision_benefit(ActionCost("a", 1.0), [], OK)
    assert r.benefit_eur is None
    assert r.reasons == (mod.NO_ALTERNATIVE_REASON,)


def test_deterministic_and_tie_goes_to_first_alternative() -> None:
    alts = [ActionCost("x", 3.0), ActionCost("y", 3.0)]
    a = decision_benefit(ActionCost("c", 1.0), alts, OK)
    assert a == decision_benefit(ActionCost("c", 1.0), alts, OK)
    assert a.alternative == "x"


def test_module_does_not_import_home_assistant() -> None:
    tree = ast.parse(Path(mod.__file__).read_text())
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            names.append(n.module or "")
    assert not [n for n in names if n.split(".")[0] == "homeassistant"]


# --- benefit of holding (what_if.holding) ----------------------------------


def _hold_problem(threshold: float, imports=None):
    from tests.ems.lp_scenario_helpers import battery, make_problem

    n = 48
    imp = imports or [0.10] * 16 + [0.30] * 16 + [0.10] * 8 + [0.30] * 8
    return make_problem(
        imp,
        [0.05] * n,
        [0.2] * n,
        [0.0] * n,
        battery(),
        4.0,
        hold_threshold_eur_kwh=threshold,
    )


class _CountingSolve:
    def __init__(self) -> None:
        self.problems: list = []

    def __call__(self, problem, *, time_limit_s=None):
        from custom_components.alpha_ems_manager.ems_bridge import solve_joint

        self.problems.append(problem)
        return solve_joint(problem, time_limit_s=time_limit_s)


def _report(problem, solve, assessment=OK):
    from custom_components.alpha_ems_manager.ems_bridge import (
        holding_benefit_report,
        solve_joint,
    )

    plan = solve_joint(problem)
    return holding_benefit_report(problem, plan, assessment, solve=solve)


def _evening_problem():
    """Night at 0.26, evening at 0.315 with 4.3 kWh of demand, 4.3 kWh stored."""
    from tests.ems.lp_scenario_helpers import battery, make_problem

    n = 32
    return make_problem(
        [0.26] * 16 + [0.315] * 16,
        [0.05] * n,
        [0.15] * 16 + [4.3 / 16] * 16,
        [0.0] * n,
        battery(),
        4.3,
        hold_threshold_eur_kwh=0.2,
    )


def _no_solve(*_args, **_kwargs):
    raise AssertionError("the reference must not solve an LP")


def test_holding_plan_publishes_benefit_without_a_second_solve(monkeypatch) -> None:
    import custom_components.alpha_ems_manager.ems_bridge as bridge

    problem = _hold_problem(0.2)
    plan = bridge.solve_joint(problem)
    monkeypatch.setattr(bridge, "solve_joint", _no_solve)
    report = bridge.holding_benefit_report(problem, plan, OK, solve=_no_solve)
    assert report is not None
    assert set(report) == {
        "benefit_eur",
        "benefit_cumulative_eur",
        "plan_vs_self_consumption_eur",
        "basis",
    }
    assert report["benefit_cumulative_eur"] <= report["benefit_eur"]
    assert report["basis"] == "hold_run"
    assert isinstance(report["benefit_eur"], float)
    assert isinstance(report["plan_vs_self_consumption_eur"], float)
    assert not hasattr(bridge, "plain_self_consumption_problem")


def test_holding_benefit_is_the_value_against_direct_discharge() -> None:
    problem = _evening_problem()
    report = _report(problem, _CountingSolve())
    assert report is not None
    assert report["plan_vs_self_consumption_eur"] > 0
    assert report["plan_vs_self_consumption_eur"] == pytest.approx(0.13, abs=0.005)


def test_flexible_loads_of_the_plan_enter_the_reference_demand() -> None:
    import dataclasses

    from custom_components.alpha_ems_manager.ems_bridge import (
        holding_benefit_report,
        solve_joint,
    )

    problem = _evening_problem()
    plan = solve_joint(problem)
    base = holding_benefit_report(problem, plan, OK)
    # 0.2 kW boiler for the 16 night steps = 0.8 kWh extra reference demand.
    flex = dataclasses.replace(plan, loads={"boiler": (0.2,) * 16 + (0.0,) * 16})
    with_load = holding_benefit_report(problem, flex, OK)
    assert base is not None and with_load is not None
    plan_vs = "plan_vs_self_consumption_eur"
    assert with_load[plan_vs] > base[plan_vs]
    assert with_load[plan_vs] == pytest.approx(0.38, abs=0.005)
    # Loads are summed over all entries and scaled by the step length.
    two = dataclasses.replace(
        plan,
        loads={"boiler": (0.1,) * 16 + (0.0,) * 32, "airco": (0.1,) * 16 + (0.0,) * 32},
    )
    assert holding_benefit_report(problem, two, OK) == with_load


def test_benefit_is_zero_when_holding_makes_no_difference(monkeypatch) -> None:
    import custom_components.alpha_ems_manager.ems_bridge as bridge

    # Flat prices and no PV: neither plan trades or stores anything.
    problem = _hold_problem(0.2, imports=[0.2] * 48)
    plan = bridge.solve_joint(problem)
    # Force the gate open: the comparison itself must give exactly zero.
    monkeypatch.setattr(bridge, "plan_holds", lambda p, r: True)
    report = bridge.holding_benefit_report(problem, plan, OK, solve=_CountingSolve())
    assert report is not None
    assert report["benefit_eur"] == 0.0
    assert report["plan_vs_self_consumption_eur"] == 0.0


def test_plan_without_holding_has_no_key_and_runs_no_second_solve() -> None:
    solve = _CountingSolve()
    assert _report(_hold_problem(0.0), solve) is None
    assert solve.problems == []


def test_unconfirmed_tariffs_give_null_benefit_with_reasons() -> None:
    bad = TariffAssessment(False, reasons=("price_unconfirmed",))
    report = _report(_hold_problem(0.2), _CountingSolve(), bad)
    assert report is not None
    assert report["benefit_eur"] is None
    assert report["plan_vs_self_consumption_eur"] is None
    assert report["reasons"] == "price_unconfirmed"
    assert report["benefit_cumulative_eur"] is None
    assert len(report) <= 5


def test_runner_sets_and_clears_the_holding_benefit_on_the_coordinator() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_bridge import solve_joint
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    runner = ShadowRunner()
    runner.tariff_assessment = OK
    coordinator = SimpleNamespace(holding_benefit=None)

    def outcome(problem, status="ok"):
        return SimpleNamespace(
            status=status, plan=solve_joint(problem), horizon_fallback=False
        )

    holding = _hold_problem(0.2)
    runner._set_holding_benefit(
        coordinator, SimpleNamespace(problem=holding), outcome(holding)
    )
    assert coordinator.holding_benefit is not None
    assert coordinator.holding_benefit["basis"] == "hold_run"
    # An idle cycle keeps the figure; a plan without holding removes it.
    runner._set_holding_benefit(
        coordinator, SimpleNamespace(problem=holding), SimpleNamespace(status="idle")
    )
    assert coordinator.holding_benefit is not None
    plain = _hold_problem(0.0)
    runner._set_holding_benefit(
        coordinator, SimpleNamespace(problem=plain), outcome(plain)
    )
    assert coordinator.holding_benefit is None


# --- hold value of the hold itself, apart from the whole-plan figure ---------


def _hold_run_fixtures():
    from tests.ems.optimizer.test_hold_value import _plan, _problem, _step

    # Night charge, one plain hold quarter, then a discharge quarter.
    problem = _problem([0.10, 0.20, 0.35, 0.30])
    plan = _plan(
        [
            _step(0, imp=2.0, charge=2.0),
            _step(1),
            _step(2, imp=0.0, dis=1.0),
            _step(3, imp=0.0, dis=1.0),
        ]
    )
    return problem, plan


def test_hold_run_value_sums_only_the_plain_hold_quarters() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.hold_value import (
        hold_value_eur,
    )
    from custom_components.alpha_ems_manager.ems_bridge import hold_run_value_eur

    problem, plan = _hold_run_fixtures()
    single = hold_value_eur(problem, plan, 1)
    assert single == pytest.approx(0.15)
    assert hold_run_value_eur(problem, plan) == pytest.approx(single)
    # Two hold quarters add up; floor-capped d is respected by hold_value_eur.
    from tests.ems.optimizer.test_hold_value import _hold_plan

    holds = _hold_plan(3)
    problem = _problem_flat_rising()
    assert hold_run_value_eur(problem, holds) == pytest.approx(
        hold_value_eur(problem, holds, 0) + hold_value_eur(problem, holds, 1)
    )


def _problem_flat_rising():
    from tests.ems.optimizer.test_hold_value import _problem

    return _problem([0.20, 0.30, 0.35])


def test_hold_run_value_is_none_without_a_plain_hold_or_later_step() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import hold_run_value_eur
    from tests.ems.optimizer.test_hold_value import _hold_plan, _plan, _problem, _step

    problem = _problem([0.20, 0.35, 0.30])
    no_hold = _plan([_step(0, imp=0.0, dis=1.0), _step(1, charge=1.0)])
    assert hold_run_value_eur(_problem([0.2, 0.3]), no_hold) is None
    assert hold_run_value_eur(_problem([0.20]), _hold_plan(1)) is None
    assert hold_run_value_eur(problem, _hold_plan(3)) is not None


def test_benefit_is_the_hold_value_not_the_whole_plan(monkeypatch) -> None:
    import custom_components.alpha_ems_manager.ems_bridge as bridge
    from custom_components.alpha_ems_manager.ems.insight.self_consumption_compare import (  # noqa: E501
        StrategyResult,
    )

    problem, plan = _hold_run_fixtures()

    def result(import_cost):
        return StrategyResult(import_cost, 0.0, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    # The whole plan beats self-consumption by EUR 0.44 (night charge etc.).
    monkeypatch.setattr(bridge, "plan_holds", lambda p, r: True)
    monkeypatch.setattr(bridge, "lp_result", lambda *a, **k: result(0.50))
    monkeypatch.setattr(
        bridge, "simulate_self_consumption", lambda *a, **k: result(0.94)
    )
    report = bridge.holding_benefit_report(problem, plan, OK)
    assert report == {
        "benefit_eur": 0.15,
        "benefit_cumulative_eur": 0.15,
        "plan_vs_self_consumption_eur": 0.44,
        "basis": "hold_run",
    }


def test_plan_without_hold_quarters_gives_no_hold_value_with_reasons(
    monkeypatch,
) -> None:
    import custom_components.alpha_ems_manager.ems_bridge as bridge
    from custom_components.alpha_ems_manager.ems.insight.self_consumption_compare import (  # noqa: E501
        StrategyResult,
    )
    from tests.ems.optimizer.test_hold_value import _plan, _problem, _step

    plan = _plan([_step(0, imp=0.0, dis=1.0), _step(1, imp=0.0, dis=1.0)])
    result = StrategyResult(1.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    monkeypatch.setattr(bridge, "plan_holds", lambda p, r: True)
    monkeypatch.setattr(bridge, "lp_result", lambda *a, **k: result)
    monkeypatch.setattr(bridge, "simulate_self_consumption", lambda *a, **k: result)
    report = bridge.holding_benefit_report(_problem([0.2, 0.3]), plan, OK)
    assert report is not None
    assert report["benefit_eur"] is None
    assert report["plan_vs_self_consumption_eur"] == 0.0
    assert report["reasons"] == "no_hold_run_value"


def test_holding_payload_carries_old_and_cumulative_side_by_side() -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
        DecisionBenefit,
        holding_payload,
    )

    benefit = DecisionBenefit(0.44, "self_consumption")
    out = holding_payload(benefit, 1.351, 0.149)
    assert out["benefit_eur"] == 1.35  # old key unchanged
    assert out["benefit_cumulative_eur"] == 0.15
    legacy = holding_payload(benefit, 1.351)
    assert legacy["benefit_eur"] == 1.35
    assert legacy["benefit_cumulative_eur"] is None
