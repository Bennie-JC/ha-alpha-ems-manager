"""Catalogue check of 2026-12-28 (#4698): data and metadata only.

The expected values are pinned from the registry as it was before the edit
(data_version 22); the edit must not change any confirmation or any live
calculator output.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.calculator import _tariff_for
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import unconfirmed_kinds

# (supplier, valid_from, kind, confirmed, status) of the pre-PR registry.
PRE_PR_FLAGS = [
    ("anwb-energie", "2026-01-01", "fixed_monthly", False, "assumed"),
    ("anwb-energie", "2026-01-01", "purchase_markup", False, "assumed"),
    ("anwb-energie", "2027-01-01", "feed_in_fee_per_kwh", True, "confirmed"),
    ("anwb-energie", "2027-01-01", "fixed_monthly", False, "missing"),
    ("anwb-energie", "2027-01-01", "purchase_markup", False, "assumed"),
    ("frank-energie", "2026-01-01", "feed_in_bonus", False, "assumed"),
    ("frank-energie", "2026-01-01", "feed_in_markup", False, "assumed"),
    ("frank-energie", "2026-01-01", "fixed_monthly", False, "assumed"),
    ("frank-energie", "2026-01-01", "purchase_markup", False, "assumed"),
    ("frank-energie", "2027-01-01", "feed_in_markup", True, "confirmed"),
    ("frank-energie", "2027-01-01", "feed_in_markup", True, "confirmed"),
    ("frank-energie", "2027-01-01", "fixed_monthly", True, "confirmed"),
    ("frank-energie", "2027-01-01", "purchase_markup", True, "confirmed"),
    ("nextenergy", "2026-01-01", "fixed_monthly", False, "assumed"),
    ("nextenergy", "2026-01-01", "purchase_markup", False, "assumed"),
    ("nextenergy", "2027-01-01", "feed_in_bonus", False, "assumed"),
    ("nextenergy", "2027-01-01", "feed_in_fee_per_kwh", True, "confirmed"),
    ("nextenergy", "2027-01-01", "feed_in_markup", True, "confirmed"),
    ("nextenergy", "2027-01-01", "fixed_monthly", False, "missing"),
    ("nextenergy", "2027-01-01", "purchase_markup", False, "missing"),
    ("tibber", "2026-09-01", "feed_in_fee_per_kwh", True, "confirmed"),
    ("tibber", "2026-09-01", "fixed_monthly", False, "assumed"),
    ("tibber", "2026-09-01", "purchase_markup", False, "assumed"),
    ("tibber", "2027-01-01", "feed_in_fee_per_kwh", False, "assumed"),
    ("tibber", "2027-01-01", "fixed_monthly", False, "assumed"),
    ("tibber", "2027-01-01", "purchase_markup", False, "assumed"),
    ("zonneplan", "2026-01-01", "feed_in_bonus", True, "confirmed"),
    ("zonneplan", "2026-01-01", "feed_in_fee_per_kwh", False, "assumed"),
    ("zonneplan", "2026-01-01", "feed_in_markup", True, "confirmed"),
    ("zonneplan", "2027-01-01", "feed_in_bonus", True, "confirmed"),
    ("zonneplan", "2027-01-01", "feed_in_fee_per_kwh", True, "confirmed"),
    ("zonneplan", "2027-01-01", "feed_in_markup", True, "confirmed"),
    ("zonneplan", "2027-01-01", "fixed_monthly", False, "assumed"),
    ("zonneplan", "2027-01-01", "purchase_markup", True, "confirmed"),
]
NEW_FLAG = ("frank-energie", "2027-01-01", "feed_in_bonus", False, "assumed")

# (supplier, valid_from): import, net feed-in, fixed monthly, unconfirmed kinds
# at market 0.10, energy tax 0.09161 excl. VAT, VAT 21 %, captured pre-PR.
PRE_PR_TARIFFS = {
    ("frank-energie", "2026-01-01"): (
        0.2318481,
        0.1,
        0,
        ("feed_in_bonus", "feed_in_markup", "fixed_monthly", "purchase_markup"),
    ),
    ("frank-energie", "2027-01-01"): (0.2499981, 0.11815, 7.25, ()),
    ("tibber", "2026-09-01"): (
        0.2318481,
        0.082,
        0,
        ("fixed_monthly", "purchase_markup"),
    ),
    ("tibber", "2027-01-01"): (
        0.2318481,
        0.1,
        0,
        ("feed_in_fee_per_kwh", "fixed_monthly", "purchase_markup"),
    ),
    ("anwb-energie", "2026-01-01"): (
        0.2318481,
        0.1,
        0,
        ("fixed_monthly", "purchase_markup"),
    ),
    ("anwb-energie", "2027-01-01"): (
        0.2318481,
        0.1,
        0,
        ("fixed_monthly", "purchase_markup"),
    ),
    ("nextenergy", "2026-01-01"): (
        0.2318481,
        0.1,
        0,
        ("fixed_monthly", "purchase_markup"),
    ),
    ("nextenergy", "2027-01-01"): (
        0.2318481,
        0.1,
        0,
        ("feed_in_bonus", "fixed_monthly", "purchase_markup"),
    ),
}
# The only intended difference: Frank 2027 lists the new unconfirmed bonus.
EXPECTED_TARIFF_DELTA = {("frank-energie", "2027-01-01"): ("feed_in_bonus",)}


def _profile(supplier: str, valid_from: str):
    return next(
        p
        for p in load_bundled().profiles
        if p.supplier_id == supplier and str(p.valid_from) == valid_from
    )


def _comp(supplier: str, valid_from: str, kind: str):
    return [c for c in _profile(supplier, valid_from).components if c.kind == kind]


def _flags():
    return sorted(
        (p.supplier_id, str(p.valid_from), c.kind, c.confirmed, c.status)
        for p in load_bundled().profiles
        for c in p.components
    )


def test_confirmation_flags_only_gain_the_new_unconfirmed_frank_2027_bonus():
    assert _flags() == sorted([*PRE_PR_FLAGS, NEW_FLAG])


def test_frank_2027_confirmed_components_unchanged_and_gate_open():
    p = _profile("frank-energie", "2027-01-01")
    confirmed = sorted(
        (c.kind, c.value, c.unit, c.incl_vat) for c in p.components if c.confirmed
    )
    assert confirmed == sorted(
        [
            ("feed_in_markup", 0.5, "fraction_of_supply_tariff", False),
            ("feed_in_markup", 0.01815, "eur_per_kwh", True),
            ("purchase_markup", 0.01815, "eur_per_kwh", True),
            ("fixed_monthly", 7.25, "eur", True),
        ]
    )
    assert unconfirmed_kinds(p, decision_relevant=True) == ()


def test_frank_2027_new_bonus_fields():
    (c,) = _comp("frank-energie", "2027-01-01", "feed_in_bonus")
    assert (c.value, c.unit, c.condition, c.confirmed, c.status) == (
        0.15,
        "fraction",
        "frank_panel_control_daytime",
        False,
        "assumed",
    )
    assert c.source_url.startswith("https://frankenergie.nl/nl/kennisbank/")
    assert str(c.source_date) == "2026-12-28"
    (c26,) = _comp("frank-energie", "2026-01-01", "feed_in_bonus")
    assert (c26.value, c26.confirmed, c26.source_url) == (0.15, False, c.source_url)


def test_frank_2026_fixed_monthly_value_and_source():
    (c,) = _comp("frank-energie", "2026-01-01", "fixed_monthly")
    assert (c.value, c.confirmed, c.status) == (7.25, False, "assumed")
    assert c.source_url.endswith("dynamisch-energiecontract-vergelijken")
    assert str(c.source_date) == "2026-12-28"
    assert "no validity date" in c.note


def test_nextenergy_2027_bonus_stays_unconfirmed():
    (c,) = _comp("nextenergy", "2027-01-01", "feed_in_bonus")
    assert (c.value, c.unit, c.confirmed) == (75.0, "eur_per_contract_year_max", False)
    assert str(c.source_date) == "2026-12-28"
    # The calculator completes (an unconfirmed bonus is skipped, no ValueError).
    _tariff_for(
        datetime(2027, 1, 1, tzinfo=UTC),
        0.1,
        _profile("nextenergy", "2027-01-01"),
        0.09161,
        0.21,
        None,
    )


@pytest.mark.parametrize(
    ("supplier", "valid_from", "kind"),
    [
        ("tibber", "2026-09-01", "purchase_markup"),
        ("tibber", "2026-09-01", "fixed_monthly"),
        ("anwb-energie", "2026-01-01", "fixed_monthly"),
        ("anwb-energie", "2026-01-01", "purchase_markup"),
    ],
)
def test_missing_source_urls_added(supplier, valid_from, kind):
    (c,) = _comp(supplier, valid_from, kind)
    assert c.source_url
    assert str(c.source_date) == "2026-12-28"
    assert not c.confirmed


def test_anwb_purchase_markup_stays_unconfirmed_with_not_found_note():
    for vf in ("2026-01-01", "2027-01-01"):
        (c,) = _comp("anwb-energie", vf, "purchase_markup")
        assert not c.confirmed
        assert "not found on" in c.note


@pytest.mark.parametrize(("supplier", "valid_from"), sorted(PRE_PR_TARIFFS))
def test_calculator_output_unchanged(supplier, valid_from):
    imp, feed, fixed, kinds = PRE_PR_TARIFFS[(supplier, valid_from)]
    t = _tariff_for(
        datetime(2027, 1, 1, tzinfo=UTC),
        0.10,
        _profile(supplier, valid_from),
        0.09161,
        0.21,
        None,
    )
    assert t.import_price == pytest.approx(imp)
    assert t.net_feed_in == pytest.approx(feed)
    assert t.fixed_monthly_eur == pytest.approx(fixed)
    expected = EXPECTED_TARIFF_DELTA.get((supplier, valid_from), kinds)
    assert tuple(t.unconfirmed_kinds) == tuple(sorted({*kinds, *expected}))


def test_zonneplan_components_unedited_and_calculator_raise_is_pre_existing():
    # Pre-existing: a confirmed `fraction` feed_in_bonus makes _sum raise.
    for vf in ("2026-01-01", "2027-01-01"):
        with pytest.raises(ValueError, match="unsupported unit"):
            _tariff_for(
                datetime(2027, 1, 1, tzinfo=UTC),
                0.1,
                _profile("zonneplan", vf),
                0.09161,
                0.21,
                None,
            )
    z27 = {
        c.kind: (c.value, c.unit, c.confirmed, c.status)
        for c in _profile("zonneplan", "2027-01-01").components
    }
    assert z27["feed_in_bonus"] == (0.1, "fraction", True, "confirmed")
    assert z27["purchase_markup"] == (0.02, "eur_per_kwh", True, "confirmed")
    assert z27["feed_in_fee_per_kwh"] == (0.0, "eur_per_kwh", True, "confirmed")
    assert (
        profile_at(load_bundled(), "zonneplan", "dynamic", date(2027, 6, 1)) is not None
    )
