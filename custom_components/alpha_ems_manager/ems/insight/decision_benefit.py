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


def holding_payload(benefit: DecisionBenefit) -> dict[str, object]:
    """The ``what_if.holding`` sub-dict: at most three scalar keys, no series."""
    out: dict[str, object] = {
        "benefit_eur": None
        if benefit.benefit_eur is None
        else round(benefit.benefit_eur, 2),
        "basis": benefit.alternative or PLAIN_SELF_CONSUMPTION,
    }
    if benefit.benefit_eur is None:
        out["reasons"] = ",".join(benefit.reasons)
    return out
