"""A supplier-terms confirmation belongs to one profile (version + valid_from)."""

from __future__ import annotations

import dataclasses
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
    ProfileOverrides,
    UserTerms,
    catalogue_confirms_profile,
    field_status,
    resolve,
    unconfirmed_kinds,
)
from custom_components.alpha_ems_manager.ems_runtime import registry_notice

SUPPLIER, CONTRACT = "frank-energie", "dynamic"
D26, D27 = date(2026, 6, 1), date(2027, 6, 1)


@pytest.fixture(scope="module")
def bundled():
    return load_bundled()


@pytest.fixture(scope="module")
def registry(bundled):
    """The bundled catalogue with one blocking 2027 kind left unconfirmed.

    #3434: the bundled 2027 profile is fully catalogue-confirmed and so counts
    as confirmed without a user confirmation. The rule these tests protect
    (a confirmation belongs to one profile; an unconfirmed 2027 quarter is
    blocked) still holds for a 2027 profile the catalogue does not settle, so
    the 2027 purchase markup is made unconfirmed here.
    """
    profiles = []
    for p in bundled.profiles:
        if (p.supplier_id, p.contract_id) == (SUPPLIER, CONTRACT) and (
            p.valid_from.year == 2027
        ):
            comps = tuple(
                dataclasses.replace(c, confirmed=False, status="assumed")
                if c.kind == "purchase_markup"
                else c
                for c in p.components
            )
            p = dataclasses.replace(p, components=comps)
        profiles.append(p)
    return dataclasses.replace(bundled, profiles=tuple(profiles))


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


def test_fully_catalogue_confirmed_2027_profile_resolves_as_confirmed(bundled):
    """#3434: the bundled 2027 profile needs no user confirmation."""
    _, p27 = _profiles(bundled)
    terms = UserTerms()
    assert catalogue_confirms_profile(p27)
    assert terms.is_confirmed(p27)
    res = resolve(bundled, terms, SUPPLIER, CONTRACT, D27)
    assert not res.needs_confirmation
    assert res.profile is not None and res.profile.valid_from == p27.valid_from
    assert field_status(p27, terms)["profile_confirmed"] is True


def test_unsettled_2027_profile_is_not_catalogue_confirmed(registry):
    """#3434: the synthetic 2027 profile of this module needs the user."""
    _, p27 = _profiles(registry)
    assert not catalogue_confirms_profile(p27)
    assert not UserTerms().is_confirmed(p27)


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


def test_2027_field_status_stays_unconfirmed_after_confirming_2026(registry):
    import dataclasses

    p26, _ = _profiles(registry)
    # synthetic 2027 profile with the same (unconfirmed) markups as 2026
    p27 = dataclasses.replace(p26, valid_from=date(2027, 1, 1))
    kinds = {c.kind for c in p26.components if not c.confirmed}
    terms = UserTerms(confirmations=(_confirm(p26, kinds),))
    rows26 = {r["kind"]: r for r in field_status(p26, terms)["fields"]}
    rows27 = {r["kind"]: r for r in field_status(p27, terms)["fields"]}
    markups = [
        c.kind
        for c in p27.components
        if c.kind.endswith("_markup") and not c.confirmed and c.value is not None
    ]
    assert markups
    for kind in markups:
        assert rows26[kind]["reason"] == "user_confirmed"
        assert rows27[kind]["status"] == "unconfirmed"
        assert rows27[kind]["reason"] == "value_not_confirmed"


