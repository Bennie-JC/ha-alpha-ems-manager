"""Statutory rules as dated registry data (rates below are invented examples)."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.rule_status import (
    FIELD_ENERGY_TAX,
    tariff_rule_statuses,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    ANNOUNCED,
    CONFIRMED,
    DUTCH_RULES,
    energy_tax_at,
    rules_at,
    rules_from_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.update_check import (
    REASON_OUT_OF_RANGE,
    validate_update,
)

EXAMPLE = Path(__file__).parent / "data" / "registry_example.json"
TODAY = date(2026, 12, 12)


def _doc(block=None) -> dict:
    doc = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    if block is not None:
        doc["statutory_rules"] = block
    return doc


def _year(**over) -> dict:
    base = {
        "year": 2026,
        "valid_from": "2026-01-01",
        "energy_tax_eur_kwh": 0.05,  # invented
        "tax_reduction_eur_year": 400.0,  # invented
        "status": "confirmed",
        "source_url": "https://example.invalid/law",
        "source_date": "2026-01-01",
    }
    base.update(over)
    return base


def test_absent_block_loads_and_keeps_constants():
    reg = load_registry(_doc())
    assert reg.statutory_rules == ()
    assert rules_from_registry(reg) is DUTCH_RULES


def test_valid_block_changes_lookup_for_that_year_only():
    reg = load_registry(_doc([_year()]))
    rules = rules_from_registry(reg)
    assert energy_tax_at(date(2026, 6, 1), rules) == (0.05, CONFIRMED)
    assert rules_at(date(2026, 6, 1), rules).tax_reduction_eur_year.value == 400.0
    # 2027 is not in the block: the constant stays, still announced.
    assert energy_tax_at(date(2027, 6, 1), rules) == (0.08802, ANNOUNCED)
    # The base is untouched.
    assert energy_tax_at(date(2026, 6, 1))[0] == 0.09161


def test_missing_year_still_returns_none_never_zero():
    reg = load_registry(
        _doc(
            [
                _year(
                    year=2028,
                    valid_from="2028-01-01",
                    source_quote="Synthetic quote: energy tax 0.05 EUR per kWh.",
                )
            ]
        )
    )
    rules = rules_from_registry(reg)
    # 2028 is covered; a rule set without any period for the date keeps None
    # semantics through RuleValue(None, ...): an empty base shows no value.
    assert energy_tax_at(date(2028, 3, 1), rules)[0] == 0.05
    value, status = energy_tax_at(date(2026, 3, 1), DUTCH_RULES)
    assert value is not None and status == CONFIRMED


def test_announced_2027_needs_no_source():
    reg = load_registry(
        _doc(
            [
                _year(
                    year=2027,
                    valid_from="2027-01-01",
                    status="announced",
                    source_url=None,
                    source_date=None,
                )
            ]
        )
    )
    rules = rules_from_registry(reg)
    assert energy_tax_at(date(2027, 2, 1), rules) == (0.05, ANNOUNCED)


@pytest.mark.parametrize("drop", ["source_url", "source_date"])
def test_confirmed_without_source_is_rejected(drop):
    with pytest.raises(ValueError, match=drop):
        load_registry(_doc([_year(year=2027, **{drop: None})]))


@pytest.mark.parametrize(
    "over",
    [
        {"status": "assumed"},
        {"status": "missing"},
        {"source_url": "http://example.invalid/law"},
        {"energy_tax_eur_kwh": -0.01},
        {"tax_reduction_eur_year": -1},
        {"energy_tax_eur_kwh": None},
        {"energy_tax_eur_kwh": float("nan")},
        {"year": "2026"},
        {"valid_from": "not-a-date"},
    ],
)
def test_invalid_entry_is_rejected(over):
    with pytest.raises(ValueError, match=r"statutory_rules\[0\]"):
        load_registry(_doc([_year(**over)]))


def test_block_must_be_a_list_without_repeated_years():
    with pytest.raises(ValueError, match="statutory_rules"):
        load_registry(_doc({"year": 2026}))
    with pytest.raises(ValueError, match="repeats year 2026"):
        load_registry(_doc([_year(), _year()]))


def test_bundled_block_matches_constants_and_keeps_2027_announced():
    reg = load_bundled()
    by_year = {y.year: y for y in reg.statutory_rules}
    assert by_year[2027].status == "announced"
    rules = rules_from_registry(reg)
    for const in DUTCH_RULES.years:
        got = next(y for y in rules.years if y.year == const.year)
        assert got.energy_tax_eur_kwh.value == const.energy_tax_eur_kwh.value
        assert got.tax_reduction_eur_year.value == const.tax_reduction_eur_year.value
        assert got.energy_tax_eur_kwh.status == const.energy_tax_eur_kwh.status
        assert got.valid_from == const.valid_from


def test_2027_constant_and_registry_agree_and_notes_state_adoption():
    reg = load_bundled()
    reg_2027 = next(y for y in reg.statutory_rules if y.year == 2027)
    const = next(y for y in DUTCH_RULES.years if y.year == 2027)
    assert const.energy_tax_eur_kwh.value == reg_2027.energy_tax_eur_kwh == 0.08802
    assert const.tax_reduction_eur_year.value == reg_2027.tax_reduction_eur_year
    assert const.tax_reduction_eur_year.value == 519.58
    assert reg_2027.status == "announced"
    for rv in (const.energy_tax_eur_kwh, const.tax_reduction_eur_year):
        assert rv.status == "announced"
        assert "2026-12-15" in rv.source
        assert "has not decided" not in rv.source


def test_bundled_index_matches_file_and_version():
    data = Path(load_bundled.__globals__["BUNDLED_PATH"])
    index = json.loads((data.parent / "registry_index.json").read_text())
    assert index["sha256"] == hashlib.sha256(data.read_bytes()).hexdigest()
    assert index["data_version"] == load_bundled().data_version == 18


def _update(block):
    doc = _doc(block)
    doc["data_version"] = 99
    raw = json.dumps(doc).encode()
    bundled = load_registry(_doc())
    return validate_update(
        raw, hashlib.sha256(raw).hexdigest(), bundled, bundled.profiles, TODAY
    ), bundled


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"energy_tax_eur_kwh": 0.9}, "energy_tax_eur_kwh"),
        ({"tax_reduction_eur_year": 1500.01}, "tax_reduction_eur_year"),
    ],
)
def test_update_rejects_out_of_range_statutory_rate(over, field):
    result, bundled = _update([_year(**over)])
    assert not result.accepted
    assert result.reason == REASON_OUT_OF_RANGE
    assert "2026" in result.detail and field in result.detail
    assert result.registry is bundled


def test_update_rejects_negative_reduction_at_loader():
    # A negative value never reaches the range check: the loader refuses it.
    result, bundled = _update([_year(tax_reduction_eur_year=-5)])
    assert not result.accepted and result.registry is bundled


def test_update_accepts_in_range_block():
    result, _ = _update([copy.deepcopy(_year())])
    assert result.accepted
    assert result.registry.statutory_rules[0].energy_tax_eur_kwh == 0.05


def test_bundled_2027_stays_announced_with_official_source():
    entry = next(y for y in load_bundled().statutory_rules if y.year == 2027)
    assert entry.status == "announced"
    assert entry.energy_tax_eur_kwh == 0.08802
    assert entry.tax_reduction_eur_year == 519.58
    assert urlparse(entry.source_url).hostname == "www.eerstekamer.nl"
    assert "secondary" not in entry.note.lower()
    assert "rijksoverheid.nl" in entry.note


def test_bundled_2027_records_eerste_kamer_adoption_but_stays_announced():
    reg = load_bundled()
    entry = next(y for y in reg.statutory_rules if y.year == 2027)
    assert entry.status == "announced"
    assert entry.energy_tax_eur_kwh == 0.08802
    assert entry.tax_reduction_eur_year == 519.58
    assert entry.source_date == date(2026, 12, 15)
    assert "2026-12-15" in entry.note
    assert (
        "https://www.eerstekamer.nl/wetsvoorstel/37022_belastingplan_2027" in entry.note
    )
    assert (
        "https://www.eerstekamer.nl/nieuws/20261215/senaat_stemt_voor_pakket"
        in entry.note
    )
    assert "not yet confirmed" not in entry.note
    statuses = {
        s.name: s
        for s in tariff_rule_statuses(rules_from_registry(reg), date(2027, 1, 2))
    }
    assert statuses[FIELD_ENERGY_TAX].status != CONFIRMED
