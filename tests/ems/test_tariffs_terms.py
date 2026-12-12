"""Tests for user terms and profile resolution (invented data only)."""

from __future__ import annotations

import ast
import dataclasses
from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    UserTerms,
    resolve,
    uncertain_terms,
)


def _comp(kind, value, condition=None, confirmed=True):
    return {
        "kind": kind,
        "value": value,
        "unit": "eur_per_kwh",
        "incl_vat": True,
        "condition": condition,
        "confirmed": confirmed,
        "note": None,
    }


def _profile(version, valid_from, valid_to, comps):
    return {
        "supplier_id": "s",
        "contract_id": "c",
        "valid_from": valid_from,
        "valid_to": valid_to,
        "version": version,
        "source": {
            "url": "https://example.invalid/t",
            "retrieved_at": "2026-11-30",
            "doc_date": None,
        },
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": comps,
    }


def _registry(*profiles):
    return load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": list(profiles),
        }
    )


COMPS = [
    _comp("purchase_markup", 0.02),
    _comp("feed_in_bonus", 0.01, condition="slim"),
]
V1 = _profile(1, "2026-01-01", "2027-01-01", COMPS)
V2 = _profile(2, "2027-01-01", None, COMPS)
D26 = date(2026, 6, 1)
D27 = date(2027, 6, 1)


def test_confirmed_version_without_bonus_by_default():
    res = resolve(_registry(V1), UserTerms(confirmed_profile_version=1), "s", "c", D26)
    assert not res.needs_confirmation
    assert [c.kind for c in res.profile.components] == ["purchase_markup"]


def test_confirmed_condition_counts_bonus():
    terms = UserTerms(
        confirmed_profile_version=1, confirmed_conditions=frozenset({"slim"})
    )
    res = resolve(_registry(V1), terms, "s", "c", D26)
    assert len(res.profile.components) == 2


def test_new_version_needs_confirmation_and_keeps_old():
    res = resolve(
        _registry(V1, V2), UserTerms(confirmed_profile_version=1), "s", "c", D27
    )
    assert res.needs_confirmation
    assert res.profile.version == 1
    assert res.reasons


def test_new_version_old_gone_gives_none():
    res = resolve(_registry(V2), UserTerms(confirmed_profile_version=1), "s", "c", D27)
    assert res.needs_confirmation
    assert res.profile is None


def test_never_confirmed_gives_none_and_confirmation():
    res = resolve(_registry(V1), UserTerms(), "s", "c", D26)
    assert res.needs_confirmation
    assert res.profile is None


def test_no_profile_on_date():
    res = resolve(_registry(V1), UserTerms(), "s", "c", date(2020, 1, 1))
    assert res.profile is None
    assert not res.needs_confirmation


def test_unconfirmed_component_needs_confirmation():
    v = _profile(
        1, "2026-01-01", None, [_comp("purchase_markup", 0.02, confirmed=False)]
    )
    terms = UserTerms(confirmed_profile_version=1)
    res = resolve(_registry(v), terms, "s", "c", D26)
    assert res.needs_confirmation
    assert res.profile is not None


def test_override_counts_as_confirmed_and_replaces_value():
    v = _profile(
        1, "2026-01-01", None, [_comp("purchase_markup", 0.02, confirmed=False)]
    )
    terms = UserTerms(
        confirmed_profile_version=1, overrides=(("purchase_markup", 0.005),)
    )
    res = resolve(_registry(v), terms, "s", "c", D26)
    assert not res.needs_confirmation
    comp = res.profile.components[0]
    assert comp.value == 0.005
    assert comp.confirmed


def test_round_trip():
    terms = UserTerms(
        overrides=(("purchase_markup", -0.01),),
        slim_terugleveren=True,
        smart_battery_bonus=True,
        yearly_volume_kwh=3200.0,
        confirmed_conditions=frozenset({"slim", "bat"}),
        confirmed_profile_version=3,
    )
    assert UserTerms.from_dict(terms.to_dict()) == terms
    assert UserTerms.from_dict(UserTerms().to_dict()) == UserTerms()


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {"overrides": []},
        {"overrides": {"nope": 1.0}},
        {"overrides": {"purchase_markup": "x"}},
        {"overrides": {"purchase_markup": float("nan")}},
        {"slim_terugleveren": "yes"},
        {"smart_battery_bonus": 1},
        {"yearly_volume_kwh": -1},
        {"yearly_volume_kwh": True},
        {"confirmed_conditions": "slim"},
        {"confirmed_conditions": [1]},
        {"confirmed_profile_version": "1"},
        {"confirmed_profile_version": True},
    ],
)
def test_bad_input_raises_value_error(bad):
    with pytest.raises(ValueError, match=r"must|unknown"):
        UserTerms.from_dict(bad)


def test_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        UserTerms().slim_terugleveren = True  # type: ignore[misc]


def test_module_imports_nothing_from_homeassistant():
    path = (
        Path(__file__).parents[2]
        / "custom_components/alpha_ems_manager/ems/tariffs/terms.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            roots.add((node.module or "").split(".")[0])
    assert "homeassistant" not in roots


def test_uncertain_terms_lists_unconfirmed_rule_values_by_name():
    names = uncertain_terms(None, local_date=date(2027, 3, 1))
    assert names == ("energy_tax_eur_kwh", "tax_reduction_eur_year")
    # 2026: energy tax is confirmed, the tax reduction is not known
    assert uncertain_terms(None, local_date=date(2026, 3, 1)) == (
        "tax_reduction_eur_year",
    )
    assert uncertain_terms(None) == ()


def test_uncertain_terms_adds_unconfirmed_profile_kinds():
    v = _profile(
        1, "2026-01-01", None, [_comp("purchase_markup", 0.02, confirmed=False)]
    )
    terms = UserTerms(confirmed_profile_version=1)
    res = resolve(_registry(v), terms, "s", "c", D27)
    assert uncertain_terms(res, local_date=D27) == (
        "energy_tax_eur_kwh",
        "purchase_markup",
        "tax_reduction_eur_year",
    )
