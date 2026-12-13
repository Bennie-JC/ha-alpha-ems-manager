"""A supplier-terms confirmation belongs to one profile (version + valid_from)."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    UserTerms,
    field_status,
    resolve,
)
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

SUPPLIER, CONTRACT = "frank-energie", "dynamic"
D26, D27 = date(2026, 6, 1), date(2027, 6, 1)


@pytest.fixture(scope="module")
def registry():
    return load_bundled()


def _profiles(registry):
    p26 = profile_at(registry, SUPPLIER, CONTRACT, D26)
    p27 = profile_at(registry, SUPPLIER, CONTRACT, D27)
    assert p26 is not None and p27 is not None
    assert p26.version == p27.version  # the very case the old check missed
    assert p26.valid_from != p27.valid_from
    return p26, p27


def _confirm(profile, components=(), conditions=()):
    return ProfileConfirmation(
        profile.version,
        profile.valid_from,
        frozenset(components),
        frozenset(conditions),
    )


def test_confirming_2026_does_not_confirm_2027(registry):
    p26, p27 = _profiles(registry)
    kinds = {c.kind for c in p26.components if not c.confirmed}
    conds = {c.condition for c in p26.components if c.condition}
    terms = UserTerms(confirmations=(_confirm(p26, kinds, conds),))
    res26 = resolve(registry, terms, SUPPLIER, CONTRACT, D26)
    assert res26.profile is not None
    assert not res26.needs_confirmation
    res27 = resolve(registry, terms, SUPPLIER, CONTRACT, D27)
    assert res27.needs_confirmation
    assert terms.is_confirmed(p26) and not terms.is_confirmed(p27)
    assert terms.components_for(p27) == frozenset()
    assert terms.conditions_for(p27) == frozenset()
    status = field_status(p27, terms)
    assert status["profile_confirmed"] is False
    assert not any(
        r["status"] == "confirmed"
        for r, c in zip(status["fields"], p27.components, strict=True)
        if not c.confirmed or c.condition
    )


def test_components_confirmed_for_2026_do_not_settle_the_same_kind_in_2027(registry):
    p26, p27 = _profiles(registry)
    kinds = {c.kind for c in p26.components if not c.confirmed and c.value is not None}
    assert kinds, "the 2026 profile must carry an unconfirmed component"
    terms = UserTerms(confirmations=(_confirm(p26, kinds),))
    res = resolve(registry, terms, SUPPLIER, CONTRACT, D27)
    assert res.needs_confirmation
    # falls back on the confirmed 2026 profile, never applies 2027 unconfirmed
    assert res.profile is not None and res.profile.valid_from == p26.valid_from
    assert terms.components_for(p27) == frozenset()


def test_confirmation_of_each_profile_is_independent(registry):
    p26, p27 = _profiles(registry)
    terms = UserTerms(confirmations=(_confirm(p26, conditions={"x"}),))
    terms = terms.with_confirmation(p27, _confirm(p27, conditions={"y"}))
    assert terms.conditions_for(p26) == {"x"} and terms.conditions_for(p27) == {"y"}
    terms = terms.with_confirmation(p26, None)
    assert not terms.is_confirmed(p26) and terms.conditions_for(p27) == {"y"}
    with pytest.raises(ValueError, match="does not belong"):
        terms.with_confirmation(p26, _confirm(p27))


def test_round_trip_is_stable(registry):
    p26, p27 = _profiles(registry)
    terms = UserTerms(
        overrides=(("purchase_markup", 0.01),),
        confirmations=(
            _confirm(p26, {"purchase_markup"}, {"c"}),
            _confirm(p27, set(), set()),
        ),
    )
    stored = terms.to_dict()
    assert "confirmed_profile_version" not in stored
    assert "confirmed_components" not in stored
    assert UserTerms.from_dict(stored) == terms
    assert UserTerms.from_dict(stored).to_dict() == stored


def test_duplicate_profile_confirmation_is_rejected():
    raw = {"version": 1, "valid_from": "2026-01-01"}
    with pytest.raises(ValueError, match="duplicate"):
        UserTerms.from_dict({"confirmations": [raw, raw]})


def _legacy(version=1, components=("purchase_markup",), conditions=("c",)):
    return {
        "confirmed_profile_version": version,
        "confirmed_components": list(components),
        "confirmed_conditions": list(conditions),
    }


def _migrate(registry, data, today):
    return UserTerms.from_dict(
        data,
        registry=registry,
        supplier_id=SUPPLIER,
        contract_id=CONTRACT,
        today=today,
    )


def test_legacy_terms_migrate_onto_the_profile_valid_today(registry):
    p26, p27 = _profiles(registry)
    terms = _migrate(registry, _legacy(p26.version), D26)
    assert terms.confirmations == (_confirm(p26, {"purchase_markup"}, {"c"}),)
    assert not terms.is_confirmed(p27)
    on27 = _migrate(registry, _legacy(p26.version), D27)
    assert on27.confirmations == (_confirm(p27, {"purchase_markup"}, {"c"}),)
    assert "confirmed_profile_version" not in terms.to_dict()


def test_legacy_terms_of_a_version_not_valid_today_are_dropped(registry):
    p26, _ = _profiles(registry)
    other = p26.version + 5
    assert _migrate(registry, _legacy(other), D26).confirmations == ()
    # no profile at all today
    assert (
        _migrate(registry, _legacy(p26.version), date(2020, 1, 1)).confirmations == ()
    )
    # no registry to migrate against: unconfirmed, the safe side
    assert UserTerms.from_dict(_legacy(1)).confirmations == ()
    # no confirmed version in the old data: nothing to migrate
    assert (
        _migrate(registry, {"confirmed_components": ["purchase_markup"]}, D26)
        == UserTerms()
    )


def test_new_key_wins_over_leftover_legacy_keys(registry):
    data = {**_legacy(), "confirmations": []}
    assert _migrate(registry, data, D26).confirmations == ()


def test_resolve_supplier_migrates_legacy_through_the_runtime_path(registry):
    """Call site: the runtime passes the registry, supplier and today."""
    p26, _ = _profiles(registry)
    cfg = SimpleNamespace(
        supplier_id=SUPPLIER, contract_id=CONTRACT, user_terms=_legacy(p26.version)
    )

    def _on(day):
        return patch.object(
            registry_notice.dt_util,
            "now",
            lambda: datetime.combine(day, datetime.min.time()),
        )

    with patch.object(registry_notice, "_registry", lambda: registry):
        with _on(D26):
            assert registry_notice.resolve_supplier(cfg).profile is not None
        # a stored confirmation of a profile that has expired asks again
        cfg.user_terms = {
            "confirmations": [_confirm(p26).to_dict()],
        }
        with _on(D27):
            res = registry_notice.resolve_supplier(cfg)
        assert res.needs_confirmation
