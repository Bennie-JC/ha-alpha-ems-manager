"""Are the tariffs the optimizer is about to use confirmed? One pure check.

The result travels on the bridge snapshot and blocks arbitrage in the LP when
it is not confirmed, so a plan never rests on guessed prices. No I/O and no
amounts: reasons are names only, sorted and without duplicates.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from .from_options import TariffOptions, user_tax_at
from .rules import CONFIRMED, DUTCH_RULES, RuleSet, netting_active_at
from .terms import Resolution, uncertain_terms, unconfirmed_kinds

_ENERGY_TAX = "energy_tax_eur_kwh"


@dataclass(frozen=True)
class TariffAssessment:
    """Whether the tariffs are confirmed, with the named reasons if not."""

    confirmed: bool
    reasons: tuple[str, ...] = ()
    #: Non-blocking notices (unconfirmed fixed monthly amounts and bonuses).
    #: They never make the assessment unconfirmed and are never a 0 amount.
    notices: tuple[str, ...] = ()


def _statutory_status(
    resolution: Resolution | None,
    rule_set: RuleSet,
    local_dates: Sequence[date],
    options: TariffOptions | None = None,
) -> set[str]:
    """Reason codes for unconfirmed statutory fields (energy tax, VAT).

    Every distinct date of the window is assessed. A user tax value or table
    that covers a date clears ``missing_energy_tax`` for that date, as in
    ``tax_at``.

    Single lookup point: the per-field status API of #1167 replaces the body
    here without changing ``assess_tariffs``.
    """
    reasons: set[str] = set()
    for day in sorted(set(local_dates)):
        if options is not None and user_tax_at(options, day) is not None:
            continue
        if _ENERGY_TAX in uncertain_terms(resolution, rule_set, day):
            reasons.add("missing_energy_tax")
            break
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
    starts: Sequence[datetime] | None = None,
    tz: tzinfo | None = None,
) -> TariffAssessment:
    """Assess the tariffs of the window starting on ``local_date``.

    ``supplier_configured`` means a supplier and contract are set: without a
    resolved profile the prices are then guesses, so the result is unconfirmed.

    Equal import and export prices are correct under net metering, so they are
    compared only for steps on or after ``netting_ends``. ``starts`` (one per
    price step, localised with ``tz``) gives each step its date; without it the
    whole window counts as ``local_date``. The statutory check covers every
    distinct date of ``starts``.
    """
    window_dates = (
        [(t.astimezone(tz) if tz else t).date() for t in starts]
        if starts
        else [local_date]
    )
    reasons = _statutory_status(resolution, rule_set, window_dates, options)
    profile = resolution.profile if resolution else None
    reasons.update(
        f"unconfirmed_supplier_profile:{k}"
        for k in unconfirmed_kinds(profile, decision_relevant=True)
    )
    notices = tuple(
        f"unconfirmed_supplier_profile:{k}"
        for k in unconfirmed_kinds(profile, decision_relevant=False)
    )
    if supplier_configured and profile is None:
        reasons.add("unconfirmed_supplier_profile")
    if options is None:
        reasons.add("no_tariff_options")
    if import_prices and export_prices and len(import_prices) == len(export_prices):
        if starts is not None and len(starts) == len(import_prices):
            dates = window_dates
        else:
            dates = [local_date] * len(import_prices)
        pairs = [
            (i, e)
            for i, e, d in zip(import_prices, export_prices, dates, strict=True)
            if not netting_active_at(d, rule_set)
        ]
        if pairs and all(i == e for i, e in pairs):
            reasons.add("import_equals_export")
    return TariffAssessment(not reasons, tuple(sorted(reasons)), notices)
