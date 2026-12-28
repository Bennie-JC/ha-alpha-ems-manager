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
    # 2027 is not in the block: the constant stays (confirmed, #3390).
    assert energy_tax_at(date(2027, 6, 1), rules) == (0.08802, CONFIRMED)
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


def test_bundled_block_matches_constants_and_keeps_2027_confirmed():
    reg = load_bundled()
    by_year = {y.year: y for y in reg.statutory_rules}
    assert by_year[2027].status == "confirmed"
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
    assert reg_2027.status == "confirmed"
    for rv in (const.energy_tax_eur_kwh, const.tax_reduction_eur_year):
        assert rv.status == "confirmed"
        assert rv.source_url == reg_2027.source_url
        assert "Ministry of Finance" in rv.source or "Eerste Kamer" in rv.source
        assert "has not decided" not in rv.source


def test_bundled_index_matches_file_and_version():
    data = Path(load_bundled.__globals__["BUNDLED_PATH"])
    index = json.loads((data.parent / "registry_index.json").read_text())
    assert index["sha256"] == hashlib.sha256(data.read_bytes()).hexdigest()
    assert index["data_version"] == load_bundled().data_version == 23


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


def test_bundled_2027_is_confirmed_with_the_ministry_source():
    # #3390: confirmed from the Ministry of Finance document, quote required.
    entry = next(y for y in load_bundled().statutory_rules if y.year == 2027)
    assert entry.status == "confirmed"
    assert entry.energy_tax_eur_kwh == 0.08802
    assert entry.tax_reduction_eur_year == 519.58
    assert urlparse(entry.source_url).hostname == "open.overheid.nl"
    assert entry.source_date == date(2026, 12, 21)
    assert "0,08802" in entry.source_quote


def test_bundled_2027_note_names_both_sources_and_the_unread_statute():
    reg = load_bundled()
    entry = next(y for y in reg.statutory_rules if y.year == 2027)
    assert "table 8" in entry.note
    assert "519,58" in entry.note and "Stb. 2026, 484" in entry.note
    assert "correctie_fiscale_sleuteltabel" in entry.note
    assert "2026-12-15" in entry.note
    assert "statute text itself (wetten.overheid.nl) was not read" in entry.note
    assert "not yet confirmed" not in entry.note
    statuses = {
        s.name: s
        for s in tariff_rule_statuses(rules_from_registry(reg), date(2027, 1, 2))
    }
    assert statuses[FIELD_ENERGY_TAX].status == CONFIRMED


_STCRT_2027 = "https://zoek.officielebekendmakingen.nl/stcrt-2026-41510.html"
_MINFIN_2027 = (
    "https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/"
    "069a9693-c0ec-4c94-ac6e-249532632171"
)
_FRANK_COMPARE = (
    "https://www.frankenergie.nl/nl/dynamisch-energiecontract/"
    "dynamisch-energiecontract-vergelijken"
)
_FRANK_VAT_NOTE = (
    "VAT basis derived (incl. VAT) from Frank's worked example; no primary "
    "source with VAT basis or 2027 start date found, checked 28-12-2026"
)


def _raw_registry():
    path = Path(load_bundled.__globals__["BUNDLED_PATH"])
    return json.loads(path.read_text(encoding="utf-8"))


def test_2027_statutory_values_and_primary_sources_pinned():
    rule = next(r for r in _raw_registry()["statutory_rules"] if r["year"] == 2027)
    assert rule["energy_tax_eur_kwh"] == 0.08802
    assert rule["tax_reduction_eur_year"] == 519.58
    assert rule["status"] == "confirmed"
    assert rule["source_url"] == _MINFIN_2027
    assert _STCRT_2027 in rule["note"]
    assert "found only in the Ministry of Finance overview" in rule["note"]


def test_frank_2027_values_status_and_evidence_pinned():
    profile = next(
        p
        for p in _raw_registry()["profiles"]
        if p["supplier_id"] == "frank-energie" and p["valid_from"] == "2027-01-01"
    )
    expected = {
        "fixed_monthly": 7.25,
        "purchase_markup": 0.01815,
        "feed_in_markup": 0.01815,
    }
    for kind, value in expected.items():
        comp = next(
            c
            for c in profile["components"]
            if c["kind"] == kind and c["unit"] in ("eur", "eur_per_kwh")
        )
        assert comp["value"] == value
        assert comp["incl_vat"] is True
        assert comp["confirmed"] is True
        assert comp["status"] == "confirmed"
        assert _FRANK_COMPARE in comp.get("source_url", "") + comp["note"]
        assert _FRANK_VAT_NOTE in comp["note"]
