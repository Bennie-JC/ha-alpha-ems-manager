"""Dutch tariff rule set for 2026/2027, with a confirmation status per value.

Pure Python, no Home Assistant imports. Only public rule values are held here.

Re-check the 2027 values (energy tax and tax reduction) against the
Belastingdienst tables once the Eerste Kamer has voted; until then they stay
``unconfirmed``. A value that is not known is ``None``, never 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

Status = Literal["confirmed", "unconfirmed"]

CONFIRMED: Status = "confirmed"
UNCONFIRMED: Status = "unconfirmed"


@dataclass(frozen=True)
class RuleValue:
    """One rule value (None = not known), its status and a source note."""

    value: float | None
    status: Status
    source: str
    source_url: str | None = None


@dataclass(frozen=True)
class YearRules:
    """Rule values valid for one calendar year; money in EUR, excl. VAT."""

    year: int
    energy_tax_eur_kwh: RuleValue
    tax_reduction_eur_year: RuleValue


@dataclass(frozen=True)
class RuleSet:
    """Dutch rule set: per-year values plus the VAT rate and the netting end."""

    years: tuple[YearRules, ...]
    vat: RuleValue
    netting_ends: date


RULES_2026 = YearRules(
    year=2026,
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
    energy_tax_eur_kwh=RuleValue(
        0.0880,
        UNCONFIRMED,
        "Passed the Tweede Kamer on 2026-11-12; the Eerste Kamer has not "
        "decided. Re-check after that vote.",
    ),
    tax_reduction_eur_year=RuleValue(
        519.58,
        UNCONFIRMED,
        "Per connection, excl. VAT; from secondary sources only.",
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
    return rows


def rules_for(local_date: date, rules: RuleSet = DUTCH_RULES) -> YearRules:
    """Rules of the year of ``local_date``; the nearest year outside the set."""
    first, last = rules.years[0], rules.years[-1]
    if local_date.year <= first.year:
        return first
    if local_date.year >= last.year:
        return last
    return next(y for y in rules.years if y.year == local_date.year)


def energy_tax_at(
    local_date: date, rules: RuleSet = DUTCH_RULES
) -> tuple[float | None, Status]:
    """Energy tax (EUR/kWh excl. VAT) and its status on a local date.

    Switches from the 2026 to the 2027 value on 2027-01-01.
    """
    tax = rules_for(local_date, rules).energy_tax_eur_kwh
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
