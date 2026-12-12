"""Cash, attribution, model value and forecast are distinguishable at the figure.

**The basis map existed for four releases and the entity could not see it.** It
lives in the ledger block, which reaches the diagnostics download and nothing else.
An operator reading the Economic Value sensor saw a dozen adjacent euro attributes
spanning four different kinds of number -- cash from a meter, energy split by an
attribution rule, a planner valuation of energy that exists, and a forecast of energy
that has not moved -- distinguished only by their names, on an entity Home Assistant
labels ``MONETARY``. Adding a hurdle rate to a cash total was then a matter of
reading two attribute names and assuming.

So the basis is projected up to the entity, from the same map, and an unclassified
euro figure says so rather than being quietly left out: an attribute with *no* entry
and one whose entry is "nobody classified this" look identical to a reader who only
sees the ones that are present, and only the second is worth noticing.
"""

from __future__ import annotations

from custom_components.alpha_ems_manager.const import (
    LEDGER_BASES,
    LEDGER_BASIS_ATTRIBUTED,
    LEDGER_BASIS_FORECAST,
    LEDGER_BASIS_MEASURED,
    LEDGER_BASIS_PLANNER_DERIVED,
    LEDGER_BASIS_UNCLASSIFIED,
)
from custom_components.alpha_ems_manager.realized import _basis_map


def test_the_seventh_word_separates_a_forecast_from_a_valuation() -> None:
    """**``planner_derived`` was carrying two different claims.**

    A closing inventory value is the optimiser's valuation of energy that *exists*;
    the remaining expected value is its estimate of energy that has not moved yet,
    over prices and a load forecast that will both be wrong to some degree. Both come
    from the planner, and only one can still be falsified by the weather. A reader
    told the same word about both cannot tell which figure a cloudy afternoon moves.
    """
    basis = _basis_map()

    assert LEDGER_BASIS_FORECAST in LEDGER_BASES
    assert (
        basis["today_accounting.remaining_expected_today_eur"] == LEDGER_BASIS_FORECAST
    )
    assert basis["closing_inventory_value_eur"] == LEDGER_BASIS_PLANNER_DERIVED


def test_a_total_is_no_stronger_than_its_weakest_addend() -> None:
    """Two corrections, one rule.

    ``realised_net_value_eur`` was labelled ``measured`` while one of its addends is
    ``attributed``; the day total was labelled ``planner_derived`` while one of its
    addends is a forecast. A basis map that upgrades a figure's honesty by summing it
    is worse than no basis map at all.
    """
    basis = _basis_map()

    assert basis["avoided_import_value_eur"] == LEDGER_BASIS_ATTRIBUTED
    assert basis["realised_net_value_eur"] == LEDGER_BASIS_ATTRIBUTED
    assert (
        basis["today_accounting.total_economic_value_today_eur"]
        == LEDGER_BASIS_FORECAST
    )


def test_the_corrected_comparator_and_its_legs_are_measured() -> None:
    """Four cash legs and the two differences built from them.

    No attribution rule, no model constant, no planner valuation -- which is exactly
    what makes them the only figures in this module an investment return may be
    built on.
    """
    basis = _basis_map()

    for name in (
        "no_battery_import_kwh",
        "no_battery_export_kwh",
        "no_battery_cost_eur",
        "no_battery_export_revenue_eur",
        "no_battery_net_cash_eur",
        "battery_benefit_eur",
    ):
        assert basis[name] == LEDGER_BASIS_MEASURED, name


def test_unclassified_is_not_one_of_the_kinds_of_number() -> None:
    """It is the *absence* of a basis, not a seventh kind.

    Admitting it to the vocabulary would make "we did not classify this" a valid
    answer to "what kind of number is this", which is the opposite of what the
    vocabulary is for.
    """
    assert LEDGER_BASIS_UNCLASSIFIED not in LEDGER_BASES
