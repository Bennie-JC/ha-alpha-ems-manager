"""Tests for remote registry update validation (invented data, no network)."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import update_check as uc
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    LegalRate,
    load_registry,
)
from custom_components.alpha_ems_manager.ems.tariffs.update_check import (
    REGISTRY_UPDATE_HOST,
    is_allowed_url,
    validate_update,
)

DATA = Path(__file__).parent / "data" / "registry_example.json"
TODAY = date(2026, 12, 12)


def _doc() -> dict:
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    doc["data_version"] = 2
    return doc


def _bundled():
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    return load_registry(doc)


def _run(doc, history=None, **kwargs):
    raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
    digest = kwargs.pop("digest", hashlib.sha256(raw).hexdigest())
    bundled = _bundled()
    return validate_update(
        raw,
        digest,
        bundled,
        bundled.profiles if history is None else history,
        TODAY,
        **kwargs,
    )


def test_host_constant_is_pinned():
    assert REGISTRY_UPDATE_HOST == "raw.githubusercontent.com"


@pytest.mark.parametrize(
    "url",
    [
        "https://raw.githubusercontent.com/o/r/abc/registry.json",
        "https://raw.githubusercontent.com/x",
    ],
)
def test_allowed_urls(url):
    assert is_allowed_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://raw.githubusercontent.com.evil.example/x",
        "http://raw.githubusercontent.com/x",
        "https://example.com/x",
        "https://sub.raw.githubusercontent.com/x",
        "https://user@raw.githubusercontent.com/x",
        "https://raw.githubusercontent.com:8443/x",
        "https://evil.example/@raw.githubusercontent.com/x",
        "ftp://raw.githubusercontent.com/x",
        "",
        "https://raw.githubusercontent.com\n.evil.example/",
    ],
)
def test_rejected_urls(url):
    assert not is_allowed_url(url)


def test_valid_update_accepted_and_needs_confirmation():
    res = _run(_doc(), url="https://raw.githubusercontent.com/o/r/abc/r.json")
    assert res.accepted and res.reason is None
    assert res.needs_confirmation
    assert res.registry.data_version == 2


def test_new_profile_is_listed_as_changed():
    doc = _doc()
    new = copy.deepcopy(doc["profiles"][1])
    new["supplier_id"] = "other-energy"
    doc["profiles"].append(new)
    res = _run(doc)
    assert res.accepted
    assert ("other-energy", "dynamic-basic", date(2027, 1, 1)) in res.changed_profiles


def test_bad_url_rejected_returns_bundled():
    res = _run(_doc(), url="http://raw.githubusercontent.com/x")
    assert (res.accepted, res.reason) == (False, uc.REASON_BAD_URL)
    assert res.registry == _bundled()
    assert not res.needs_confirmation


def test_bad_hash():
    res = _run(_doc(), digest="0" * 64)
    assert res.reason == uc.REASON_BAD_HASH
    assert res.registry == _bundled()


def test_uppercase_hash_is_accepted():
    raw = json.dumps(_doc()).encode()
    assert _run(raw, digest=hashlib.sha256(raw).hexdigest().upper()).accepted


def test_oversize_checked_before_hash():
    raw = b" " * (uc.MAX_UPDATE_BYTES + 1)
    assert _run(raw, digest="0" * 64).reason == uc.REASON_OVERSIZE


def test_not_json():
    assert _run(b"{nope").reason == uc.REASON_NOT_JSON


def test_nan_literal_rejected():
    raw = json.dumps(_doc()).replace('"value": 0.02', '"value": NaN').encode()
    assert b"NaN" in raw
    assert _run(raw).reason == uc.REASON_NON_FINITE


def test_schema_error():
    doc = _doc()
    del doc["profiles"][0]["supplier_id"]
    assert _run(doc).reason == uc.REASON_SCHEMA


def test_markup_out_of_range():
    doc = _doc()
    doc["profiles"][0]["components"][0]["value"] = 0.11
    assert _run(doc).reason == uc.REASON_OUT_OF_RANGE


def test_negative_markup_is_a_schema_error():
    # The loader refuses a negative value before the range check runs.
    doc = _doc()
    doc["profiles"][0]["components"][0]["value"] = -0.01
    assert _run(doc).reason == uc.REASON_SCHEMA


def test_jump_over_fifty_percent():
    doc = _doc()
    doc["profiles"][1]["components"].append(
        {**doc["profiles"][0]["components"][0], "value": 0.0301}
    )
    assert _run(doc).reason == uc.REASON_JUMP


def test_change_of_exactly_fifty_percent_is_fine():
    doc = _doc()
    doc["profiles"][1]["components"].append(
        {**doc["profiles"][0]["components"][0], "value": 0.03}
    )
    assert _run(doc).accepted


def test_data_version_must_grow():
    doc = _doc()
    doc["data_version"] = 1
    assert _run(doc).reason == uc.REASON_STALE_VERSION


def test_history_rewrite_of_started_profile():
    doc = _doc()
    doc["profiles"][0]["components"][0]["value"] = 0.025
    assert _run(doc).reason == uc.REASON_HISTORY_REWRITE


def test_removing_started_profile_is_rewrite():
    doc = _doc()
    doc["profiles"][0]["valid_to"] = "2026-06-01"
    doc["profiles"][0]["valid_from"] = "2026-01-01"
    assert _run(doc).reason == uc.REASON_HISTORY_REWRITE


def test_future_profile_may_be_revised():
    doc = _doc()
    doc["profiles"][1]["components"][0]["value"] = 0.012
    assert _run(doc).accepted


def test_valid_from_before_earliest_applied_quarter():
    doc = _doc()
    early = copy.deepcopy(doc["profiles"][0])
    early.update(valid_from="2025-01-01", valid_to="2026-01-01", supplier_id="b")
    doc["profiles"].append(early)
    assert _run(doc).reason == uc.REASON_BEFORE_HISTORY


def test_reasons_are_distinct():
    names = [n for n in dir(uc) if n.startswith("REASON_")]
    values = [getattr(uc, n) for n in names]
    assert len(values) == len(set(values)) == 11


def test_module_has_no_network_or_ha_import():
    import ast

    tree = ast.parse(Path(uc.__file__).read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            roots.add((node.module or "").split(".")[0])
    banned = {"homeassistant", "socket", "requests", "aiohttp", "http", "urllib3"}
    assert not roots & banned


def _legal(**over):
    rate = {
        "kind": "energy_tax",
        "value": 0.05,
        "valid_from": "2026-01-01",
        "valid_to": "2027-01-01",
        "source_url": "https://example.invalid/rates",
        "retrieved_at": "2026-12-01",
        "status": "confirmed",
    }
    rate.update(over)
    return rate


def _legal_doc(*rates):
    doc = _doc()
    doc["schema_version"] = 2
    doc["legal_rates"] = list(rates)
    return doc


def _applied(**over):
    rate = _legal(**over)
    return LegalRate(
        kind=rate["kind"],
        value=rate["value"],
        valid_from=date.fromisoformat(rate["valid_from"]),
        valid_to=date.fromisoformat(rate["valid_to"]) if rate["valid_to"] else None,
        source_url=rate["source_url"],
        retrieved_at=date.fromisoformat(rate["retrieved_at"]),
        status=rate["status"],
    )


def test_schema_2_update_with_legal_rates_is_accepted():
    result = _run(_legal_doc(_legal()))
    assert result.accepted
    assert result.registry.legal_rates[0].kind == "energy_tax"


@pytest.mark.parametrize(
    ("kind", "value"),
    [("energy_tax", 5.0), ("vat", 0.9), ("tax_credit", 99999.0), ("netting", 1.5)],
)
def test_legal_rate_out_of_range_is_rejected(kind, value):
    result = _run(_legal_doc(_legal(kind=kind, value=value)))
    assert result.reason == uc.REASON_OUT_OF_RANGE
    assert kind in result.detail


def test_legal_rate_at_the_limit_is_accepted():
    assert _run(_legal_doc(_legal(kind="vat", value=0.5))).accepted


def test_rewritten_applied_legal_rate_value_is_rejected():
    result = _run(_legal_doc(_legal(value=0.06)), applied_legal_rates=[_applied()])
    assert result.reason == uc.REASON_HISTORY_REWRITE


def test_rewritten_applied_legal_rate_period_is_rejected():
    result = _run(
        _legal_doc(_legal(valid_to="2026-09-01")), applied_legal_rates=[_applied()]
    )
    assert result.reason == uc.REASON_HISTORY_REWRITE


def test_removed_applied_legal_rate_is_rejected():
    result = _run(_legal_doc(), applied_legal_rates=[_applied()])
    assert result.reason == uc.REASON_HISTORY_REWRITE


def test_unchanged_applied_legal_rate_is_accepted():
    assert _run(_legal_doc(_legal()), applied_legal_rates=[_applied()]).accepted


def test_future_legal_rate_may_be_revised():
    applied = _applied(valid_from="2027-01-01", valid_to=None)
    doc = _legal_doc(_legal(valid_from="2027-01-01", valid_to=None, value=0.07))
    assert _run(doc, applied_legal_rates=[applied]).accepted


def test_legal_rate_schema_errors_reject_the_update():
    result = _run(_legal_doc(_legal(source_url=None)))
    assert result.reason == uc.REASON_SCHEMA


def _comp(kind, value, unit, **extra):
    return {
        **_doc()["profiles"][0]["components"][0],
        "kind": kind,
        "value": value,
        "unit": unit,
        **extra,
    }


def _with_component(comp, profile=1):
    doc = _doc()
    doc["profiles"][profile]["components"].append(comp)
    return doc


def test_fraction_feed_in_markup_is_accepted():
    assert _run(
        _with_component(_comp("feed_in_markup", 0.5, "fraction_of_supply_tariff"))
    ).accepted


def test_fraction_feed_in_markup_above_one_is_out_of_range():
    doc = _with_component(_comp("feed_in_markup", 1.5, "fraction_of_supply_tariff"))
    assert _run(doc).reason == uc.REASON_OUT_OF_RANGE


def test_eur_feed_in_markup_of_half_is_still_out_of_range():
    doc = _with_component(_comp("feed_in_markup", 0.5, "eur_per_kwh"))
    assert _run(doc).reason == uc.REASON_OUT_OF_RANGE


def _jump_run(old, new):
    """Baseline holds ``old`` in the earlier profile; candidate adds ``new`` later."""
    base = json.loads(DATA.read_text(encoding="utf-8"))
    base["profiles"][0]["components"].append(old)
    bundled = load_registry(base)
    doc = _with_component(new)
    raw = json.dumps(doc).encode()
    return validate_update(raw, hashlib.sha256(raw).hexdigest(), bundled, [], TODAY)


def test_unit_change_between_profiles_is_not_a_jump():
    result = _jump_run(
        _comp("feed_in_markup", 0.0182, "eur_per_kwh"),
        _comp("feed_in_markup", 0.5, "fraction_of_supply_tariff"),
    )
    assert result.accepted, result.detail


def test_feed_in_bonus_fraction_limits():
    assert _run(_with_component(_comp("feed_in_bonus", 0.1, "fraction"))).accepted
    doc = _with_component(_comp("feed_in_bonus", 0.5, "fraction"))
    assert _run(doc).reason == uc.REASON_OUT_OF_RANGE


def test_unknown_kind_unit_pair_is_out_of_range_not_an_exception():
    doc = _with_component(_comp("purchase_markup", 0.01, "fraction"))
    result = _run(doc)
    assert result.reason == uc.REASON_OUT_OF_RANGE
    assert "purchase_markup" in result.detail and "fraction" in result.detail


def _shipped():
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        BUNDLED_PATH,
        load_bundled,
    )

    return BUNDLED_PATH.read_bytes(), load_bundled()


def test_the_shipped_registry_passes_validate_update():
    raw, bundled = _shipped()
    doc = json.loads(raw)
    doc["data_version"] = bundled.data_version + 1
    candidate = json.dumps(doc).encode()
    result = validate_update(
        candidate,
        hashlib.sha256(candidate).hexdigest(),
        bundled,
        bundled.profiles,
        TODAY,
    )
    assert result.accepted, (result.reason, result.detail)


def _shipped_components():
    _, bundled = _shipped()
    return [
        pytest.param(
            p, c, id=f"{p.supplier_id}/{p.contract_id}/{p.valid_from}/{c.kind}"
        )
        for p in bundled.profiles
        for c in p.components
        if c.value is not None
    ]


@pytest.mark.parametrize(("profile", "comp"), _shipped_components())
def test_every_shipped_component_is_within_its_kind_unit_limit(profile, comp):
    limits = uc.VALUE_LIMITS.get((comp.kind, comp.unit))
    assert limits is not None, (profile.supplier_id, comp.kind, comp.unit)
    assert limits[0] <= comp.value <= limits[1], (profile.supplier_id, comp.value)


def test_feed_in_fee_may_lapse_to_zero_but_a_markup_may_not():
    fee = _jump_run(
        _comp("feed_in_fee_per_kwh", 0.018, "eur_per_kwh"),
        _comp("feed_in_fee_per_kwh", 0.0, "eur_per_kwh"),
    )
    assert fee.accepted, fee.detail
    markup = _jump_run(
        _comp("feed_in_markup", 0.02, "eur_per_kwh"),
        _comp("feed_in_markup", 0.0, "eur_per_kwh"),
    )
    assert markup.reason == uc.REASON_JUMP


# Issue #4019: the NextEnergy Zonnebonus cap has its own (kind, unit) limit.
def _doc_with_cap(value):
    doc = _doc()
    doc["profiles"][0]["components"].append(
        {
            "kind": "feed_in_bonus",
            "value": value,
            "unit": "eur_per_contract_year_max",
            "incl_vat": True,
            "condition": "no_battery_v2g_wind",
            "confirmed": False,
            "status": "assumed",
            "source_url": "https://www.nextenergy.nl/2027",
            "source_date": "2026-12-25",
        }
    )
    return doc


def test_bonus_cap_pair_is_in_the_limits():
    assert uc.VALUE_LIMITS[("feed_in_bonus", "eur_per_contract_year_max")] == (
        0.0,
        500.0,
    )


@pytest.mark.parametrize("value", [75.0, 500.0])
def test_bonus_cap_within_limits_is_not_out_of_range(value):
    assert _run(_doc_with_cap(value)).reason != uc.REASON_OUT_OF_RANGE


def test_bonus_cap_above_limit_is_out_of_range():
    assert _run(_doc_with_cap(500.01)).reason == uc.REASON_OUT_OF_RANGE


def test_bonus_cap_negative_is_refused():
    assert _run(_doc_with_cap(-1.0)).accepted is False


def test_bundled_registry_passes_the_update_check():
    root = Path(uc.__file__).parent / "data" / "registry.json"
    raw = root.read_bytes()
    bundled = load_registry(json.loads(raw))
    doc = json.loads(raw)
    doc["data_version"] = bundled.data_version + 1
    out = validate_update(
        json.dumps(doc).encode(),
        hashlib.sha256(json.dumps(doc).encode()).hexdigest(),
        bundled,
        bundled.profiles,
        TODAY,
    )
    assert out.accepted, out.reason
