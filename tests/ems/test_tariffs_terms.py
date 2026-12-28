"""Tests for user terms and profile resolution (invented data only)."""

from __future__ import annotations

import ast
import dataclasses
from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    ProfileOverrides,
    UserTerms,
    catalogue_confirms_profile,
    field_status,
    resolve,
    uncertain_terms,
)
from tests.announced_rules import announced_2027_rules


def _comp(kind, value, condition=None, confirmed=True):
    return {
        "kind": kind,
        "value": value,
        "unit": "eur_per_kwh",
        "incl_vat": True,
        "condition": condition,
        "confirmed": confirmed,
        "source_url": "https://example.invalid/proof",
        "source_date": "2026-11-01",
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
# The next year's catalogue value is not confirmed (the catalogue alone would
# confirm the profile otherwise).
COMPS_UNCONFIRMED = [
    _comp("purchase_markup", 0.02, confirmed=False),
    _comp("feed_in_bonus", 0.01, condition="slim"),
]
V2 = _profile(2, "2027-01-01", None, COMPS_UNCONFIRMED)
V1_UNCONFIRMED = _profile(1, "2026-01-01", "2027-01-01", COMPS_UNCONFIRMED)
D26 = date(2026, 6, 1)
START26 = date(2026, 1, 1)
START27 = date(2027, 1, 1)


def _terms(
    version=1, valid_from=START26, components=(), conditions=(), overrides=(), **kw
) -> UserTerms:
    """Terms with one confirmation (and overrides) of (version, valid_from)."""
    conf = ProfileConfirmation(
        version, valid_from, frozenset(components), frozenset(conditions)
    )
    scoped = (ProfileOverrides(version, valid_from, overrides),) if overrides else ()
    return UserTerms(confirmations=(conf,), profile_overrides=scoped, **kw)


D27 = date(2027, 6, 1)


def test_confirmed_version_without_bonus_by_default():
    res = resolve(_registry(V1), _terms(), "s", "c", D26)
    assert not res.needs_confirmation
    assert [c.kind for c in res.profile.components] == ["purchase_markup"]


def test_confirmed_condition_counts_bonus():
    terms = _terms(conditions={"slim"})
    res = resolve(_registry(V1), terms, "s", "c", D26)
    assert len(res.profile.components) == 2


def test_new_version_needs_confirmation_and_keeps_old():
    res = resolve(_registry(V1, V2), _terms(), "s", "c", D27)
    assert res.needs_confirmation
    assert res.profile.version == 1
    assert res.reasons


def test_fallback_to_old_profile_never_counts_as_confirmed_tariffs():
    """The old-profile fallback keeps a profile but the assessment blocks."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs import (
        TariffOptions,
        assess_tariffs_by_step,
    )

    res = resolve(_registry(V1, V2), _terms(), "s", "c", D27)
    assert res.profile is not None and res.needs_confirmation
    out = assess_tariffs_by_step(
        TariffOptions(energy_tax_eur_kwh=0.1),
        [res],
        [datetime(2027, 6, 1, 10, 0, tzinfo=UTC)],
        ZoneInfo("Europe/Amsterdam"),
        supplier_configured=True,
    )
    assert out.confirmed is False
    assert "profile_needs_confirmation" in out.reasons


def test_new_version_old_gone_gives_none():
    res = resolve(_registry(V2), _terms(), "s", "c", D27)
    assert res.needs_confirmation
    assert res.profile is None


def test_never_confirmed_gives_none_and_confirmation():
    res = resolve(_registry(V1_UNCONFIRMED), UserTerms(), "s", "c", D26)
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
    terms = _terms()
    res = resolve(_registry(v), terms, "s", "c", D26)
    assert res.needs_confirmation
    assert res.profile is not None


def test_override_counts_as_confirmed_and_replaces_value():
    v = _profile(
        1, "2026-01-01", None, [_comp("purchase_markup", 0.02, confirmed=False)]
    )
    terms = _terms(overrides=(("purchase_markup", 0.005),))
    res = resolve(_registry(v), terms, "s", "c", D26)
    assert not res.needs_confirmation
    comp = res.profile.components[0]
    assert comp.value == 0.005
    assert comp.confirmed


def test_override_vat_basis_replaces_the_catalogue_flag():
    v = _profile(1, "2026-01-01", None, [_comp("purchase_markup", 0.02)])
    for flag in (True, False):
        terms = UserTerms(
            profile_overrides=(
                ProfileOverrides(
                    1,
                    date(2026, 1, 1),
                    (("purchase_markup", 0.005),),
                    (("purchase_markup", flag),),
                ),
            ),
            confirmations=(ProfileConfirmation(1, date(2026, 1, 1)),),
        )
        res = resolve(_registry(v), terms, "s", "c", D26)
        assert res.profile.components[0].incl_vat is flag


def test_override_without_a_vat_choice_keeps_the_catalogue_flag():
    comp = _comp("purchase_markup", 0.02)
    comp["incl_vat"] = False
    v = _profile(1, "2026-01-01", None, [comp])
    terms = _terms(overrides=(("purchase_markup", 0.005),))
    res = resolve(_registry(v), terms, "s", "c", D26)
    assert res.profile.components[0].incl_vat is False


def test_vat_basis_round_trips_and_stays_off_the_dict_when_unset():
    plain = ProfileOverrides(1, date(2026, 1, 1), (("fixed_monthly", 5.0),))
    assert "incl_vat" not in plain.to_dict()
    chosen = ProfileOverrides(
        1, date(2026, 1, 1), (("fixed_monthly", 5.0),), (("fixed_monthly", False),)
    )
    assert ProfileOverrides.from_dict(chosen.to_dict()) == chosen
    assert ProfileOverrides.from_dict(plain.to_dict()) == plain
    with pytest.raises(ValueError, match="unknown kind"):
        ProfileOverrides.from_dict({**chosen.to_dict(), "incl_vat": {"x": True}})
    with pytest.raises(ValueError, match="true or false"):
        ProfileOverrides.from_dict(
            {**chosen.to_dict(), "incl_vat": {"fixed_monthly": "yes"}}
        )


def test_with_overrides_drops_vat_flags_of_kinds_without_a_value():
    v = _profile(1, "2026-01-01", None, [_comp("purchase_markup", 0.02)])
    prof = _registry(v).profiles[0]
    terms = UserTerms().with_overrides(
        prof,
        (("purchase_markup", 0.01),),
        (("purchase_markup", True), ("fixed_monthly", False)),
    )
    assert dict(terms.incl_vat_for(prof)) == {"purchase_markup": True}


def test_next_profile_terms_are_confirmed_only_from_its_valid_from():
    reg = _registry(V1, V2)
    both = UserTerms(
        profile_overrides=(ProfileOverrides(2, START27, (("purchase_markup", 0.03),)),),
        confirmations=(
            ProfileConfirmation(1, START26, frozenset(), frozenset()),
            ProfileConfirmation(2, START27, frozenset(), frozenset()),
        ),
    )
    last_2026 = resolve(reg, both, "s", "c", date(2026, 12, 31))
    assert last_2026.profile.version == 1
    first_2027 = resolve(reg, both, "s", "c", START27)
    assert not first_2027.needs_confirmation
    assert first_2027.profile.version == 2
    assert first_2027.profile.components[0].value == 0.03
    # A 2026 confirmation does not cover the 2027 profile.
    only_2026 = resolve(reg, _terms(), "s", "c", START27)
    assert only_2026.needs_confirmation


def test_vat_basis_applies_only_to_its_own_profile():
    reg = _registry(V1, V2)
    terms = UserTerms(
        profile_overrides=(
            ProfileOverrides(
                2,
                START27,
                (("purchase_markup", 0.03),),
                (("purchase_markup", False),),
            ),
            ProfileOverrides(
                1,
                START26,
                (("purchase_markup", 0.03),),
            ),
        ),
        confirmations=(
            ProfileConfirmation(1, START26),
            ProfileConfirmation(2, START27),
        ),
    )
    assert dict(terms.incl_vat_for(reg.profiles[0])) == {}
    assert dict(terms.incl_vat_for(reg.profiles[1])) == {"purchase_markup": False}
    v1 = resolve(reg, terms, "s", "c", D26).profile.components[0]
    v2 = resolve(reg, terms, "s", "c", D27).profile.components[0]
    assert v1.incl_vat is True  # catalogue flag of V1 kept
    assert v2.incl_vat is False


def test_round_trip():
    terms = UserTerms(
        profile_overrides=(
            ProfileOverrides(3, date(2026, 1, 1), (("purchase_markup", -0.01),)),
        ),
        slim_terugleveren=True,
        smart_battery_bonus=True,
        yearly_volume_kwh=3200.0,
        confirmations=(
            ProfileConfirmation(3, date(2026, 1, 1), frozenset(), frozenset({"slim"})),
            ProfileConfirmation(
                3, date(2027, 1, 1), frozenset({"fixed_monthly"}), frozenset({"bat"})
            ),
        ),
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
        {"confirmations": "x"},
        {"confirmations": ["x"]},
        {"confirmations": [{"version": True, "valid_from": "2026-01-01"}]},
        {"confirmations": [{"version": 1, "valid_from": "nope"}]},
        {
            "confirmations": [
                {"version": 1, "valid_from": "2026-01-01", "components": "x"}
            ]
        },
        {
            "confirmations": [
                {"version": 1, "valid_from": "2026-01-01", "components": ["zz"]}
            ]
        },
        {"confirmed_conditions": "slim", "confirmed_profile_version": 1},
        {"confirmed_conditions": [1], "confirmed_profile_version": 1},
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


def _announced_2027():
    return announced_2027_rules()


def test_uncertain_terms_lists_unconfirmed_rule_values_by_name():
    # #3390: the bundled 2027 values are confirmed; a synthetic announced set
    # keeps covering the unconfirmed rule values.
    names = uncertain_terms(None, _announced_2027(), local_date=date(2027, 3, 1))
    assert names == ("energy_tax_eur_kwh", "tax_reduction_eur_year")
    assert uncertain_terms(None, local_date=date(2027, 3, 1)) == ()
    # 2026: energy tax and the tax reduction (519.80, #826) are confirmed
    assert uncertain_terms(None, local_date=date(2026, 3, 1)) == ()
    assert uncertain_terms(None) == ()


def test_uncertain_terms_adds_unconfirmed_profile_kinds():
    v = _profile(
        1, "2026-01-01", None, [_comp("purchase_markup", 0.02, confirmed=False)]
    )
    terms = _terms()
    res = resolve(_registry(v), terms, "s", "c", D27)
    assert uncertain_terms(res, _announced_2027(), local_date=D27) == (
        "energy_tax_eur_kwh",
        "purchase_markup",
        "tax_reduction_eur_year",
    )


def _status_profile():
    missing = _comp("feed_in_markup", None, confirmed=False)
    missing["status"] = "missing"
    return _profile(
        1,
        "2026-01-01",
        None,
        [
            _comp("purchase_markup", 0.02),
            _comp("fixed_monthly", 5.0, confirmed=False),
            missing,
            _comp("feed_in_bonus", 0.01, condition="slim"),
        ],
    )


def _rows(terms):
    prof = _registry(_status_profile()).profiles[0]
    out = field_status(prof, terms)
    return {r["kind"]: (r["status"], r["source"]) for r in out["fields"]}


def test_field_status_reports_each_state_without_amounts():
    rows = _rows(_terms())
    assert rows == {
        "purchase_markup": ("confirmed", "catalogue"),
        "fixed_monthly": ("unconfirmed", "catalogue"),
        "feed_in_markup": ("missing", "catalogue"),
        "feed_in_bonus": ("unconfirmed", "catalogue"),
    }
    out = field_status(_registry(_status_profile()).profiles[0], _terms())
    assert out["profile_confirmed"] is True and out["version"] == 1
    assert all(set(r) == {"kind", "status", "source", "reason"} for r in out["fields"])


def test_field_status_override_confirms_only_its_own_field():
    rows = _rows(_terms(overrides=(("fixed_monthly", 4.0),)))
    assert rows["fixed_monthly"] == ("confirmed", "override")
    assert rows["feed_in_markup"] == ("missing", "catalogue")
    assert rows["feed_in_bonus"] == ("unconfirmed", "catalogue")


def test_field_status_confirmed_condition_confirms_the_bonus():
    rows = _rows(_terms(conditions={"slim"}))
    assert rows["feed_in_bonus"] == ("confirmed", "catalogue")


def test_field_status_user_confirmed_component_is_confirmed():
    rows = _rows(_terms(components={"fixed_monthly"}))
    assert rows["fixed_monthly"] == ("confirmed", "user")
    assert _reasons(_terms(components={"fixed_monthly"}))["fixed_monthly"] == (
        "user_confirmed"
    )
    # only the confirmed kind changes; the others keep their status
    assert rows["feed_in_markup"] == ("missing", "catalogue")
    assert rows["feed_in_bonus"] == ("unconfirmed", "catalogue")
    assert rows["purchase_markup"] == ("confirmed", "catalogue")


def test_field_status_unconfirmed_component_stays_unconfirmed_without_it():
    rows = _rows(_terms(components={"purchase_markup"}))
    assert rows["fixed_monthly"] == ("unconfirmed", "catalogue")


def test_field_status_confirmed_component_still_needs_its_bonus_condition():
    rows = _rows(_terms(components={"feed_in_bonus"}))
    assert rows["feed_in_bonus"] == ("unconfirmed", "catalogue")


def _reasons(terms):
    prof = _registry(_status_profile()).profiles[0]
    return {r["kind"]: r["reason"] for r in field_status(prof, terms)["fields"]}


def test_field_status_reason_tells_why_each_row_has_its_status():
    assert _reasons(_terms()) == {
        "purchase_markup": "catalogue_confirmed",
        "fixed_monthly": "value_not_confirmed",
        "feed_in_markup": "missing_value",
        "feed_in_bonus": "condition_not_confirmed",
    }
    reasons = _reasons(_terms(overrides=(("fixed_monthly", 4.0),), conditions={"slim"}))
    assert reasons["fixed_monthly"] == "override"
    assert reasons["feed_in_bonus"] == "catalogue_confirmed"


def test_field_status_confirmed_bonus_with_unconfirmed_condition_is_unconfirmed():
    # Zonneplan-style: the catalogue value is confirmed, the user condition is not.
    terms = _terms()
    assert _rows(terms)["feed_in_bonus"] == ("unconfirmed", "catalogue")
    assert _reasons(terms)["feed_in_bonus"] == "condition_not_confirmed"
    confirmed = _terms(conditions={"slim"})
    assert _rows(confirmed)["feed_in_bonus"] == ("confirmed", "catalogue")


def test_field_status_without_profile_is_none():
    assert field_status(None, UserTerms()) is None


def test_override_replaces_only_its_field_and_keeps_others_unconfirmed():
    reg = _registry(_status_profile())
    terms = _terms(overrides=(("fixed_monthly", 4.0),))
    res = resolve(reg, terms, "s", "c", D26)
    by_kind = {c.kind: c for c in res.profile.components}
    assert by_kind["fixed_monthly"].value == 4.0 and by_kind["fixed_monthly"].confirmed
    assert by_kind["purchase_markup"].value == 0.02
    assert not by_kind["feed_in_markup"].confirmed
    assert by_kind["feed_in_markup"].value is None  # a gap stays a gap, not 0


def test_bundled_frank_2027_has_no_unconfirmed_kinds():
    from datetime import date

    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        unconfirmed_kinds,
    )

    profile = profile_at(load_bundled(), "frank-energie", "dynamic", date(2027, 6, 1))
    # #4698: the unconfirmed bonus is listed; nothing decision-relevant is.
    assert unconfirmed_kinds(profile) == ("feed_in_bonus",)
    assert unconfirmed_kinds(profile, decision_relevant=True) == ()


def test_decision_relevant_kinds_come_from_the_registry_kinds():
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        DECISION_RELEVANT_KINDS,
        NON_BLOCKING_KINDS,
        is_decision_relevant,
    )

    assert {"purchase_markup", "feed_in_markup", "feed_in_fee_per_kwh"} == (
        DECISION_RELEVANT_KINDS
    )
    assert not DECISION_RELEVANT_KINDS & NON_BLOCKING_KINDS
    assert is_decision_relevant("never_heard_of_it")
    assert not is_decision_relevant("fixed_monthly")


@pytest.mark.parametrize(
    ("kind", "blocks"),
    [
        ("purchase_markup", True),
        ("feed_in_markup", True),
        ("fixed_monthly", False),
        ("feed_in_bonus", False),
    ],
)
def test_unconfirmed_kind_blocks_only_when_decision_relevant(kind, blocks):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs import TariffOptions
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        is_decision_relevant,
        unconfirmed_kinds,
    )

    reg = _registry(
        _profile(1, "2026-01-01", None, [_comp(kind, 0.02, confirmed=False)])
    )
    assert unconfirmed_kinds(reg.profiles[0]) == (kind,)
    assert is_decision_relevant(kind) is blocks
    tz = ZoneInfo("Europe/Amsterdam")
    starts = [datetime(2026, 6, 1, 12, 0, tzinfo=tz)]
    # own energy tax: a statutory gap must not mask or fake the block
    opts = TariffOptions(rules_from=START26, energy_tax_table=((START26, 0.1),))
    reason = f"unconfirmed_supplier_profile:{kind}"

    def verdict(terms):
        res = resolve(reg, terms, "s", "c", D26)
        out = assess_tariffs(
            opts, res, D26, supplier_configured=True, starts=starts, tz=tz
        )
        gate = build_tariff_gate(
            starts,
            tz,
            {},
            out.reasons,
            [not out.confirmed],
            False,
            None,
            out.confirmed,
        )
        return out, gate

    out, gate = verdict(_terms())
    if blocks:
        assert not out.confirmed and out.reasons == (reason,)
        assert out.notices == ()
        assert gate.tariff_status != "confirmed" and gate.blocked_steps == 1
    else:
        # never blocks: only a notice, the gate stays confirmed
        assert out.confirmed and out.reasons == () and out.notices == (reason,)
        assert gate.tariff_status == "confirmed" and gate.blocked_steps == 0
    # the user confirming the kind lifts the block and the notice
    out, gate = verdict(_terms(components={kind}))
    assert out.confirmed and out.reasons == () and out.notices == ()
    assert gate.tariff_status == "confirmed" and gate.blocked_steps == 0


def test_gate_first_blocked_date_partial_global_and_none():
    from datetime import date, datetime, timedelta
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.gate import (
        build_tariff_gate,
    )

    tz = ZoneInfo("Europe/Amsterdam")
    # 23:00 UTC on 31 Dec is already 00:00 local on 1 Jan 2027
    first = datetime(2026, 12, 31, 22, 0, tzinfo=ZoneInfo("UTC"))
    starts = [first + timedelta(minutes=15 * i) for i in range(12)]

    def gate(blocked, global_block):
        return build_tariff_gate(starts, tz, {}, ["r"], blocked, global_block, 4, False)

    partial = gate([i >= 6 for i in range(12)], False)
    assert partial.first_blocked_date == date(2027, 1, 1)
    assert partial.blocked_steps == 6
    assert partial.safe_behaviour == "truncate_horizon"
    glob = build_tariff_gate(starts, tz, {}, ["r"], [False] * 12, True, None, False)
    assert glob.first_blocked_date == date(2026, 12, 31)
    assert glob.blocked_steps == 12
    assert glob.safe_behaviour == "block_arbitrage"
    none = build_tariff_gate(starts, tz, {}, [], [False] * 12, False, None, True)
    assert none.first_blocked_date is None
    assert none.blocked_steps == 0 and none.safe_behaviour == "none"


def _gate(comps, terms=None, version=1, valid_from="2026-01-01"):
    v = _profile(version, valid_from, None, comps)
    return resolve(_registry(v), terms or _terms(), "s", "c", D27)


def test_non_blocking_gap_keeps_notice_but_does_not_block_gate():
    res = _gate(
        [_comp("purchase_markup", 0.02), _comp("fixed_monthly", 0.01, None, False)]
    )
    assert res.needs_confirmation
    assert res.reasons == ("component fixed_monthly is unconfirmed",)
    assert res.blocks_gate is False
    assert not res.gate_blocking


def test_decision_relevant_gap_blocks_gate():
    for kind in ("purchase_markup", "feed_in_fee_per_kwh", "feed_in_markup"):
        res = _gate([_comp(kind, 0.02, None, False)])
        assert res.gate_blocking
        assert res.reasons == (f"component {kind} is unconfirmed",)


def test_mixed_gap_blocks_and_lists_all_reasons():
    res = _gate(
        [
            _comp("fixed_monthly", 0.01, None, False),
            _comp("purchase_markup", 0.02, None, False),
        ]
    )
    assert res.gate_blocking
    assert res.needs_confirmation
    assert len(res.reasons) == 2


def test_unconfirmed_profile_blocks_with_and_without_fallback():
    reg = _registry(V1, V2)
    old = resolve(reg, _terms(), "s", "c", D27)
    assert old.profile is not None and old.pending is not None
    assert old.gate_blocking
    none = resolve(_registry(V2), UserTerms(), "s", "c", D27)
    assert none.profile is None and none.gate_blocking


def test_hand_built_resolution_without_flag_keeps_old_behaviour():
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    assert Resolution(None, True, ("x",)).gate_blocking
    assert not Resolution(None, False, ()).gate_blocking


# --- catalogue confirmation of a profile (#3434) ---


def _bare(comps, version=2, start="2027-01-01"):
    reg = _registry(_profile(version, start, None, comps))
    return reg, reg.profiles[0]


def test_catalogue_confirms_profile_when_every_blocking_kind_is_confirmed():
    reg, prof = _bare([_comp("purchase_markup", 0.02), _comp("feed_in_markup", 0.01)])
    assert catalogue_confirms_profile(prof)
    assert UserTerms().is_confirmed(prof)
    assert field_status(prof, UserTerms())["profile_confirmed"] is True
    res = resolve(reg, UserTerms(), "s", "c", D27)
    assert res.blocks_gate is False and res.profile.version == 2


def test_non_blocking_kinds_do_not_affect_catalogue_confirmation():
    comps = [
        _comp("purchase_markup", 0.02),
        _comp("fixed_monthly", 4.0, confirmed=False),
        _comp("feed_in_bonus", 0.01, condition="slim"),
    ]
    reg, prof = _bare(comps)
    assert catalogue_confirms_profile(prof)
    res = resolve(reg, UserTerms(), "s", "c", D27)
    assert res.blocks_gate is False


def test_blocking_kind_with_unconfirmed_value_still_blocks():
    comps = [
        _comp("purchase_markup", 0.02),
        _comp("feed_in_markup", 0.01, confirmed=False),
    ]
    reg, prof = _bare(comps)
    assert not catalogue_confirms_profile(prof)
    assert resolve(reg, UserTerms(), "s", "c", D27).blocks_gate is True


def test_blocking_kind_without_value_still_blocks():
    missing = _comp("purchase_markup", None, confirmed=False)
    missing["status"] = "missing"
    reg, prof = _bare([missing])
    assert not catalogue_confirms_profile(prof)
    assert resolve(reg, UserTerms(), "s", "c", D27).blocks_gate is True


def test_profile_without_decision_relevant_kind_is_not_catalogue_confirmed():
    _reg, prof = _bare([_comp("fixed_monthly", 4.0)])
    assert not catalogue_confirms_profile(prof)
    assert not catalogue_confirms_profile(None)


def test_unconfirmed_purchase_markup_blocks_even_next_to_confirmed_feed_in():
    comps = [
        _comp("purchase_markup", 0.02, confirmed=False),
        _comp("feed_in_markup", 0.01),
    ]
    reg, prof = _bare(comps)
    assert not catalogue_confirms_profile(prof)
    res = resolve(reg, UserTerms(), "s", "c", D27)
    assert res.blocks_gate is True and res.needs_confirmation


def test_user_confirmation_still_confirms_an_unconfirmed_profile():
    reg, prof = _bare([_comp("purchase_markup", 0.02, confirmed=False)])
    terms = _terms(2, START27, components={"purchase_markup"})
    assert terms.is_confirmed(prof)
    assert resolve(reg, terms, "s", "c", D27).blocks_gate is False
