"""Readable labels for the supplier dropdowns; stored values stay the raw ids."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.supplier_catalogue import (
    SupplierChoice,
    choices_from_registry,
    readable_name,
    terms_for_choice,
)

_REGISTRY = (
    Path(__file__).parent.parent
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "tariffs"
    / "data"
    / "registry.json"
)
_PROFILES = load_registry(json.loads(_REGISTRY.read_text())).profiles


def test_positional_construction_and_value_are_unchanged() -> None:
    choice = SupplierChoice("a", "b")
    assert choice.value == "a/b"
    assert choice.label == "A - B"


def test_label_replaces_separators_and_title_cases() -> None:
    assert SupplierChoice("acme", "dynamic").label == "Acme - Dynamic"
    assert SupplierChoice("my_supplier", "fixed-1y").label == "My Supplier - Fixed 1Y"
    assert readable_name("a__b--c") == "A B C"


@pytest.mark.parametrize(
    "profile", _PROFILES, ids=lambda p: f"{p.supplier_id}/{p.contract_id}"
)
def test_every_registry_profile_has_a_title_cased_label(profile) -> None:
    choice = SupplierChoice(profile.supplier_id, profile.contract_id)
    assert choice.label
    assert choice.label == (
        f"{readable_name(profile.supplier_id)} - {readable_name(profile.contract_id)}"
    )
    assert choice.value == f"{profile.supplier_id}/{profile.contract_id}"


def test_choices_are_sorted_by_label_then_value() -> None:
    today = date(2026, 12, 13)
    choices = choices_from_registry(
        load_registry(json.loads(_REGISTRY.read_text())), today
    )
    keys = [(c.label, c.value) for c in choices]
    assert keys == sorted(keys)


def _registry(valid_to: str | None = "2027-01-01", confirmed: bool = True):
    def comp(kind, value, ok):
        return {
            "kind": kind,
            "value": value,
            "unit": "eur_per_kwh",
            "incl_vat": True,
            "condition": None,
            "confirmed": ok,
            "source_url": "https://example.com/p",
            "source_date": "2026-06-01",
            "note": "n",
        }

    data = json.loads(_REGISTRY.read_text())
    profile = {
        "supplier_id": "acme",
        "contract_id": "dyn",
        "valid_from": "2026-01-01",
        "valid_to": valid_to,
        "version": 1,
        "source": {"url": "https://example.com", "retrieved_at": "2026-06-01"},
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": [
            comp("purchase_markup", 0.02, confirmed),
            {**comp("feed_in_markup", None, False), "status": "missing"},
        ],
    }
    data["profiles"] = [profile]
    return load_registry(data)


def test_terms_list_the_four_terms_with_validity_dates() -> None:
    terms = terms_for_choice(_registry(), "acme", "dyn", date(2026, 6, 1))
    assert [t.term for t in terms] == [
        "purchase_markup",
        "feed_in_markup",
        "vat",
        "energy_tax",
    ]
    markup = terms[0]
    assert (markup.value, markup.valid_from, markup.valid_to) == (
        0.02,
        date(2026, 1, 1),
        date(2027, 1, 1),
    )
    assert terms[3].valid_from is not None


def test_a_missing_value_is_unconfirmed_and_never_zero() -> None:
    compensation = terms_for_choice(_registry(), "acme", "dyn", date(2026, 6, 1))[1]
    assert compensation.value is None
    assert compensation.unconfirmed is True


def test_the_confirmed_flag_follows_the_catalogue_component() -> None:
    on = terms_for_choice(_registry(), "acme", "dyn", date(2026, 6, 1))[0]
    off = terms_for_choice(_registry(confirmed=False), "acme", "dyn", date(2026, 6, 1))[
        0
    ]
    assert (on.unconfirmed, off.unconfirmed) == (False, True)


def test_an_expired_or_unknown_profile_has_no_terms() -> None:
    assert terms_for_choice(_registry(), "acme", "dyn", date(2027, 1, 1)) == ()
    assert terms_for_choice(_registry(), "acme", "nope", date(2026, 6, 1)) == ()


def test_nextenergy_2027_feed_in_is_floored_at_half_the_bare_price() -> None:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
    )

    registry = load_bundled()
    profile = next(
        p
        for p in registry.profiles
        if p.supplier_id == "nextenergy" and p.valid_from == date(2027, 1, 1)
    )
    kinds = {c.kind for c in profile.components}
    # The unconfirmed Zonnebonus cap (#4019) never enters the prices.
    assert "feed_in_bonus" in kinds
    # Synthetic bare prices in EUR/kWh: high, low, zero and negative.
    market = [0.30, 0.04, 0.0, -0.05]
    starts = [datetime(2027, 3, 1, 12, 15 * i, tzinfo=UTC) for i in range(4)]
    tariffs = supplier_quarter_tariffs(
        market,
        starts,
        registry,
        "nextenergy",
        "dynamic",
        UTC,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    import dataclasses

    stripped = dataclasses.replace(
        registry,
        profiles=tuple(
            dataclasses.replace(
                p,
                components=tuple(c for c in p.components if c.kind != "feed_in_bonus"),
            )
            if p is profile
            else p
            for p in registry.profiles
        ),
    )
    without = supplier_quarter_tariffs(
        market,
        starts,
        stripped,
        "nextenergy",
        "dynamic",
        UTC,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    prices = [(t.import_price, t.net_feed_in, t.earns) for t in tariffs]
    assert prices == [
        (t.import_price, t.net_feed_in, t.earns) for t in without
    ]  # the cap never changes a quarter price (#4019)
    for m, t in zip(market, tariffs, strict=True):
        assert t is not None
        if m > 0:
            assert t.net_feed_in >= 0.5 * m
        else:
            # The floor only lifts positive prices; it never pushes one lower.
            # The page allows a negative hourly price (only the monthly average
            # is never negative), so the quarter price passes through.
            assert t.net_feed_in >= m
            assert t.net_feed_in == pytest.approx(m)


def _zonneplan_2027():
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
    )

    registry = load_bundled()
    profile = next(
        p
        for p in registry.profiles
        if p.supplier_id == "zonneplan" and p.valid_from == date(2027, 1, 1)
    )
    return registry, profile


def _zonneplan_quarter(registry):
    import dataclasses
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )

    # The calculator refuses the confirmed 'fraction' feed_in_bonus (priced in
    # the comparison simulator), so drop it; fixed_monthly is left untouched.
    profiles = tuple(
        dataclasses.replace(
            p,
            components=tuple(c for c in p.components if c.kind != "feed_in_bonus"),
        )
        if p.supplier_id == "zonneplan"
        else p
        for p in registry.profiles
    )
    (tariff,) = supplier_quarter_tariffs(
        [0.10],
        [datetime(2027, 3, 1, 12, 0, tzinfo=UTC)],
        dataclasses.replace(registry, profiles=profiles),
        "zonneplan",
        "dynamic",
        UTC,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    assert tariff is not None
    return tariff


def test_zonneplan_2027_fixed_monthly_is_unconfirmed_and_not_priced() -> None:
    registry, profile = _zonneplan_2027()
    comp = next(c for c in profile.components if c.kind == "fixed_monthly")
    assert comp.value == 6.25
    assert comp.confirmed is False
    assert comp.status == "assumed"
    assert _zonneplan_quarter(registry).fixed_monthly_eur == 0.0


def test_zonneplan_2027_confirmation_of_v2_leaves_fixed_monthly_unconfirmed() -> None:
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        UserTerms,
        resolve,
    )

    registry, profile = _zonneplan_2027()
    assert profile.version == 2
    # Every kind that was unconfirmed before this change (none: all confirmed).
    terms = UserTerms().confirm_profile(
        profile, [c.kind for c in profile.components if c.kind != "fixed_monthly"]
    )
    res = resolve(registry, terms, "zonneplan", "dynamic", date(2027, 3, 1))
    assert res.profile is not None
    assert res.profile.version == 2
    applied = {c.kind: c for c in res.profile.components}
    assert applied["fixed_monthly"].confirmed is False
    confirmed = {k for conf in terms.confirmations for k in conf.components}
    assert "fixed_monthly" not in confirmed
    assert any("fixed_monthly" in r for r in res.reasons)
    assert _zonneplan_quarter(registry).fixed_monthly_eur == 0.0
