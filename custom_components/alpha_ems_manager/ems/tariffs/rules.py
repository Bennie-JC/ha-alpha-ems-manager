"""Dutch tariff rule set for 2026/2027, with a confirmation status per value.

Pure Python, no Home Assistant imports. Only public rule values are held here.

Re-check the 2027 values (energy tax and tax reduction) against the
Belastingdienst tables once the Eerste Kamer has voted; until then they stay
``announced``. A value that is not known is ``None``, never 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date
from itertools import pairwise
from typing import Any, Literal

Status = Literal["confirmed", "announced", "missing"]

CONFIRMED: Status = "confirmed"
ANNOUNCED: Status = "announced"
MISSING: Status = "missing"
# Legacy name still imported by assessment.py and its tests.
UNCONFIRMED: Status = MISSING


@dataclass(frozen=True)
class RuleValue:
    """One rule value (None = not known), its status and a source note."""

    value: float | None
    status: Status
    source: str
    source_url: str | None = None


@dataclass(frozen=True)
class YearRules:
    """One rule period (named after its calendar year); money in EUR, excl. VAT.

    The period applies from ``valid_from`` until the next period starts.
    ``valid_from`` defaults to 1 January of ``year``.
    """

    year: int
    energy_tax_eur_kwh: RuleValue
    tax_reduction_eur_year: RuleValue
    valid_from: date | None = None

    def __post_init__(self) -> None:
        if self.valid_from is None:
            object.__setattr__(self, "valid_from", date(self.year, 1, 1))


@dataclass(frozen=True)
class RuleSet:
    """Dutch rule set: per-year values plus the VAT rate and the netting end."""

    years: tuple[YearRules, ...]
    vat: RuleValue
    netting_ends: date
    # Status and source of ``netting_ends`` (``value`` stays None: it is a date).
    netting_end_value: RuleValue = RuleValue(None, MISSING, "not set")


RULES_2026 = YearRules(
    year=2026,
    valid_from=date(2026, 1, 1),
    energy_tax_eur_kwh=RuleValue(
        0.09161,
        CONFIRMED,
        "Energy tax on electricity 2026, excl. VAT, up to 10,000 kWh per "
        "connection: Wet belastingen op milieugrondslag, art. 59(1)(c), "
        "version valid from 2026-01-01 (Stcrt. 2025-40375).",
        "https://wetten.overheid.nl/jci1.3:c:BWBR0007168&hoofdstuk=4&artikel=59"
        "&z=2026-01-01&g=2026-01-01",
    ),
    tax_reduction_eur_year=RuleValue(
        519.80,
        CONFIRMED,
        "Tax reduction (heffingskorting) 2026 per connection: Wet belastingen "
        "op milieugrondslag, art. 63(1), version valid from 2026-01-01 "
        "(BWBR0007168).",
        "https://wetten.overheid.nl/BWBR0007168/2026-01-01",
    ),
)

RULES_2027 = YearRules(
    year=2027,
    valid_from=date(2027, 1, 1),
    energy_tax_eur_kwh=RuleValue(
        0.08802,
        CONFIRMED,
        "Energy tax on electricity 2027, excl. VAT, 0 - 2,900 kWh and up to "
        "10,000 kWh per connection: Ministry of Finance 'Belangrijkste "
        "wijzigingen belastingen 2027' v1.0, table 8 (0,09161 in 2026, 0,08802 "
        "in 2027). Belastingplan 2027 (Stb. 2026, 484) does not amend Wbm art. "
        "59/63; the statute text on wetten.overheid.nl was not read (#3390).",
        "https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/"
        "069a9693-c0ec-4c94-ac6e-249532632171",
    ),
    tax_reduction_eur_year=RuleValue(
        519.58,
        CONFIRMED,
        "Per connection, excl. VAT: same document, section 3.1.1 and table 35 "
        "(519,80 in 2026, 519,58 in 2027); also the Eerste Kamer letter of "
        "2026-09-18 (corrected fiscal key table) (#3390).",
        "https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/"
        "069a9693-c0ec-4c94-ac6e-249532632171",
    ),
)

DUTCH_RULES = RuleSet(
    years=(RULES_2026, RULES_2027),
    vat=RuleValue(
        0.21,
        CONFIRMED,
        "Dutch standard VAT rate.",
        "https://business.gov.nl/finance-and-taxes/vat/vat-rates-and-exemptions/",
    ),
    netting_ends=date(2027, 1, 1),
    netting_end_value=RuleValue(
        None,
        CONFIRMED,
        "Net metering (salderingsregeling) stops from 1 January 2027: "
        "Rijksoverheid page 'Salderingsregeling stopt in 2027'. The date "
        "itself is RuleSet.netting_ends; this entry holds its status and source.",
        "https://www.rijksoverheid.nl/themas/klimaat-milieu-en-natuur/"
        "energie-thuis/salderingsregeling",
    ),
)


def rules_from_registry(registry: Any, base: RuleSet = DUTCH_RULES) -> RuleSet:
    """``base`` with the registry's dated statutory values laid over it.

    A registry year replaces the ``base`` period of the same year; years the
    registry does not carry keep the ``base`` value (the constants above), so a
    registry without ``statutory_rules`` returns ``base`` unchanged.
    """
    statutory = getattr(registry, "statutory_rules", ())
    if not statutory:
        return base
    periods = {y.year: y for y in base.years}
    for s in statutory:
        status: Status = CONFIRMED if s.status == "confirmed" else ANNOUNCED
        src = s.note or "Statutory rate from the supplier registry file."
        url = s.source_url
        periods[s.year] = YearRules(
            year=s.year,
            valid_from=s.valid_from,
            energy_tax_eur_kwh=RuleValue(s.energy_tax_eur_kwh, status, src, url),
            tax_reduction_eur_year=RuleValue(
                s.tax_reduction_eur_year, status, src, url
            ),
        )
    return replace(
        base, years=tuple(sorted(periods.values(), key=lambda y: y.valid_from))
    )


def describe(rules: RuleSet = DUTCH_RULES) -> list[dict[str, object]]:
    """Read-only list of every rule value with its status and source.

    One row per value: ``year`` (None for values that hold for all years),
    ``name``, ``value``, ``status``, ``source`` and ``source_url``.
    """
    rows: list[dict[str, object]] = []

    def add(year: int | None, name: str, rv: RuleValue) -> None:
        rows.append(
            {
                "year": year,
                "name": name,
                "value": rv.value,
                "status": rv.status,
                "source": rv.source,
                "source_url": rv.source_url,
            }
        )

    for y in rules.years:
        add(y.year, "energy_tax_eur_kwh", y.energy_tax_eur_kwh)
        add(y.year, "tax_reduction_eur_year", y.tax_reduction_eur_year)
    add(None, "vat", rules.vat)
    # The date lives in ``netting_ends``; ``netting_end_value`` carries only the
    # status and source, so the row shows the date and a missing status maps to
    # no value.
    end = rules.netting_end_value
    rows.append(
        {
            "year": None,
            "name": "netting_end",
            "value": rules.netting_ends.isoformat() if end.status != MISSING else None,
            "status": end.status,
            "source": end.source,
            "source_url": end.source_url,
        }
    )
    return rows


def rules_at(local_date: date, rules: RuleSet = DUTCH_RULES) -> YearRules:
    """Rule period in force on ``local_date``.

    The last period whose ``valid_from`` is <= ``local_date``; dates before the
    first period use the first one.
    """
    chosen = rules.years[0]
    for period in rules.years:
        if period.valid_from is not None and period.valid_from <= local_date:
            chosen = period
    return chosen


def rules_for(local_date: date, rules: RuleSet = DUTCH_RULES) -> YearRules:
    """Alias of :func:`rules_at`, kept for existing callers."""
    return rules_at(local_date, rules)


def valid_from_ascending(rules: RuleSet = DUTCH_RULES) -> bool:
    """True when the periods' ``valid_from`` dates are strictly ascending."""
    dates = [y.valid_from for y in rules.years]
    return all(a < b for a, b in pairwise(dates))


