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


def _window_profile_reasons(
    resolutions: Sequence[Resolution] | None,
    window_dates: Sequence[date],
    options: TariffOptions | None,
    supplier_configured: bool,
) -> set[str]:
    """Per-quarter profile reasons: unconfirmed or missing, first date only."""
    reasons: set[str] = set()
    pairs = (
        list(zip(window_dates, resolutions, strict=True))
        if resolutions is not None and len(resolutions) == len(window_dates)
        else []
    )
    confirm = [d for d, r in pairs if r.needs_confirmation]
    if confirm:
        reasons.add(f"profile_needs_confirmation:{min(confirm).isoformat()}")
    missing = [d for d, r in pairs if supplier_configured and r.profile is None]
    if supplier_configured and options is not None:
        in_window = set(window_dates)
        missing += [d for d in options.unresolved_profile_dates if d in in_window]
    if missing:
        reasons.add(f"no_profile_for_quarter:{min(missing).isoformat()}")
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
    resolutions: Sequence[Resolution] | None = None,
) -> TariffAssessment:
    """Assess the tariffs of the window starting on ``local_date``.

    ``supplier_configured`` means a supplier and contract are set: without a
    resolved profile the prices are then guesses, so the result is unconfirmed.

    Equal import and export prices are correct under net metering, so they are
    compared only for steps on or after ``netting_ends``. ``starts`` (one per
    price step, localised with ``tz``) gives each step its date; without it the
    whole window counts as ``local_date``. The statutory check covers every
    distinct date of ``starts``.

    ``resolutions`` (one per price step, from the profile timeline) makes every
    quarter count: a quarter that needs confirmation gives
    ``profile_needs_confirmation:<date>`` (the old-profile fallback of
    ``terms.resolve`` included), a quarter without a profile while a supplier
    is configured, or on a date of ``options.unresolved_profile_dates``, gives
    ``no_profile_for_quarter:<date>``. One reason per kind, first date only.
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
    reasons.update(
        _window_profile_reasons(resolutions, window_dates, options, supplier_configured)
    )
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
