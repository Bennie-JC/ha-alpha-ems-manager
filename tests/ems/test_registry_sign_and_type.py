"""Every bundled registry component has the right kind for its sign and meaning.

Type and sign only: source verification of the values is a separate review.
A compensation typed as a fee would be subtracted once confirmed, so each
component is checked against what the calculator does with its kind, and a
wording that suggests a compensation on a deducted kind needs an explicit,
documented decision.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.comparison.simulator import _incl
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    COMPONENT_KINDS,
    Component,
    Registry,
    load_bundled,
)

REGISTRY = load_bundled()
AMS = ZoneInfo("Europe/Amsterdam")
VAT = 0.21
MARKET = 0.10
PROBE = 0.01
START = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

# Sign class of each kind: the direction the calculator moves a tariff field.
SIGN_CLASS = {
    "purchase_markup": "cost_on_import",
    "feed_in_markup": "compensation_on_feed_in",
    "feed_in_bonus": "compensation_on_feed_in",
    "feed_in_fee_per_kwh": "cost_on_feed_in",
    "feed_in_fee_fixed_month": "cost_fixed_feed_in",
    "fixed_monthly": "cost_fixed_import",
}
# Kinds subtracted from what the household is paid; a purchase "vergoeding" is
# a normal import cost and is not checked.
DEDUCTED = {
    k for k, v in SIGN_CLASS.items() if v.endswith("feed_in") and v.startswith("cost_")
}
COMPENSATION_WORDS = ("vergoeding",)

# Deducted kinds whose wording sounds like a compensation. "open" entries are a
# known type question, valid only while unconfirmed. "settled" entries record
# the decision: the note must still contain the cue that backs it.
Key = tuple[str, str, str]  # supplier_id, valid_from, kind
WORDING_ALLOW_LIST: dict[Key, tuple[str, str]] = {
    ("tibber", "2026-09-01", "feed_in_fee_per_kwh"): ("settled", "minus"),
    ("tibber", "2027-01-01", "feed_in_fee_per_kwh"): ("settled", "minus"),
}

# Stored incl_vat flag of every feed-in component, pinned per supplier. The live
# path (registry_notice, calculator) ignores it for feed-in amounts, while
# simulator._incl adds VAT to a value stored excl. VAT.
FEED_IN_VAT_FLAG: dict[Key, bool] = {
    ("frank-energie", "2026-01-01", "feed_in_markup"): True,
    ("frank-energie", "2026-01-01", "feed_in_bonus"): False,
    ("frank-energie", "2027-01-01", "feed_in_markup"): False,
    ("frank-energie", "2027-01-01", "feed_in_bonus"): False,  # #4698
    ("frank-energie", "2027-01-01", "feed_in_markup:eur_per_kwh"): True,
    ("zonneplan", "2026-01-01", "feed_in_markup"): True,
    ("zonneplan", "2026-01-01", "feed_in_bonus"): False,
    ("zonneplan", "2027-01-01", "feed_in_markup"): True,
    ("zonneplan", "2027-01-01", "feed_in_bonus"): False,
    # #3367: unconfirmed explicit 0.0 fee, incl_vat true.
    ("zonneplan", "2026-01-01", "feed_in_fee_per_kwh"): True,
    ("zonneplan", "2027-01-01", "feed_in_fee_per_kwh"): True,
    ("tibber", "2026-09-01", "feed_in_fee_per_kwh"): True,
    ("tibber", "2027-01-01", "feed_in_fee_per_kwh"): True,
    ("anwb-energie", "2027-01-01", "feed_in_fee_per_kwh"): True,
    ("nextenergy", "2027-01-01", "feed_in_fee_per_kwh"): True,
    ("nextenergy", "2027-01-01", "feed_in_markup"): False,
    ("nextenergy", "2027-01-01", "feed_in_bonus"): True,  # cap, #4019
}

PROFILES = [
    pytest.param(p, id=f"{p.supplier_id}-{p.valid_from.isoformat()}")
    for p in REGISTRY.profiles
]


def _key(profile, comp) -> Key:
    kind = comp.kind
    if comp.unit == "eur_per_kwh" and any(
        o.kind == kind and o.unit != comp.unit for o in profile.components
    ):
        kind = f"{kind}:{comp.unit}"  # shares its kind with a fraction floor
    return (profile.supplier_id, profile.valid_from.isoformat(), kind)


def _tariff(components: tuple[Component, ...]):
    base = REGISTRY.profiles[0]
    profile = dataclasses.replace(
        base,
        valid_from=date(2020, 1, 1),
        valid_to=None,
        components=components,
    )
    reg = Registry(
        schema_version=1,
        data_version=1,
        generated_at=REGISTRY.generated_at,
        profiles=(profile,),
    )
    (tariff,) = supplier_quarter_tariffs(
        [MARKET],
        [START],
        reg,
        profile.supplier_id,
        profile.contract_id,
        AMS,
        energy_tax_excl=0.1,
        vat=VAT,
    )
    return tariff


def _probe(kind: str, incl_vat: bool = False):
    unit = (
        "eur"
        if kind in ("fixed_monthly", "feed_in_fee_fixed_month")
        else ("eur_per_kwh")
    )
    comp = Component(
        kind=kind,
        value=PROBE,
        unit=unit,
        incl_vat=incl_vat,
        condition=None,
        confirmed=True,
        note=None,
        status="confirmed",
    )
    return _tariff((comp,))


def _observed_class(kind: str) -> str:
    base, with_comp = _tariff(()), _probe(kind)
    moved = {
        name: getattr(with_comp, name) - getattr(base, name)
        for name in (
            "import_price",
            "net_feed_in",
            "fixed_monthly_eur",
            "feed_in_fixed_month_eur",
        )
    }
    changed = {n: d for n, d in moved.items() if abs(d) > 1e-12}
    assert len(changed) == 1, f"{kind} moves {sorted(changed)}"
    ((name, delta),) = changed.items()
    return {
        ("import_price", 1): "cost_on_import",
        ("net_feed_in", 1): "compensation_on_feed_in",
        ("net_feed_in", -1): "cost_on_feed_in",
        ("fixed_monthly_eur", 1): "cost_fixed_import",
        ("feed_in_fixed_month_eur", 1): "cost_fixed_feed_in",
    }[(name, 1 if delta > 0 else -1)]


def test_every_component_kind_has_a_sign_class():
    assert set(SIGN_CLASS) == set(COMPONENT_KINDS)


@pytest.mark.parametrize("kind", sorted(COMPONENT_KINDS))
def test_sign_class_matches_what_the_calculator_does(kind):
    assert _observed_class(kind) == SIGN_CLASS[kind]


def test_registry_has_profiles():
    assert REGISTRY.profiles


@pytest.mark.parametrize("profile", PROFILES)
def test_profile_components_are_typed_with_non_negative_magnitudes(profile):
    assert profile.components
    for comp in profile.components:
        assert comp.kind in SIGN_CLASS, f"{comp.kind}: add a sign class"
        if comp.value is not None:
            assert comp.value >= 0, f"{_key(profile, comp)}: store the magnitude"


@pytest.mark.parametrize("profile", PROFILES)
def test_compensation_wording_on_a_deducted_kind_needs_a_decision(profile):
    for comp in profile.components:
        note = (comp.note or "").lower()
        if comp.kind not in DEDUCTED or not any(w in note for w in COMPENSATION_WORDS):
            continue
        key = _key(profile, comp)
        assert key in WORDING_ALLOW_LIST, (
            f"{key}: note reads like a compensation but the kind is deducted; "
            "decide the type and add it to WORDING_ALLOW_LIST"
        )
        status, cue = WORDING_ALLOW_LIST[key]
        if status == "open":
            assert not comp.confirmed, (
                f"{key}: open type question; confirming needs a type decision"
            )
        else:
            assert cue in (comp.note or ""), f"{key}: decision cue {cue!r} missing"


def test_allow_list_has_no_stale_entries():
    present = {
        _key(p, c)
        for p in REGISTRY.profiles
        for c in p.components
        if c.kind in DEDUCTED
    }
    assert set(WORDING_ALLOW_LIST) <= present


def test_frank_2026_compensation_is_an_unconfirmed_markup_not_a_fee():
    key = ("frank-energie", "2026-01-01", "feed_in_markup")
    comps = [c for p in REGISTRY.profiles for c in p.components if _key(p, c) == key]
    assert len(comps) == 1
    assert comps[0].confirmed is False
    assert ("frank-energie", "2026-01-01", "feed_in_fee_per_kwh") not in {
        _key(p, c) for p in REGISTRY.profiles for c in p.components
    }


@pytest.mark.parametrize("profile", PROFILES)
def test_feed_in_vat_flag_is_pinned_per_supplier(profile):
    for comp in profile.components:
        if "feed_in" not in comp.kind:
            continue
        key = _key(profile, comp)
        assert key in FEED_IN_VAT_FLAG, f"{key}: pin its incl_vat treatment"
        assert comp.incl_vat is FEED_IN_VAT_FLAG[key]


def test_vat_pin_table_has_no_stale_entries():
    present = {
        _key(p, c)
        for p in REGISTRY.profiles
        for c in p.components
        if "feed_in" in c.kind
    }
    assert set(FEED_IN_VAT_FLAG) == present


@pytest.mark.parametrize("kind", ["feed_in_fee_per_kwh", "feed_in_bonus"])
def test_live_path_ignores_incl_vat_while_the_simulator_adds_it(kind):
    assert _probe(kind, True).net_feed_in == _probe(kind, False).net_feed_in
    assert _incl(PROBE, False, VAT) == pytest.approx(PROBE * (1 + VAT))
    assert _incl(PROBE, True, VAT) == PROBE
