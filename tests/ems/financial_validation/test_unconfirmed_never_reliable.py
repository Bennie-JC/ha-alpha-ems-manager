"""Guard: unconfirmed or missing Zonneplan and NextEnergy components never count.

Director rule: an unconfirmed tariff is never silently used as reliable. The
calculator skips unconfirmed components and never reads a ``None`` value as 0.
This module pins the eight open components of the two suppliers in the bundled
registry and proves, per component, that

* the bundled calculation excludes it (a profile copy with a confirmed, non-zero
  sentinel value gives a different import price, net feed-in price or fixed
  monthly amount; zero is never used, it would look like an exclusion),
* ``unconfirmed_kinds`` lists it and a decision-relevant one blocks the gate.

The set of open components must equal the pin list, so a new unpinned open
component fails too. Update ``PINNED_OPEN`` deliberately when a supplier changes.
"""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Profile,
    Registry,
    load_bundled,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
    is_decision_relevant,
    resolve,
)

from .test_supplier_sign_matrix import (
    AMS,
    ENERGY_TAX_EXCL,
    MARKET_DIRECTION,
    PROFILES_2027,
    VAT,
    _id,
    _probe_date,
)

BUNDLED = load_bundled()
SUPPLIERS = ("zonneplan", "nextenergy")

# (supplier, valid_from year, kind) -> (status, value)
PINNED_OPEN: dict[tuple[str, int, str], tuple[str, float | None]] = {
    ("zonneplan", 2026, "feed_in_fee_per_kwh"): ("assumed", 0.0),
    ("zonneplan", 2027, "feed_in_fee_per_kwh"): ("assumed", 0.0),
    ("zonneplan", 2027, "fixed_monthly"): ("assumed", 6.25),
    ("nextenergy", 2026, "purchase_markup"): ("assumed", 0.021),
    ("nextenergy", 2026, "fixed_monthly"): ("assumed", 7.99),
    ("nextenergy", 2027, "purchase_markup"): ("missing", None),
    ("nextenergy", 2027, "fixed_monthly"): ("missing", None),
    # Zonnebonus cap per contract year, unconfirmed (#4019).
    ("nextenergy", 2027, "feed_in_bonus"): ("assumed", 75.0),
}
# Confirmed on purpose: "Nee, bij NextEnergy betaal je geen terugleverkosten".
CONFIRMED_EXCEPTION = ("nextenergy", 2027, "feed_in_fee_per_kwh")

# Non-zero sentinels: zero would be indistinguishable from an exclusion.
SENTINEL = {
    "purchase_markup": 0.01,
    "feed_in_fee_per_kwh": 0.01,
    "fixed_monthly": 1.0,
}
# The quantity each kind drives.
DRIVEN = {
    "purchase_markup": "import_price",
    "feed_in_fee_per_kwh": "net_feed_in",
    "fixed_monthly": "fixed_monthly_eur",
}


def _components(registry: Registry):
    for p in registry.profiles:
        if p.supplier_id in SUPPLIERS:
            for c in p.components:
                yield (p.supplier_id, p.valid_from.year, c.kind), p, c


def _tariff(registry: Registry, profile: Profile):
    # The calculator refuses a confirmed fraction bonus (priced in the comparison
    # simulator); unconfirm it in every run alike so it stays out of the amounts.
    profile = dataclasses.replace(
        profile,
        components=tuple(
            dataclasses.replace(c, confirmed=False, status="assumed")
            if c.kind == "feed_in_bonus" and c.unit != "eur_per_kwh"
            else c
            for c in profile.components
        ),
    )
    reg = dataclasses.replace(registry, profiles=(profile,))
    (result,) = supplier_quarter_tariffs(
        [MARKET_DIRECTION],
        [_probe_date(profile)],
        reg,
        profile.supplier_id,
        profile.contract_id,
        AMS,
        energy_tax_excl=ENERGY_TAX_EXCL,
        vat=VAT,
    )
    assert result is not None
    return result


def _with_component(profile: Profile, kind: str, **changes) -> Profile:
    comps = tuple(
        dataclasses.replace(c, **changes) if c.kind == kind else c
        for c in profile.components
    )
    return dataclasses.replace(profile, components=comps)


def _gate_blocks(registry: Registry, profile: Profile) -> bool:
    terms = UserTerms().with_confirmation(
        profile, ProfileConfirmation(profile.version, profile.valid_from)
    )
    res = resolve(
        registry, terms, profile.supplier_id, profile.contract_id, profile.valid_from
    )
    return bool(res.blocks_gate)


