"""A synthetic rule set whose 2027 statutory values are announced.

The bundled 2027 energy tax and tax reduction are confirmed since #3390
(Ministry of Finance document). Tests of the announced-tax gate use this set,
so they keep covering the announced behaviour without the bundled status.
"""

from __future__ import annotations

import dataclasses

from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    ANNOUNCED,
    DUTCH_RULES,
    RuleSet,
    RuleValue,
)


def announced_2027_rules(base: RuleSet = DUTCH_RULES) -> RuleSet:
    """``base`` with the 2027 energy tax and tax reduction marked announced."""

    def announced(rv: RuleValue) -> RuleValue:
        return RuleValue(rv.value, ANNOUNCED, "synthetic announced value")

    return dataclasses.replace(
        base,
        years=tuple(
            dataclasses.replace(
                y,
                energy_tax_eur_kwh=announced(y.energy_tax_eur_kwh),
                tax_reduction_eur_year=announced(y.tax_reduction_eur_year),
            )
            if y.year == 2027
            else y
            for y in base.years
        ),
    )


ANNOUNCED_RULES = announced_2027_rules()