def energy_tax_at(
    local_date: date, rules: RuleSet = DUTCH_RULES
) -> tuple[float | None, Status]:
    """Energy tax (EUR/kWh excl. VAT) and its status on a local date.

    Switches from the 2026 to the 2027 value on 2027-01-01.
    """
    tax = rules_at(local_date, rules).energy_tax_eur_kwh
    return tax.value, tax.status


def netting_active_at(local_date: date, rules: RuleSet = DUTCH_RULES) -> bool:
    """True while net metering still applies (before ``netting_ends``)."""
    return local_date < rules.netting_ends


def with_user_tax_reduction(
    rules: RuleSet, amount: float | str | None, valid_from: date | str | None
) -> RuleSet:
    """Rules with the user's tax reduction from ``valid_from`` onwards.

    Returns ``rules`` unchanged when the amount or the date is empty or not
    usable. ``YearRules`` is per whole year, so every year >= the calendar year
    of ``valid_from`` gets the user value (a ``valid_from`` of 2027-07-01 applies
    to the whole of 2027); earlier years keep their own value. The user value
    is ``CONFIRMED`` with source "User-configured".
    """
    raw_amount = str(amount if amount is not None else "").strip()
    if not raw_amount or not valid_from:
        return rules
    try:
        value = float(raw_amount)
        start = (
            valid_from
            if isinstance(valid_from, date)
            else date.fromisoformat(valid_from.strip())
        )
    except ValueError:
        return rules
    if not math.isfinite(value) or value < 0:
        return rules
    user = RuleValue(value, CONFIRMED, "User-configured", None)
    return replace(
        rules,
        years=tuple(
            replace(y, tax_reduction_eur_year=user) if y.year >= start.year else y
            for y in rules.years
        ),
    )
