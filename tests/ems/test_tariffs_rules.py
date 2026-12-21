import dataclasses
from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import rules


def test_energy_tax_switches_on_2027_01_01():
    assert rules.energy_tax_at(date(2026, 12, 31)) == (0.09161, "confirmed")
    assert rules.energy_tax_at(date(2027, 1, 1)) == (0.08802, "confirmed")
    assert rules.energy_tax_at(date(2026, 1, 1)) == (0.09161, "confirmed")


def test_2027_values_are_confirmed():
    # #3390: both figures are shown by the Ministry of Finance document.
    y = rules.RULES_2027
    assert y.energy_tax_eur_kwh.status == "confirmed"
    assert y.tax_reduction_eur_year.status == "confirmed"
    assert y.tax_reduction_eur_year.value == 519.58


def test_2027_reduction_is_sourced_and_never_zero():
    y = rules.RULES_2027.tax_reduction_eur_year
    assert y.status == "confirmed" and y.value != 0 and y.source_url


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
    assert rules.energy_tax_at(date(2030, 6, 1))[0] == 0.08802


def test_describe_lists_every_value_with_status_and_source():
    rows = rules.describe()
    assert [(r["year"], r["name"]) for r in rows] == [
        (2026, "energy_tax_eur_kwh"),
        (2026, "tax_reduction_eur_year"),
        (2027, "energy_tax_eur_kwh"),
        (2027, "tax_reduction_eur_year"),
        (None, "vat"),
        (None, "netting_end"),
    ]
    by_key = {(r["year"], r["name"]): r for r in rows}
    assert by_key[(2026, "tax_reduction_eur_year")]["value"] == 519.80
    assert by_key[(2027, "energy_tax_eur_kwh")]["status"] == "confirmed"
    assert by_key[(2027, "tax_reduction_eur_year")]["value"] == 519.58


def test_none_value_is_always_missing_over_the_whole_table():
    rows = rules.describe()
    assert any(r["name"] == "netting_end" for r in rows)
    for r in rows:
        if r["value"] is None:
            assert r["status"] == "missing", r["name"]
        else:
            assert r["status"] != "missing", r["name"]


def test_confirmed_values_have_a_specific_source_url():
    from urllib.parse import urlparse

    for r in rules.describe():
        if r["status"] == "confirmed":
            url = urlparse(str(r["source_url"]))
            assert url.scheme == "https" and url.netloc, r["name"]
            assert len(url.path.strip("/")) > 3, r["name"]


def test_netting_end_row_shows_date_status_and_source():
    row = {r["name"]: r for r in rules.describe()}["netting_end"]
    assert row["value"] == "2027-01-01"
    assert row["status"] == "confirmed"
    assert "rijksoverheid.nl" in str(row["source_url"])


def test_unset_netting_end_row_has_no_value():
    bare = rules.RuleSet(
        rules.DUTCH_RULES.years, rules.DUTCH_RULES.vat, date(2027, 1, 1)
    )
    row = {r["name"]: r for r in rules.describe(bare)}["netting_end"]
    assert (row["value"], row["status"]) == (None, "missing")


def test_unconfirmed_values_have_no_invented_url():
    for r in rules.describe():
        if r["status"] == "announced":
            assert r["source_url"] is None


def test_source_url_is_last_field_and_defaults_to_none():
    rv = rules.RuleValue(1.0, rules.CONFIRMED, "x")
    assert rv.source_url is None
    assert rules.RuleValue(1.0, rules.CONFIRMED, "x", "https://a.nl").source_url
    assert list(rules.RuleValue.__dataclass_fields__)[-1] == "source_url"


def _confirmed_without_source(rule_set=rules.DUTCH_RULES):
    """Confirmed values with neither an https URL nor a named document."""
    return [
        (r["year"], r["name"])
        for r in rules.describe(rule_set)
        if r["status"] == "confirmed"
        and not (
            isinstance(r["source_url"], str) and r["source_url"].startswith("https://")
        )
    ]


def test_every_confirmed_value_has_a_url():
    assert _confirmed_without_source() == []


def test_source_check_flags_a_confirmed_value_without_url():
    bare = rules.RuleValue(0.05, rules.CONFIRMED, "no document")
    year = rules.YearRules(2030, bare, rules.RuleValue(None, rules.ANNOUNCED, ""))
    rule_set = rules.RuleSet((year,), rules.DUTCH_RULES.vat, date(2027, 1, 1))
    assert _confirmed_without_source(rule_set) == [(2030, "energy_tax_eur_kwh")]


def test_2026_energy_tax_cites_the_wbm_article():
    tax = rules.RULES_2026.energy_tax_eur_kwh
    assert (tax.value, tax.status) == (0.09161, "confirmed")
    assert "BWBR0007168" in tax.source_url and "artikel=59" in tax.source_url
    assert "Wet belastingen op milieugrondslag" in tax.source


