"""Hold gate: a zero plan benefit must not mask the holding value (#4444)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import diagnostics
from custom_components.alpha_ems_manager.coordinator import (
    _hold_gate_benefit,
    write_budget_infeasible_steps,
)
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    REASON_BELOW_MIN_BENEFIT,
    AssessConfig,
    PlannedHold,
    _gate_benefit,
    assess,
    hold_gate_benefit_choices,
)

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)


def _coord(plan, holding, worthy=False):
    return SimpleNamespace(
        config=SimpleNamespace(hold_value_worthy=worthy),
        decision_explanation=SimpleNamespace(benefit_eur=plan),
        holding_benefit={"benefit_eur": holding},
    )


@pytest.mark.parametrize(
    ("plan", "holding", "legacy", "candidate"),
    [
        (0.0, 0.5, 0.0, 0.5),
        (0.5, 0.9, 0.5, 0.5),  # AC-6: a positive plan benefit wins
        (0.0, 0.0, 0.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
        (0.0, None, 0.0, 0.0),
        (0.0, math.nan, 0.0, 0.0),
        (None, 0.5, 0.5, 0.5),
        (math.nan, 0.5, 0.5, 0.5),
        (True, 0.5, 0.5, 0.5),
        (0, 0.5, 0.0, 0.5),
        (None, None, None, None),
        (-0.1, 0.5, -0.1, -0.1),
    ],
)
def test_choices(plan, holding, legacy, candidate) -> None:
    c = hold_gate_benefit_choices(plan, holding)
    assert c["legacy_eur"] == legacy
    assert c["candidate_eur"] == candidate


@pytest.mark.parametrize("worthy", [False, True])
def test_gate_benefit_and_assess(worthy) -> None:
    hold = PlannedHold(NOW.timestamp(), 1800.0, 0.0, 0.5)
    assert _gate_benefit(hold) == 0.0
    assert _gate_benefit(hold, worthy) == (0.5 if worthy else 0.0)
    config = AssessConfig(
        hold_value_worthy=worthy,
        day_end_ts=NOW.timestamp() + 86400,
        now_ts=NOW.timestamp(),
    )
    reasons = [v.reason for v in assess([hold], [], 0, config).verdicts]
    assert (REASON_BELOW_MIN_BENEFIT in reasons) is (not worthy)
    positive = PlannedHold(NOW.timestamp(), 1800.0, 0.5, 0.9)
    assert _gate_benefit(positive, worthy) == 0.5


@pytest.mark.parametrize("worthy", [False, True])
def test_hold_gate_benefit_coordinator(worthy) -> None:
    assert _hold_gate_benefit(_coord(0.0, 0.5)) == 0.0
    assert _hold_gate_benefit(_coord(0.0, 0.5), worthy) == (0.5 if worthy else 0.0)
    assert _hold_gate_benefit(_coord(0.5, 0.9), worthy) == 0.5
    assert _hold_gate_benefit(_coord(None, 0.5), worthy) == 0.5
    assert _hold_gate_benefit(_coord(None, True), worthy) is None
    assert _hold_gate_benefit(_coord(0.0, None), worthy) == 0.0


class _Writer:
    def write_counters(self, _day):
        return 0, 0, None


def _rows():
    return [
        {
            "start": (NOW + timedelta(minutes=15 * i)).isoformat(),
            "action": "hold",
            "battery_kw": 0.0,
        }
        for i in range(8)
    ] + [
        {
            "start": (NOW + timedelta(minutes=120)).isoformat(),
            "action": "self_consume",
            "battery_kw": 0.0,
        }
    ]


@pytest.mark.parametrize("worthy", [False, True])
def test_write_budget_infeasible_steps_agrees(worthy) -> None:
    c = _coord(0.0, 0.5, worthy)
    c.backup_reserve = _Writer()
    steps = write_budget_infeasible_steps(c, _rows(), NOW)
    assert bool(steps) is (not worthy)


def test_shadow_block() -> None:
    for worthy in (False, True):
        block = diagnostics._write_feasibility_block(_coord(0.0, 0.5, worthy))
        assert block["hold_gate_benefit_shadow"] == {
            "available": True,
            "plan_benefit_eur": 0.0,
            "holding_value_eur": 0.5,
            "chosen_eur": 0.5,
            "would_change_outcome": True,
        }
    pos = diagnostics._write_feasibility_block(_coord(0.5, 0.9))
    assert pos["hold_gate_benefit_shadow"]["chosen_eur"] == 0.5
    assert pos["hold_gate_benefit_shadow"]["would_change_outcome"] is False
    empty = diagnostics._write_feasibility_block(SimpleNamespace())
    assert empty["hold_gate_benefit_shadow"]["available"] is False


# -- #4587 AC-8: display fields are never a gate input ----------------------


def _with_display(plan, holding, display):
    from custom_components.alpha_ems_manager.ems.insight.decision_text import (
        DecisionExplanation,
    )

    kwargs = (
        {
            "display_benefit_eur": 9.99,
            "display_alternative": "discharge_now",
            "display_alternative_cost_eur": 12.0,
            "display_chosen_cost_eur": 2.01,
            "display_reasons": (),
        }
        if display
        else {}
    )
    c = _coord(plan, holding, True)
    c.decision_explanation = DecisionExplanation(
        action="charge" if plan is not None and plan < 0.01 else "hold",
        text_en="",
        text_nl="",
        benefit_eur=plan,
        alternative="",
        tariffs_confirmed=True,
        reasons=("no_alternative",),
        **kwargs,
    )
    c.backup_reserve = _Writer()
    return c


@pytest.mark.parametrize("plan", [None, 0.0, 0.5])
@pytest.mark.parametrize("holding", [None, 0.5, 1.06])
def test_gate_helpers_ignore_the_display_fields(plan, holding) -> None:
    from custom_components.alpha_ems_manager.coordinator import (
        _financial_keep_for_low_benefit_charge,
    )

    results = []
    for display in (False, True):
        c = _with_display(plan, holding, display)
        c._financial_last = None
        results.append(
            (
                _hold_gate_benefit(c),
                _hold_gate_benefit(c, True),
                write_budget_infeasible_steps(c, _rows(), NOW),
                _financial_keep_for_low_benefit_charge(c, _rows(), NOW),
                c.decision_explanation.benefit_eur,
                c.decision_explanation.reasons,
            )
        )
    assert results[0] == results[1]
