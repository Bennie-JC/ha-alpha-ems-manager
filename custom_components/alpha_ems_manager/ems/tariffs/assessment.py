"""Are the tariffs the optimizer is about to use confirmed? One pure check.

The result travels on the bridge snapshot and blocks arbitrage in the LP when
it is not confirmed, so a plan never rests on guessed prices. No I/O and no
amounts: reasons are names only, sorted and without duplicates.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from .from_options import TariffOptions
from .rules import CONFIRMED, DUTCH_RULES, RuleSet
from .terms import Resolution, uncertain_terms, unconfirmed_kinds

_ENERGY_TAX = "energy_tax_eur_kwh"


@dataclass(frozen=True)
class TariffAssessment:
    """Whether the tariffs are confirmed, with the named reasons if not."""

    confirmed: bool
    reasons: tuple[str, ...] = ()


def _statutory_status(
    resolution: Resolution | None, rule_set: RuleSet, local_date: date
) -> set[str]:
    """Reason codes for unconfirmed statutory fields (energy tax, VAT).

    Single lookup point: the per-field status API of #1167 replaces the body
    here without changing ``assess_tariffs``.
    """
    reasons: set[str] = set()
    if _ENERGY_TAX in uncertain_terms(resolution, rule_set, local_date):
        reasons.add("missing_energy_tax")
    vat = rule_set.vat
    if vat.status != CONFIRMED or vat.value is None:
        reasons.add("missing_vat")
    return reasons


def assess_tariffs(
    options: TariffOptions | None,
    resolution: Resolution | None,
    local_date: date,
    rule_set: RuleSet = DUTCH_RULES,
    import_prices: Sequence[float] | None = None,
    export_prices: Sequence[float] | None = None,
    supplier_configured: bool = False,
) -> TariffAssessment:
    """Assess the tariffs of the window starting on ``local_date``.

    ``supplier_configured`` means a supplier and contract are set: without a
    resolved profile the prices are then guesses, so the result is unconfirmed.
    """
    reasons = _statutory_status(resolution, rule_set, local_date)
    profile = resolution.profile if resolution else None
    reasons.update(
        f"unconfirmed_supplier_profile:{k}" for k in unconfirmed_kinds(profile)
    )
    if supplier_configured and profile is None:
        reasons.add("unconfirmed_supplier_profile")
    if options is None:
        reasons.add("no_tariff_options")
    if (
        import_prices
        and export_prices
        and len(import_prices) == len(export_prices)
        and all(i == e for i, e in zip(import_prices, export_prices, strict=True))
    ):
        reasons.add("import_equals_export")
    return TariffAssessment(not reasons, tuple(sorted(reasons)))