def test_2026_tax_reduction_is_pinned_to_the_law():
    tr = rules.RULES_2026.tax_reduction_eur_year
    assert (tr.value, tr.status) == (519.80, "confirmed")
    assert tr.source_url == "https://wetten.overheid.nl/BWBR0007168/2026-01-01"
    assert "art. 63(1)" in tr.source and "BWBR0007168" in tr.source
    assert rules.RULES_2027.tax_reduction_eur_year.status == "confirmed"


def _reductions(rule_set):
    return {y.year: y.tax_reduction_eur_year for y in rule_set.years}


@pytest.mark.parametrize(
    ("amount", "valid_from"),
    [
        ("", "2027-01-01"),
        ("100", ""),
        (None, None),
        ("x", "2027-01-01"),
        ("-5", "2027-01-01"),
        ("100", "nope"),
        ("nan", "2027-01-01"),
    ],
)
def test_user_reduction_unusable_input_leaves_rules_unchanged(amount, valid_from):
    assert rules.with_user_tax_reduction(rules.DUTCH_RULES, amount, valid_from) is (
        rules.DUTCH_RULES
    )


def test_user_reduction_from_mid_year_covers_the_whole_year_and_later():
    out = rules.with_user_tax_reduction(rules.DUTCH_RULES, "123.45", "2027-07-01")
    red = _reductions(out)
    assert red[2026] == rules.RULES_2026.tax_reduction_eur_year
    assert red[2027] == rules.RuleValue(123.45, "confirmed", "User-configured", None)
    assert out.years[0].energy_tax_eur_kwh == rules.RULES_2026.energy_tax_eur_kwh
    assert out.vat == rules.DUTCH_RULES.vat


def test_user_reduction_from_early_date_covers_every_year():
    out = rules.with_user_tax_reduction(rules.DUTCH_RULES, 77.0, "2026-03-01")
    assert {rv.value for rv in _reductions(out).values()} == {77.0}
    assert {rv.status for rv in _reductions(out).values()} == {"confirmed"}


def test_unset_energy_tax_is_none_unconfirmed_never_zero():
    unset = rules.RuleValue(None, rules.ANNOUNCED, "not published yet")
    unset_rules = dataclasses.replace(
        rules.DUTCH_RULES,
        years=tuple(
            dataclasses.replace(y, energy_tax_eur_kwh=unset)
            for y in rules.DUTCH_RULES.years
        ),
    )
    value, status = rules.energy_tax_at(date(2027, 6, 1), unset_rules)
    assert value is None
    assert status == rules.ANNOUNCED


def test_every_shipped_period_has_an_explicit_ascending_valid_from():
    assert [y.valid_from for y in rules.DUTCH_RULES.years] == [
        date(2026, 1, 1),
        date(2027, 1, 1),
    ]
    assert rules.valid_from_ascending(rules.DUTCH_RULES)


def test_valid_from_check_flags_equal_or_descending_dates():
    a, b = rules.DUTCH_RULES.years
    same = dataclasses.replace(b, valid_from=a.valid_from)
    swapped = dataclasses.replace(rules.DUTCH_RULES, years=(b, a))
    assert not rules.valid_from_ascending(
        dataclasses.replace(rules.DUTCH_RULES, years=(a, same))
    )
    assert not rules.valid_from_ascending(swapped)


def test_year_rules_without_a_date_defaults_to_1_january():
    rv = rules.RuleValue(0.1, rules.CONFIRMED, "x")
    assert rules.YearRules(2030, rv, rv).valid_from == date(2030, 1, 1)


@pytest.mark.parametrize(
    ("day", "year"),
    [
        (date(2025, 12, 31), 2026),
        (date(2026, 1, 1), 2026),
        (date(2026, 7, 1), 2026),
        (date(2026, 12, 31), 2026),
        (date(2027, 1, 1), 2027),
        (date(2030, 6, 1), 2027),
    ],
)
def test_rules_at_selects_by_effective_date(day, year):
    assert rules.rules_at(day).year == year
    assert rules.rules_for(day) is rules.rules_at(day)


def test_rules_at_uses_valid_from_not_the_calendar_year():
    a, b = rules.DUTCH_RULES.years
    mid = dataclasses.replace(b, valid_from=date(2026, 7, 1))
    rs = dataclasses.replace(rules.DUTCH_RULES, years=(a, mid))
    assert rules.rules_at(date(2026, 6, 30), rs) is a
    assert rules.rules_at(date(2026, 7, 1), rs) is mid


def test_2027_energy_tax_is_confirmed_at_the_year_edge():
    # #3390: confirmed; Frank's unconfirmed purchase_markup is a profile matter.
    assert rules.energy_tax_at(date(2027, 1, 1)) == (0.08802, "confirmed")
    assert rules.energy_tax_at(date(2027, 12, 31))[1] == "confirmed"
    assert rules.RULES_2027.energy_tax_eur_kwh.status == "confirmed"
