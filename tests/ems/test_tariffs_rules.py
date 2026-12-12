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


# 2026 energy tax matches a supplier tariff capture; no official page could be
# read for it, so it has neither a URL nor a named document (see the PR).
_KNOWN_SOURCE_GAPS = {(2026, "energy_tax_eur_kwh")}


def test_describe_lists_every_value_with_status_and_source():
    rows = rules.describe()
    assert [(r["year"], r["name"]) for r in rows] == [
        (2026, "energy_tax_eur_kwh"),
        (2026, "tax_reduction_eur_year"),
        (2027, "energy_tax_eur_kwh"),
        (2027, "tax_reduction_eur_year"),
        (None, "vat"),
    ]
    by_key = {(r["year"], r["name"]): r for r in rows}
    assert by_key[(2026, "tax_reduction_eur_year")]["value"] is None
    assert by_key[(2027, "energy_tax_eur_kwh")]["status"] == "unconfirmed"
    assert by_key[(2027, "tax_reduction_eur_year")]["value"] == 519.58


def test_unconfirmed_values_have_no_invented_url():
    for r in rules.describe():
        if r["status"] == "unconfirmed":
            assert r["source_url"] is None


def test_source_url_is_last_field_and_defaults_to_none():
    rv = rules.RuleValue(1.0, rules.CONFIRMED, "x")
    assert rv.source_url is None
    assert rules.RuleValue(1.0, rules.CONFIRMED, "x", "https://a.nl").source_url
    assert list(rules.RuleValue.__dataclass_fields__)[-1] == "source_url"


def test_confirmed_values_have_a_url_or_a_known_gap():
    for r in rules.describe():
        if r["status"] != "confirmed":
            continue
        if (r["year"], r["name"]) in _KNOWN_SOURCE_GAPS:
            assert not r["source_url"]
            continue
        url = r["source_url"]
        assert isinstance(url, str) and url.startswith("https://")
