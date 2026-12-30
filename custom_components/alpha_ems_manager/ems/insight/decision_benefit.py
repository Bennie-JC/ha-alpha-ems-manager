"""Euro benefit of the chosen action versus the best alternative.

Pure: no I/O, no Home Assistant imports. The cost of an action uses the same
price, wear and terminal-value inputs as the LP, so there is no second price
source. The figure is a model estimate (wear and terminal value are model
values), and it is never claimed on unconfirmed tariffs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..tariffs.assessment import TariffAssessment

# Negative benefits up to this size are solver noise and are clamped to 0.
SOLVER_TOLERANCE_EUR = 1e-6

CLAMPED_REASON = "clamped_solver_tolerance"
NO_ALTERNATIVE_REASON = "no_alternative"
NEGATIVE_BENEFIT_REASON = "chosen_worse_than_alternative"
RECOVERY_REASON = "recovery_charge"
NO_COST_INPUT_REASON = "no_cost_input"


@dataclass(frozen=True)
class ActionCost:
    """Money terms (EUR) of one feasible action over the decision window."""

    name: str
    import_cost_eur: float
    export_revenue_eur: float = 0.0
    wear_eur: float = 0.0
    terminal_value_eur: float = 0.0

    @property
    def cost_eur(self) -> float:
        """Net cost: import + wear - export revenue - terminal value."""
        return (
            self.import_cost_eur
            + self.wear_eur
            - self.export_revenue_eur
            - self.terminal_value_eur
        )


@dataclass(frozen=True)
class DecisionBenefit:
    """Benefit of the chosen action; ``None`` when no figure may be claimed."""

    benefit_eur: float | None
    alternative: str
    reasons: tuple[str, ...] = ()


def decision_benefit(
    chosen: ActionCost,
    alternatives: Sequence[ActionCost],
    tariff_assessment: TariffAssessment,
) -> DecisionBenefit:
    """Benefit of ``chosen`` versus the cheapest of ``alternatives``.

    Alternatives must be feasible under the LP's own limits. Unconfirmed
    tariffs give ``benefit_eur=None`` with the assessment's reason codes.
    Ties between alternatives go to the first one listed.
    """
    best = min(alternatives, key=lambda a: a.cost_eur, default=None)
    alt_name = best.name if best else ""
    if not tariff_assessment.confirmed:
        return DecisionBenefit(None, alt_name, tuple(tariff_assessment.reasons))
    if best is None:
        return DecisionBenefit(None, "", (NO_ALTERNATIVE_REASON,))
    benefit = best.cost_eur - chosen.cost_eur
    if benefit >= 0:
        return DecisionBenefit(benefit, best.name)
    if benefit >= -SOLVER_TOLERANCE_EUR:
        return DecisionBenefit(0.0, best.name, (CLAMPED_REASON,))
    # Chosen is clearly worse: report it instead of hiding it as 0.
    return DecisionBenefit(benefit, best.name, (NEGATIVE_BENEFIT_REASON,))


PLAIN_SELF_CONSUMPTION = "self_consumption"
#: ``benefit_eur`` is the value of the plain-hold quarters themselves.
HOLD_RUN_BASIS = "hold_run"
NO_HOLD_RUN_REASON = "no_hold_run_value"


def holding_payload(
    benefit: DecisionBenefit,
    hold_run_eur: float | None = None,
    hold_run_cumulative_eur: float | None = None,
) -> dict[str, object]:
    """The ``what_if.holding`` sub-dict: scalar keys only, no series.

    ``benefit_eur`` is the value of the hold itself (``hold_run_eur``, the sum of
    the plain-hold quarter values; a screening value that ignores later discharge
    capacity limits). ``benefit_cumulative_eur`` is the same run with one
    deliverable-energy budget shared over the run (the corrected value, shown
    next to the old one). For the same hold quarters it is never above
    ``benefit_eur`` (a shared budget can only lower the value) and equals it
    when the budget does not bind. ``plan_vs_self_consumption_eur`` is the whole
    plan against plain self-consumption, kept as its own figure. ``reasons``
    appears when ``benefit_eur`` is ``None``.
    """
    plan_vs = benefit.benefit_eur
    # No claim on unconfirmed tariffs, same as the plan figure.
    hold = hold_run_eur if plan_vs is not None else None
    out: dict[str, object] = {
        "benefit_eur": None if hold is None else round(hold, 2),
        "benefit_cumulative_eur": (
            None
            if hold is None or hold_run_cumulative_eur is None
            else round(hold_run_cumulative_eur, 2)
        ),
        "plan_vs_self_consumption_eur": None if plan_vs is None else round(plan_vs, 2),
        "basis": HOLD_RUN_BASIS,
    }
    if hold is None:
        reasons = benefit.reasons if plan_vs is None else (NO_HOLD_RUN_REASON,)
        out["reasons"] = ",".join(reasons)
    return out
