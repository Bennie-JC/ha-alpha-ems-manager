"""Per-field status of the statutory tariff rules."""

from __future__ import annotations

import dataclasses
from datetime import date

from custom_components.alpha_ems_manager.ems.tariffs import rule_status as rs
from custom_components.alpha_ems_manager.ems.tariffs import rules


def _by_name(d: date, **kw):
    return {f.name: f for f in rs.tariff_rule_statuses(rules.DUTCH_RULES, d, **kw)}


def test_2026_all_confirmed():
    f = _by_name(date(2026, 6, 1))
    assert set(f) == {
        "energy_tax_eur_kwh",
        "tax_reduction_eur_year",
        "vat",
        "netting_end",
    }
    assert {x.status for x in f.values()} == {"confirmed"}
    assert f["netting_end"].value == "2027-01-01"
    assert rs.tariff_rules_confirmed(date(2026, 6, 1))


def test_2027_tax_and_reduction_confirmed():
    # #3390: confirmed by the Ministry of Finance document.
    f = _by_name(date(2027, 1, 1))
    assert f["energy_tax_eur_kwh"].status == "confirmed"
    assert f["energy_tax_eur_kwh"].value == 0.08802
    assert f["tax_reduction_eur_year"].status == "confirmed"
    assert f["vat"].status == "confirmed"
    assert f["netting_end"].status == "confirmed"
    assert rs.tariff_rules_confirmed(date(2027, 1, 1))


def test_override_applies_to_that_field_only():
    f = _by_name(date(2027, 1, 1), energy_tax_override=True)
    assert f["energy_tax_eur_kwh"].status == "override"
    assert f["tax_reduction_eur_year"].status == "confirmed"
    assert rs.tariff_rules_confirmed(date(2027, 1, 1), energy_tax_override=True)
    assert rs.tariff_rules_confirmed(
        date(2027, 1, 1), energy_tax_override=True, tax_reduction_override=True
    )


def test_none_value_is_missing_never_zero():
    unset = rules.RuleValue(None, rules.CONFIRMED, "x")
    custom = dataclasses.replace(
        rules.DUTCH_RULES,
        years=tuple(
            dataclasses.replace(y, energy_tax_eur_kwh=unset)
            for y in rules.DUTCH_RULES.years
        ),
    )
    f = {x.name: x for x in rs.tariff_rule_statuses(custom, date(2026, 6, 1))}
    assert f["energy_tax_eur_kwh"].status == "missing"
    assert f["energy_tax_eur_kwh"].value is None
    assert not rs.tariff_rules_confirmed(date(2026, 6, 1), custom)


def test_default_netting_end_value_is_missing():
    bare = rules.RuleSet(
        rules.DUTCH_RULES.years, rules.DUTCH_RULES.vat, date(2027, 1, 1)
    )
    assert bare.netting_end_value.status == "missing"
    f = {x.name: x for x in rs.tariff_rule_statuses(bare, date(2026, 6, 1))}
    assert f["netting_end"].status == "missing"
    assert f["netting_end"].value is None
    assert not rs.tariff_rules_confirmed(date(2026, 6, 1), bare)


def test_dutch_rules_netting_end_value_is_confirmed():
    assert rules.DUTCH_RULES.netting_end_value.status == "confirmed"
    assert rules.DUTCH_RULES.netting_end_value.source


def test_2027_energy_tax_is_confirmed_via_rule_statuses():
    # #3390: the 0.08802 energy tax is confirmed (Frank purchase_markup is separate).
    for day in (date(2027, 1, 1), date(2027, 6, 1)):
        tax = _by_name(day)["energy_tax_eur_kwh"]
        assert tax.value == 0.08802
        assert tax.status == "confirmed"
    assert rules.RULES_2027.energy_tax_eur_kwh.status == rules.CONFIRMED
