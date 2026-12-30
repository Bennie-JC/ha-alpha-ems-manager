"""Hold value with export below import (2027): exact old and cumulative euros.

Hand figures, synthetic prices. Four plain hold quarters import 1.0 kWh each at
0.20 EUR/kWh. The shared deliverable budget is (5.0 - 1.0) * 0.9 = 3.6 kWh, the
best later price is 0.40 (spread 0.20):

* old (per-quarter cap summed): 4 * 1.0 * 0.20 = 0.80
* cumulative (one budget): 3.6 * 0.20 = 0.72

With one later export price of 0.60 the spread is 0.40: 1.60 and 1.44. In that
case the later quarter is the only one where export is above import; every hold
quarter has export below import.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.coordinator import (
    _hold_gate_benefit,
    _holding_value,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (
    DecisionBenefit,
    holding_payload,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem
from custom_components.alpha_ems_manager.ems.optimizer.hold_value import (
    hold_run_value_cumulative_eur,
    hold_value_eur,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)

HOLDS = 4
IMPORT_NOW = 0.20
IMPORT_LATER = 0.40
EXPORT_NOW = 0.05
EXPORT_LATER = 0.10
EXPORT_LATER_HIGH = 0.60


def _problem(later_export: float) -> Problem:
    n = HOLDS + 1
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[IMPORT_NOW] * HOLDS + [IMPORT_LATER],
        export_price=[EXPORT_NOW] * HOLDS + [later_export],
        load_kwh=[1.0] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.9, 0.9),),
            standby_kw=0.0,
            wear_eur_per_dc_kwh=0.0,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=5.0,
    )


def _step(k: int, *, hold: bool) -> StepPlan:
    return StepPlan(
        step=k,
        import_kwh=1.0 if hold else 0.0,
        export_kwh=0.0,
        charge_ac_kwh=0.0,
        discharge_ac_kwh=0.0 if hold else 1.0,
        pv_used_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=5.0,
        stored_energy_value_eur_kwh=0.0,
    )


def _plan() -> PlanResult:
    steps = tuple(_step(k, hold=k < HOLDS) for k in range(HOLDS + 1))
    return PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=ObjectiveBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=steps,
        end_soc_kwh=5.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def _values(later_export: float) -> tuple[float, float]:
    problem, plan = _problem(later_export), _plan()
    old = 0.0
    for k in range(HOLDS):
        value = hold_value_eur(problem, plan, k)
        assert value is not None
        old += value
    cumulative = hold_run_value_cumulative_eur(problem, plan)
    assert cumulative is not None
    return old, cumulative


def _coordinator(*, option: bool, old=0.80, cumulative=0.72, plan_benefit=None):
    return SimpleNamespace(
        config=SimpleNamespace(hold_value_cumulative=option),
        holding_benefit={"benefit_eur": old, "benefit_cumulative_eur": cumulative},
        decision_explanation=SimpleNamespace(benefit_eur=plan_benefit),
    )


def test_export_is_below_import_in_every_hold_quarter() -> None:
    problem = _problem(EXPORT_LATER_HIGH)
    for k in range(HOLDS):
        assert problem.export_price[k] < problem.import_price[k]
    assert _problem(EXPORT_LATER).export_price[HOLDS] < IMPORT_LATER


def test_base_fixture_old_080_and_cumulative_072() -> None:
    old, cumulative = _values(EXPORT_LATER)
    assert old == pytest.approx(0.80)
    assert cumulative == pytest.approx(0.72)


def test_later_export_060_old_160_and_cumulative_144() -> None:
    old, cumulative = _values(EXPORT_LATER_HIGH)
    assert old == pytest.approx(1.60)
    assert cumulative == pytest.approx(1.44)


@pytest.mark.parametrize(
    ("later_export", "old", "cumulative"),
    [(EXPORT_LATER, 0.80, 0.72), (EXPORT_LATER_HIGH, 1.60, 1.44)],
)
def test_holding_payload_rounds_both_figures(later_export, old, cumulative) -> None:
    old_eur, cumulative_eur = _values(later_export)
    payload = holding_payload(DecisionBenefit(0.5, "alt"), old_eur, cumulative_eur)
    assert payload["benefit_eur"] == old
    assert payload["benefit_cumulative_eur"] == cumulative


@pytest.mark.parametrize(("option", "expected"), [(False, 0.80), (True, 0.72)])
def test_holding_value_follows_the_option(option, expected) -> None:
    old, cumulative = _values(EXPORT_LATER)
    coord = _coordinator(option=option, old=old, cumulative=cumulative)
    assert _holding_value(coord) == pytest.approx(expected)
    # The gate reads the same figure when the plan has no benefit of its own.
    assert _hold_gate_benefit(coord) == pytest.approx(expected)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), None])
def test_option_on_with_non_finite_cumulative_falls_back_to_old(bad) -> None:
    old, _ = _values(EXPORT_LATER)
    coord = _coordinator(option=True, old=old, cumulative=bad)
    assert _holding_value(coord) == pytest.approx(0.80)
    assert _hold_gate_benefit(coord) == pytest.approx(0.80)


def test_option_default_is_still_off() -> None:
    assert const.DEFAULT_HOLD_VALUE_CUMULATIVE is False