def test_auto_confirmed_later_profile_reports_user_confirmed(registry):
    import dataclasses

    from custom_components.alpha_ems_manager.ems_runtime import tariff_auto_confirm

    p26, _ = _profiles(registry)
    later = dataclasses.replace(p26, valid_from=date(2027, 1, 1))
    kinds = {
        c.kind
        for c in p26.components
        if not c.confirmed and c.value is not None and c.condition is None
    }
    assert kinds
    terms = UserTerms(confirmations=(_confirm(p26, kinds),))
    decided = tariff_auto_confirm.decide(later, p26, terms)
    assert decided is not None and kinds <= decided.components
    terms = terms.with_confirmation(later, decided)
    rows = {r["kind"]: r for r in field_status(later, terms)["fields"]}
    for kind in kinds:
        assert rows[kind]["status"] == "confirmed"
        assert (rows[kind]["source"], rows[kind]["reason"]) == (
            "user",
            "user_confirmed",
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
        profile_overrides=(
            ProfileOverrides(p26.version, p26.valid_from, (("purchase_markup", 0.01),)),
        ),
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


def test_unconfirmed_2027_quarter_is_blocked_not_assessed_via_2026(registry):
    """The profile valid on the step decides; a confirmed 2026 one never covers 2027."""
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs_by_step,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
        TariffOptions,
    )

    p26, p27 = _profiles(registry)
    kinds26 = {c.kind for c in p26.components}
    terms = UserTerms(confirmations=(_confirm(p26, components=kinds26),))
    r26 = resolve(registry, terms, SUPPLIER, CONTRACT, D26)
    r27 = resolve(registry, terms, SUPPLIER, CONTRACT, D27)
    assert r27.profile is not None and r27.profile.valid_from == p26.valid_from
    assert r27.pending is not None and r27.pending.valid_from == p27.valid_from
    assert r26.pending is None
    # the user's own energy tax keeps a statutory gap from masking the block
    opts = TariffOptions(
        rules_from=date(2026, 1, 1), energy_tax_table=((date(2026, 1, 1), 0.1),)
    )
    tz = ZoneInfo("Europe/Amsterdam")
    starts = [
        datetime(2026, 6, 1, 12, 0, tzinfo=tz),
        datetime(2027, 6, 1, 12, 0, tzinfo=tz),
    ]
    out = assess_tariffs_by_step(opts, [r26, r27], starts, tz, supplier_configured=True)
    assert out.blocked == (False, True)
    # #3434: only the unsettled blocking kind (the markup) is named now; the
    # bundled 2027 profile is fully catalogue-confirmed and would not block.
    assert "unconfirmed_supplier_profile:purchase_markup" in out.step_reasons[1]
    assert out.step_reasons[0] == ()


def test_pending_without_decision_relevant_gap_still_blocks_generically():
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs_by_step,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    tz = ZoneInfo("Europe/Amsterdam")
    # reuse a real profile, keep only non-blocking components as the pending one
    reg = load_bundled()
    p27 = profile_at(reg, SUPPLIER, CONTRACT, D27)
    assert p27 is not None
    from dataclasses import replace

    pending = replace(
        p27,
        components=tuple(c for c in p27.components if c.kind == "fixed_monthly"),
    )
    res = Resolution(None, True, ("x",), pending)
    out = assess_tariffs_by_step(
        None, [res], [datetime(2027, 6, 1, 12, tzinfo=tz)], tz, supplier_configured=True
    )
    assert "unconfirmed_supplier_profile" in out.step_reasons[0]


# --- overrides are scoped to one profile ------------------------------------


def test_override_of_one_profile_does_not_reach_the_next(registry):
    p26, p27 = _profiles(registry)
    terms = UserTerms().with_overrides(p26, (("purchase_markup", 0.01),))
    assert dict(terms.overrides_for(p26)) == {"purchase_markup": 0.01}
    assert terms.overrides_for(p27) == ()
    assert terms.overrides_for(None) == ()
    rows27 = {r["kind"]: r for r in field_status(p27, terms)["fields"]}
    assert rows27["purchase_markup"]["source"] == "catalogue"
    rows26 = {r["kind"]: r for r in field_status(p26, terms)["fields"]}
    assert rows26["purchase_markup"] == {
        "kind": "purchase_markup",
        "status": "confirmed",
        "source": "override",
        "reason": "override",
    }


