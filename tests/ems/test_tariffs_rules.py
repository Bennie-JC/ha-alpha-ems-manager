from datetime import date

from custom_components.alpha_ems_manager.ems.tariffs import rules


def test_energy_tax_switches_on_2027_01_01():
    assert rules.energy_tax_at(date(2026, 12, 31)) == (0.09161, "confirmed")
    assert rules.energy_tax_at(date(2027, 1, 1)) == (0.0880, "unconfirmed")
    assert rules.energy_tax_at(date(2026, 1, 1)) == (0.09161, "confirmed")


def test_2027_values_are_unconfirmed():
    y = rules.RULES_2027
    assert y.energy_tax_eur_kwh.status == "unconfirmed"
    assert y.tax_reduction_eur_year.status == "unconfirmed"
    assert y.tax_reduction_eur_year.value == 519.58


def test_missing_value_is_none_not_zero():
    assert rules.RULES_2026.tax_reduction_eur_year.value is None


def test_netting_end_and_vat():
    assert rules.DUTCH_RULES.netting_ends == date(2027, 1, 1)
    assert rules.netting_active_at(date(2026, 12, 31))
    assert not rules.netting_active_at(date(2027, 1, 1))
    assert rules.DUTCH_RULES.vat.value == 0.21


def test_every_value_has_a_source():
    for y in rules.DUTCH_RULES.years:
        assert y.energy_tax_eur_kwh.source and y.tax_reduction_eur_year.source


def test_dates_outside_the_set_use_nearest_year():
    assert rules.energy_tax_at(date(2025, 6, 1))[0] == 0.09161
    assert rules.energy_tax_at(date(2030, 6, 1))[0] == 0.0880
