"""Tests for classify_update (synthetic profiles, no I/O)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.update_check import (
    MAX_RELATIVE_CHANGE,
)
from custom_components.alpha_ems_manager.ems.tariffs.update_class import (
    classify_update,
)

SRC = Source("https://example.invalid/a", date(2026, 1, 1), None)


def _comp(
    kind="purchase_markup",
    value=0.02,
    condition=None,
    confirmed=True,
    unit="eur_per_kwh",
    **kw,
):
    return Component(
        kind=kind,
        value=value,
        unit=unit,
        incl_vat=True,
        condition=condition,
        confirmed=confirmed,
        note=None,
        **kw,
    )


def _profile(components=None, **kw):
    base = {
        "supplier_id": "sup",
        "contract_id": "con",
        "valid_from": date(2026, 1, 1),
        "valid_to": date(2026, 12, 31),
        "version": 1,
        "source": SRC,
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": tuple(
            components
            if components is not None
            else [_comp(), _comp("fixed_monthly", 5.0)]
        ),
        "contract_type": "dynamic",
    }
    base.update(kw)
    return Profile(**base)


def test_only_dates_version_source_and_notes_differ_is_same_terms():
    prev = _profile()
    new = _profile(
        [
            replace(
                _comp(),
                note="n",
                source_url="https://example.invalid/b",
                source_date=date(2027, 1, 1),
                status="confirmed",
            ),
            _comp("fixed_monthly", 5.0),
        ],
        valid_from=date(2027, 1, 1),
        valid_to=None,
        version=2,
        source=Source("https://example.invalid/z", date(2027, 1, 2), date(2027, 1, 1)),
    )
    result = classify_update(prev, new)
    assert result.kind == "same_terms"
    assert result.same_terms
    assert result.reasons == ()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"supplier_id": "other"}, "supplier_changed"),
        ({"contract_id": "other"}, "contract_changed"),
        ({"contract_type": "fixed"}, "contract_type_changed"),
        ({"resolution": "hour"}, "resolution_changed"),
    ],
)
def test_identity_fields(change, reason):
    result = classify_update(_profile(), _profile(**change))
    assert result.kind == "materially_different"
    assert result.reasons == (reason,)


def test_kind_added_and_removed():
    prev = _profile()
    added = _profile(
        [_comp(), _comp("fixed_monthly", 5.0), _comp("feed_in_bonus", 0.01)]
    )
    assert classify_update(prev, added).reasons == ("kind_added:feed_in_bonus",)
    removed = _profile([_comp()])
    assert classify_update(prev, removed).reasons == (
        "confirmation_lost:fixed_monthly",
        "kind_removed:fixed_monthly",
    )


def test_condition_added_and_removed_reasons_sorted_unique():
    prev = _profile([_comp()])
    new = _profile([_comp(), _comp(condition="night", value=0.01)])
    added = classify_update(prev, new)
    assert added.reasons == (
        "condition_added:purchase_markup",
        "kind_added:purchase_markup",
    )
    removed = classify_update(new, prev)
    assert removed.reasons == (
        "condition_removed:purchase_markup",
        "confirmation_lost:purchase_markup",
        "kind_removed:purchase_markup",
    )
    assert list(added.reasons) == sorted(set(added.reasons))


def test_confirmed_becomes_unconfirmed_or_missing():
    prev = _profile()
    unconfirmed = _profile([_comp(confirmed=False), _comp("fixed_monthly", 5.0)])
    assert classify_update(prev, unconfirmed).reasons == (
        "confirmation_lost:purchase_markup",
    )
    missing_value = _profile([_comp(value=None), _comp("fixed_monthly", 5.0)])
    assert (
        "confirmation_lost:purchase_markup"
        in classify_update(prev, missing_value).reasons
    )


def test_previously_unconfirmed_staying_unconfirmed_is_same_terms():
    prev = _profile([_comp(confirmed=False)])
    assert classify_update(prev, _profile([_comp(confirmed=False)])).same_terms


def test_threshold_boundaries():
    base = 0.04
    prev = _profile([_comp(value=base)])
    under = base * (1 + MAX_RELATIVE_CHANGE * 0.99)
    over = base * (1 + MAX_RELATIVE_CHANGE * 1.01)
    assert classify_update(prev, _profile([_comp(value=under)])).same_terms
    assert classify_update(prev, _profile([_comp(value=base * 0.51)])).same_terms
    over_result = classify_update(prev, _profile([_comp(value=over)]))
    assert over_result.reasons == ("value_jump:purchase_markup",)
    assert classify_update(prev, _profile([_comp(value=base * 0.49)])).reasons == (
        "value_jump:purchase_markup",
    )


def test_zero_to_nonzero_and_sign_flip():
    zero = _profile([_comp(value=0.0)])
    assert classify_update(zero, _profile([_comp(value=0.001)])).reasons == (
        "value_jump:purchase_markup",
    )
    assert classify_update(zero, _profile([_comp(value=0.0)])).same_terms
    pos = _profile([_comp(value=0.01)])
    assert classify_update(pos, _profile([_comp(value=-0.01)])).reasons == (
        "value_jump:purchase_markup",
    )


def test_deterministic():
    a, b = _profile(), _profile(supplier_id="x", resolution="hour")
    assert classify_update(a, b) == classify_update(a, b)


def test_change_of_exactly_the_threshold_is_same_terms():
    prev = _profile([_comp("fixed_monthly", 4.0)])
    assert classify_update(prev, _profile([_comp("fixed_monthly", 6.0)])).same_terms
    assert classify_update(prev, _profile([_comp("fixed_monthly", 2.0)])).same_terms


def test_unit_switch_is_reported_as_unit_changed_only():
    prev = _profile([_comp("feed_in_markup", 0.02)])
    new = _profile([_comp("feed_in_markup", 0.85, unit="fraction_of_supply_tariff")])
    assert classify_update(prev, new).reasons == ("unit_changed:feed_in_markup",)


def test_unit_switch_next_to_a_real_removal_keeps_both_reasons():
    prev = _profile([_comp("feed_in_markup", 0.02), _comp("fixed_monthly", 5.0)])
    new = _profile([_comp("feed_in_markup", 0.85, unit="fraction_of_supply_tariff")])
    assert classify_update(prev, new).reasons == (
        "confirmation_lost:fixed_monthly",
        "kind_removed:fixed_monthly",
        "unit_changed:feed_in_markup",
    )