def test_with_overrides_keeps_other_profiles_and_removes_on_empty(registry):
    p26, p27 = _profiles(registry)
    terms = UserTerms().with_overrides(p26, (("purchase_markup", 0.01),))
    terms = terms.with_overrides(p27, (("fixed_monthly", 4.0),))
    terms = terms.with_overrides(p27, (("fixed_monthly", 5.0),))
    assert dict(terms.overrides_for(p26)) == {"purchase_markup": 0.01}
    assert dict(terms.overrides_for(p27)) == {"fixed_monthly": 5.0}
    cleared = terms.with_overrides(p26, ())
    assert cleared.overrides_for(p26) == ()
    assert dict(cleared.overrides_for(p27)) == {"fixed_monthly": 5.0}


def test_flat_overrides_migrate_to_the_profile_valid_today(registry):
    p26, p27 = _profiles(registry)
    flat = {"overrides": {"purchase_markup": 0.01}}
    terms = UserTerms.from_dict(
        flat, registry=registry, supplier_id=SUPPLIER, contract_id=CONTRACT, today=D26
    )
    assert dict(terms.overrides_for(p26)) == {"purchase_markup": 0.01}
    assert terms.overrides_for(p27) == ()
    assert "overrides" not in terms.to_dict()
    assert UserTerms.from_dict(terms.to_dict()) == terms


def test_flat_overrides_without_a_profile_are_dropped(registry):
    flat = {"overrides": {"purchase_markup": 0.01}}
    assert UserTerms.from_dict(flat).profile_overrides == ()
    unknown = UserTerms.from_dict(
        flat, registry=registry, supplier_id="nope", contract_id="x", today=D26
    )
    assert unknown.profile_overrides == ()


def test_duplicate_profile_overrides_are_rejected():
    raw = {"version": 1, "valid_from": "2026-01-01", "values": {}}
    with pytest.raises(ValueError, match="duplicate"):
        UserTerms.from_dict({"profile_overrides": [raw, raw]})


@pytest.mark.parametrize(
    ("supplier", "valid_from", "kind"),
    [
        ("zonneplan", date(2026, 1, 1), "feed_in_fee_per_kwh"),
        ("zonneplan", date(2027, 1, 1), "feed_in_fee_per_kwh"),
        ("nextenergy", date(2026, 1, 1), "fixed_monthly"),
    ],
)
def test_unconfirmed_catalogue_values_surface_as_unconfirmed(
    registry, supplier, valid_from, kind
):
    """#3367: the assumed Zonneplan fee and NextEnergy fixed cost stay unconfirmed."""
    profile = next(
        p
        for p in registry.profiles
        if p.supplier_id == supplier
        and p.contract_id == CONTRACT
        and p.valid_from == valid_from
    )
    comp = next(c for c in profile.components if c.kind == kind)
    assert comp.confirmed is False
    assert kind in unconfirmed_kinds(profile)
    # a user confirmation of every other component does not settle this one
    others = {c.kind for c in profile.components if c.kind != kind}
    terms = UserTerms(confirmations=(_confirm(profile, components=others),))
    res = resolve(registry, terms, supplier, CONTRACT, valid_from)
    assert kind in unconfirmed_kinds(res.profile) or res.pending is not None


def test_unconfirmed_zonneplan_fee_reaches_the_blocking_gate(registry):
    """#3367: the unconfirmed 0.0 fee is decision-relevant and named in the reason.

    The NextEnergy fixed cost is non-blocking and must not be named as a blocker.
    """
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs_by_step,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    tz = ZoneInfo("Europe/Amsterdam")
    step = [datetime(2026, 6, 1, 12, tzinfo=tz)]
    zon = profile_at(registry, "zonneplan", CONTRACT, date(2026, 6, 1))
    nxt = profile_at(registry, "nextenergy", CONTRACT, date(2026, 6, 1))
    assert zon is not None and nxt is not None
    out = assess_tariffs_by_step(
        None, [Resolution(None, True, ("x",), zon)], step, tz, supplier_configured=True
    )
    assert out.blocked == (True,)
    assert "unconfirmed_supplier_profile:feed_in_fee_per_kwh" in out.step_reasons[0]
    assert "feed_in_fee_per_kwh" in unconfirmed_kinds(zon, decision_relevant=True)
    assert "fixed_monthly" not in unconfirmed_kinds(nxt, decision_relevant=True)
    assert "fixed_monthly" in unconfirmed_kinds(nxt)