def assert_guard(registry: Registry) -> None:
    """Raise AssertionError when an open component could count as reliable."""
    open_now = {key: c for key, _p, c in _components(registry) if not c.confirmed}
    assert set(open_now) == set(PINNED_OPEN), (
        f"open components differ from the pins: unpinned "
        f"{sorted(set(open_now) - set(PINNED_OPEN))}, gone "
        f"{sorted(set(PINNED_OPEN) - set(open_now))}"
    )
    for key, (status, value) in PINNED_OPEN.items():
        c = open_now[key]
        assert (c.status, c.value) == (status, value), f"{key}: {c.status}/{c.value}"
        assert (c.status == "missing") == (c.value is None), f"{key}: value/status"
    for key, _p, c in _components(registry):
        if key == CONFIRMED_EXCEPTION:
            assert c.confirmed and c.status == "confirmed" and c.value == 0.0
    for key, p, c in _components(registry):
        if c.confirmed:
            continue
        kind = key[2]
        base = _tariff(registry, p)
        assert kind in base.unconfirmed_kinds, f"{key}: not in unconfirmed_kinds"
        # The bundled run equals the run without the component: never counted,
        # a None never read as 0.
        without = dataclasses.replace(
            p, components=tuple(x for x in p.components if x is not c)
        )
        assert dataclasses.replace(base, unconfirmed_kinds=()) == dataclasses.replace(
            _tariff(registry, without), unconfirmed_kinds=()
        ), f"{key}: counted in the amounts"
        if kind not in SENTINEL:
            # The Zonnebonus cap (#4019) drives no quarter price at all.
            continue
        sentinel = _with_component(
            p, kind, value=SENTINEL[kind], confirmed=True, status="confirmed"
        )
        field = DRIVEN[kind]
        assert getattr(_tariff(registry, sentinel), field) != getattr(base, field), (
            f"{key}: {field} unchanged by a confirmed sentinel"
        )
        if is_decision_relevant(kind):
            assert _gate_blocks(registry, p), f"{key}: does not block the gate"


def test_guard_holds_for_bundled_registry():
    assert_guard(BUNDLED)


def test_pins_cover_eight_components_and_exception_is_confirmed():
    assert len(PINNED_OPEN) == 8
    by_key = {key: c for key, _p, c in _components(BUNDLED)}
    c = by_key[CONFIRMED_EXCEPTION]
    assert c.confirmed and c.status == "confirmed" and c.value == 0.0
    assert CONFIRMED_EXCEPTION not in PINNED_OPEN


@pytest.mark.parametrize("key", sorted(PINNED_OPEN), ids=str)
def test_open_component_excluded_listed_and_gated(key):
    supplier, year, kind = key
    (profile,) = [
        p
        for p in BUNDLED.profiles
        if p.supplier_id == supplier and p.valid_from.year == year
    ]
    base = _tariff(BUNDLED, profile)
    assert kind in base.unconfirmed_kinds
    if kind not in SENTINEL:
        # The Zonnebonus cap (#4019) drives no quarter price: only listed.
        return
    sentinel = _with_component(
        profile, kind, value=SENTINEL[kind], confirmed=True, status="confirmed"
    )
    assert getattr(_tariff(BUNDLED, sentinel), DRIVEN[kind]) != getattr(
        base, DRIVEN[kind]
    )
    assert _gate_blocks(BUNDLED, profile) == any(
        is_decision_relevant(k) for k in profile_open_kinds(profile)
    )


def profile_open_kinds(profile: Profile) -> list[str]:
    return [c.kind for c in profile.components if not c.confirmed]


def _mutate(registry: Registry, key, **changes) -> Registry:
    supplier, year, kind = key
    profiles = tuple(
        _with_component(p, kind, **changes)
        if p.supplier_id == supplier and p.valid_from.year == year
        else p
        for p in registry.profiles
    )
    return dataclasses.replace(registry, profiles=profiles)


def test_guard_fails_when_a_pinned_component_becomes_confirmed():
    mutated = _mutate(
        BUNDLED,
        ("zonneplan", 2027, "fixed_monthly"),
        confirmed=True,
        status="confirmed",
    )
    with pytest.raises(AssertionError):
        assert_guard(mutated)


def test_guard_fails_when_a_missing_component_gets_a_value():
    mutated = _mutate(BUNDLED, ("nextenergy", 2027, "purchase_markup"), value=0.03)
    with pytest.raises(AssertionError):
        assert_guard(mutated)


def test_guard_fails_when_an_unpinned_open_component_appears():
    mutated = _mutate(
        BUNDLED,
        ("nextenergy", 2027, "feed_in_fee_per_kwh"),
        confirmed=False,
        status="assumed",
    )
    with pytest.raises(AssertionError):
        assert_guard(mutated)


def test_guard_fails_when_the_exception_is_no_longer_confirmed_zero():
    mutated = _mutate(BUNDLED, CONFIRMED_EXCEPTION, value=0.05)
    with pytest.raises(AssertionError):
        assert_guard(mutated)


def test_2027_profiles_of_both_suppliers_exist():
    ids = {_id(p) for p in PROFILES_2027 if p.supplier_id in SUPPLIERS}
    assert len(ids) == 2
