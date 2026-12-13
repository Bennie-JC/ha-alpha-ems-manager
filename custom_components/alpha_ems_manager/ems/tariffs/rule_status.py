"""Per-field status of the statutory tariff rules on a local date.

Pure Python: no Home Assistant imports and no clock. The date and the override
flags are parameters; the caller reads them from its config. A value that is
not known stays ``None`` and is ``missing``, never 0.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from .rules import CONFIRMED, DUTCH_RULES, MISSING, RuleSet, RuleValue, rules_at

FieldState = Literal["confirmed", "announced", "missing", "override"]

OVERRIDE: FieldState = "override"

FIELD_ENERGY_TAX = "energy_tax_eur_kwh"
FIELD_TAX_REDUCTION = "tax_reduction_eur_year"
FIELD_VAT = "vat"
FIELD_NETTING_END = "netting_end"


@dataclass(frozen=True)
class FieldStatus:
    """Status of one statutory field; ``value`` is None when not known."""

    name: str
    status: FieldState
    value: float | str | None
    source: str


def _field(name: str, rv: RuleValue, overridden: bool) -> FieldStatus:
    if overridden:
        return FieldStatus(name, OVERRIDE, rv.value, "User-configured")
    status: FieldState = (
        MISSING if rv.value is None and name != FIELD_NETTING_END else rv.status
    )
    return FieldStatus(name, status, rv.value, rv.source)


def tariff_rule_statuses(
    rules: RuleSet,
    local_date: date,
    *,
    energy_tax_override: bool = False,
    tax_reduction_override: bool = False,
) -> tuple[FieldStatus, ...]:
    """Status of energy tax, tax reduction, VAT and netting end on a date."""
    period = rules_at(local_date, rules)
    end = rules.netting_end_value
    netting = FieldStatus(
        FIELD_NETTING_END,
        end.status,
        rules.netting_ends.isoformat() if end.status != MISSING else None,
        end.source,
    )
    return (
        _field(FIELD_ENERGY_TAX, period.energy_tax_eur_kwh, energy_tax_override),
        _field(
            FIELD_TAX_REDUCTION, period.tax_reduction_eur_year, tax_reduction_override
        ),
        _field(FIELD_VAT, rules.vat, False),
        netting,
    )


def tariff_rules_confirmed(
    local_date: date,
    rules: RuleSet = DUTCH_RULES,
    *,
    energy_tax_override: bool = False,
    tax_reduction_override: bool = False,
) -> bool:
    """True only when every field the price path needs is confirmed or override."""
    return all(
        f.status in (CONFIRMED, OVERRIDE)
        for f in tariff_rule_statuses(
            rules,
            local_date,
            energy_tax_override=energy_tax_override,
            tax_reduction_override=tax_reduction_override,
        )
    )
