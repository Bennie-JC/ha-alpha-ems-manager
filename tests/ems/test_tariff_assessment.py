"""assess_tariffs: one pure decision on whether the tariffs are confirmed."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffOptions,
    assess_tariffs,
    assess_tariffs_by_step,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    ANNOUNCED,
    CONFIRMED,
    DUTCH_RULES,
    MISSING,
    RuleValue,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution
from tests.announced_rules import ANNOUNCED_RULES

D26 = date(2026, 6, 1)
D27 = date(2027, 3, 1)
OPTS = TariffOptions(rules_from=date(2027, 1, 1))
# A user tax keeps the 2027 dates of these price-equality tests out of the way.
OPTS_TAX = replace(OPTS, energy_tax_eur_kwh=0.12)


def _comp(kind: str, confirmed: bool) -> Component:
    return Component(
        kind=kind,
        value=0.01,
        unit="eur_kwh",
        incl_vat=False,
        condition=None,
        confirmed=confirmed,
        note=None,
    )


def _resolution(*comps: Component) -> Resolution:
    profile = Profile(
        supplier_id="s",
        contract_id="c",
        valid_from=date(2026, 1, 1),
        valid_to=None,
        version=1,
        source=Source("https://example.test", date(2026, 1, 1), None),
        resolution="quarter",
        battery_double_tax="unknown",
        components=comps,
    )
    return Resolution(profile, False, ())


def test_confirmed_happy_path() -> None:
    res = _resolution(_comp("purchase_markup", True))
    out = assess_tariffs(
        OPTS, res, D26, import_prices=[0.3, 0.4], export_prices=[0.1, 0.2]
    )
    assert out.confirmed is True
    assert out.reasons == ()


def test_no_supplier_resolution_is_not_a_reason() -> None:
    assert assess_tariffs(OPTS, None, D26).confirmed is True


def test_unconfirmed_supplier_profile_names_the_kinds() -> None:
    res = _resolution(_comp("purchase_markup", False), _comp("feed_in_fee", True))
    out = assess_tariffs(OPTS, res, D26)
    assert not out.confirmed
    assert out.reasons == ("unconfirmed_supplier_profile:purchase_markup",)


def test_confirmed_2027_energy_tax_is_not_missing() -> None:
    # #3390: the bundled 2027 tax is confirmed, so it is no reason on its own.
    out = assess_tariffs(OPTS, None, D27)
    assert out.confirmed
    assert out.reasons == ()


def test_missing_energy_tax_for_the_year_of_the_date() -> None:
    out = assess_tariffs(OPTS, None, D27, ANNOUNCED_RULES)
    assert not out.confirmed
    assert out.reasons == ("missing_energy_tax",)


def test_missing_vat_unconfirmed_or_without_value() -> None:
    for vat in (
        RuleValue(0.21, ANNOUNCED, "x"),
        RuleValue(0.21, MISSING, "x"),
        RuleValue(None, CONFIRMED, "x"),
    ):
        rules = replace(DUTCH_RULES, vat=vat)
        out = assess_tariffs(OPTS, None, D26, rule_set=rules)
        assert not out.confirmed
        assert out.reasons == ("missing_vat",)


def test_no_tariff_options() -> None:
    out = assess_tariffs(None, None, D26)
    assert not out.confirmed
    assert out.reasons == ("no_tariff_options",)


_AFTER = [datetime(2027, 1, 1, tzinfo=UTC), datetime(2027, 1, 1, 0, 15, tzinfo=UTC)]


def test_import_equals_export_only_when_the_whole_series_is_equal() -> None:
    out = assess_tariffs(
        OPTS_TAX,
        None,
        D26,
        import_prices=[0.2, 0.3],
        export_prices=[0.2, 0.3],
        starts=_AFTER,
        tz=UTC,
    )
    assert out.reasons == ("import_equals_export",)
    mixed = assess_tariffs(
        OPTS_TAX,
        None,
        D26,
        import_prices=[0.2, 0.3],
        export_prices=[0.2, 0.1],
        starts=_AFTER,
        tz=UTC,
    )
    assert mixed.confirmed
    assert assess_tariffs(
        OPTS_TAX, None, D26, import_prices=[], export_prices=[]
    ).confirmed


def test_equal_prices_are_fine_during_net_metering_without_starts() -> None:
    out = assess_tariffs(
        OPTS, None, D26, import_prices=[0.2, 0.3], export_prices=[0.2, 0.3]
    )
    assert out.confirmed


@pytest.mark.parametrize(
    ("starts", "reasons"),
    [
        ([datetime(2026, 12, 31, 22, 0, tzinfo=UTC)] * 2, ()),
        ([datetime(2027, 1, 1, 0, 0, tzinfo=UTC)] * 2, ("import_equals_export",)),
        (
            [
                datetime(2026, 12, 31, 23, 45, tzinfo=UTC),
                datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
            ],
            ("import_equals_export",),
        ),
    ],
    ids=["before", "after", "mixed"],
)
def test_import_equals_export_uses_the_local_date_of_each_step(starts, reasons) -> None:
    out = assess_tariffs(
        OPTS_TAX,
        None,
        D26,
        import_prices=[0.2, 0.3],
        export_prices=[0.2, 0.3],
        starts=starts,
        tz=UTC,
    )
    assert out.reasons == reasons


def test_mixed_window_differing_after_netting_is_confirmed() -> None:
    starts = [
        datetime(2026, 12, 31, 23, 45, tzinfo=UTC),
        datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
    ]
    out = assess_tariffs(
        OPTS_TAX,
        None,
        D26,
        import_prices=[0.2, 0.3],
        export_prices=[0.2, 0.1],
        starts=starts,
        tz=UTC,
    )
    assert out.confirmed


def test_reasons_are_sorted_deduplicated_and_deterministic() -> None:
    res = _resolution(
        _comp("purchase_markup", False),
        _comp("purchase_markup", False),
        _comp("feed_in_fee", False),
    )
    args = (None, res, D27, ANNOUNCED_RULES)
    kw = {"import_prices": [0.2], "export_prices": [0.2]}
    first = assess_tariffs(*args, **kw)
    assert first == assess_tariffs(*args, **kw)
    assert list(first.reasons) == sorted(set(first.reasons))
    assert first.reasons == (
        "import_equals_export",
        "missing_energy_tax",
        "no_tariff_options",
        "unconfirmed_supplier_profile:feed_in_fee",
        "unconfirmed_supplier_profile:purchase_markup",
    )


@pytest.mark.parametrize("reason", ["0.0", "0.09"])
def test_reasons_carry_no_amounts(reason: str) -> None:
    res = _resolution(_comp("purchase_markup", False))
    assert all(reason not in r for r in assess_tariffs(OPTS, res, D27).reasons)


def test_configured_supplier_without_profile_is_unconfirmed() -> None:
    unresolved = Resolution(None, False, ("no profile valid on this date",))
    for res in (None, unresolved):
        out = assess_tariffs(OPTS, res, D26, supplier_configured=True)
        assert out.confirmed is False
        assert out.reasons == ("unconfirmed_supplier_profile",)


def test_no_supplier_configured_leaves_the_assessment_unchanged() -> None:
    unresolved = Resolution(None, False, ())
    assert assess_tariffs(OPTS, unresolved, D26, supplier_configured=False).confirmed
    assert assess_tariffs(OPTS, None, D26).reasons == ()


def test_configured_supplier_with_confirmed_profile_stays_confirmed() -> None:
    res = _resolution(_comp("purchase_markup", True))
    out = assess_tariffs(OPTS, res, D26, supplier_configured=True)
    assert out.confirmed is True
    assert out.reasons == ()


def _starts(*days: date) -> list[datetime]:
    return [datetime(d.year, d.month, d.day, 12, tzinfo=UTC) for d in days]


_CROSS = _starts(date(2026, 12, 31), date(2027, 1, 1))


def test_window_crossing_into_announced_year_is_assessed_on_every_date() -> None:
    out = assess_tariffs(OPTS, None, date(2026, 12, 31), ANNOUNCED_RULES, starts=_CROSS)
    assert out.reasons == ("missing_energy_tax",)


def test_window_fully_in_confirmed_year_stays_confirmed() -> None:
    starts = _starts(date(2026, 6, 1), date(2026, 12, 31))
    assert assess_tariffs(OPTS, None, date(2026, 6, 1), starts=starts).confirmed


def test_user_tax_value_clears_missing_energy_tax() -> None:
    opts = replace(OPTS, energy_tax_eur_kwh=0.12)
    out = assess_tariffs(opts, None, date(2026, 12, 31), starts=_CROSS)
    assert out.confirmed


def test_user_tax_table_only_covers_dates_from_its_first_row() -> None:
    covered = replace(OPTS, energy_tax_table=((date(2026, 1, 1), 0.1),))
    assert assess_tariffs(covered, None, D26, starts=_CROSS).confirmed
    late = replace(OPTS, energy_tax_table=((date(2027, 1, 2), 0.1),))
    out = assess_tariffs(late, None, D26, ANNOUNCED_RULES, starts=_CROSS)
    assert out.reasons == ("missing_energy_tax",)
    boundary = replace(OPTS, energy_tax_table=((date(2027, 1, 1), 0.1),))
    assert assess_tariffs(boundary, None, D26, starts=_CROSS).confirmed


def test_user_tax_does_not_change_missing_vat() -> None:
    opts = replace(OPTS, energy_tax_eur_kwh=0.12)
    rules = replace(DUTCH_RULES, vat=RuleValue(0.21, ANNOUNCED, "x"))
    out = assess_tariffs(opts, None, date(2026, 12, 31), rule_set=rules, starts=_CROSS)
    assert out.reasons == ("missing_vat",)


# -- per-quarter profile reasons (resolutions of the whole window) ----------

_OK = _resolution(_comp("purchase_markup", True))
_NONE = Resolution(None, False, ("no profile valid on this date",))
_NEEDS = Resolution(_OK.profile, True, ("profile version 2 is not confirmed",))
_WIN = _starts(date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2))
_TAXED = replace(OPTS, energy_tax_eur_kwh=0.12)


def test_window_assessment_ignores_per_quarter_profile_problems() -> None:
    # Missing / unconfirmed profiles of single quarters never set a window-wide
    # reason: the by-step path blocks exactly those quarters (below).
    opts = replace(_TAXED, unresolved_profile_dates=(date(2027, 1, 2),))
    out = assess_tariffs(
        opts, _OK, date(2026, 12, 31), starts=_WIN, supplier_configured=True
    )
    assert out.confirmed
    assert out.reasons == ()


def test_profile_ending_mid_window_blocks_only_the_later_quarters() -> None:
    out = assess_tariffs_by_step(
        _TAXED, [_OK, _NONE, _NONE], _WIN, AMS, supplier_configured=True
    )
    assert out.blocked == (False, True, True)
    assert out.global_reasons == ()
    assert not out.confirmed


def test_unconfirmed_profile_quarters_block_only_those_quarters() -> None:
    out = assess_tariffs_by_step(
        _TAXED, [_OK, _NEEDS, _NEEDS], _WIN, AMS, supplier_configured=True
    )
    assert out.blocked == (False, True, True)
    assert out.global_reasons == ()
    assert out.reasons == ("profile_needs_confirmation",)


def test_missing_profiles_without_supplier_block_only_from_netting_end() -> None:
    out = assess_tariffs_by_step(
        _TAXED, [_NONE] * 3, _WIN, AMS, supplier_configured=False
    )
    assert set(out.reasons) <= {"no_supplier_profile"}
    for start, blocked in zip(_WIN, out.blocked, strict=True):
        assert blocked is (start.astimezone(AMS).date() >= DUTCH_RULES.netting_ends)


def test_bundled_frank_2027_notice_names_only_the_unconfirmed_feed_in_bonus() -> None:
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_bundled,
        profile_at,
    )

    profile = profile_at(load_bundled(), "frank-energie", "dynamic", D27)
    out = assess_tariffs(OPTS_TAX, Resolution(profile, False, ()), D27)
    # fixed_monthly is confirmed (#3397); since #4698/#4700 the profile carries an
    # unconfirmed, non-blocking feed_in_bonus, which is the one notice left.
    assert out.confirmed
    assert out.reasons == ()
    assert out.notices == ("unconfirmed_supplier_profile:feed_in_bonus",)


_BLOCKING = ["purchase_markup", "feed_in_markup", "feed_in_fee_per_kwh", "mystery_kind"]
_NON_BLOCKING = ["fixed_monthly", "feed_in_fee_fixed_month", "feed_in_bonus"]


@pytest.mark.parametrize("kind", _NON_BLOCKING)
def test_unconfirmed_non_decision_kind_only_raises_a_notice(kind: str) -> None:
    res = _resolution(_comp("purchase_markup", True), _comp(kind, False))
    out = assess_tariffs(OPTS_TAX, res, D26)
    assert out.confirmed is True
    assert out.reasons == ()
    assert out.notices == (f"unconfirmed_supplier_profile:{kind}",)


@pytest.mark.parametrize("kind", _BLOCKING)
def test_unconfirmed_decision_kind_and_unknown_kind_block(kind: str) -> None:
    res = _resolution(_comp(kind, False), _comp("fixed_monthly", False))
    out = assess_tariffs(OPTS_TAX, res, D26)
    assert out.confirmed is False
    assert out.reasons == (f"unconfirmed_supplier_profile:{kind}",)
    assert out.notices == ("unconfirmed_supplier_profile:fixed_monthly",)


def test_unconfirmed_statutory_vat_still_blocks_with_only_notices() -> None:
    unconfirmed_vat = replace(DUTCH_RULES, vat=RuleValue(None, MISSING, ""))
    res = _resolution(_comp("fixed_monthly", False))
    out = assess_tariffs(OPTS_TAX, res, D26, rule_set=unconfirmed_vat)
    assert out.confirmed is False
    assert "missing_vat" in out.reasons
    assert out.notices == ("unconfirmed_supplier_profile:fixed_monthly",)


# --- assess_tariffs_by_step: one verdict per quarter ---

AMS = ZoneInfo("Europe/Amsterdam")
_EDGE = [
    datetime(2026, 12, 31, 22, 45, tzinfo=UTC),  # 23:45 local, 2026
    datetime(2026, 12, 31, 23, 0, tzinfo=UTC),  # 00:00 local, 2027
    datetime(2026, 12, 31, 23, 15, tzinfo=UTC),
]


def _by_step(resolutions, **kwargs):
    kwargs.setdefault("options", OPTS_TAX)
    kwargs.setdefault("supplier_configured", True)
    return assess_tariffs_by_step(
        resolutions=resolutions, starts=_EDGE, tz=AMS, **kwargs
    )


def test_by_step_profile_ending_at_the_boundary_blocks_only_later_quarters():
    ok = _resolution(_comp("purchase_markup", True))
    gone = Resolution(None, False, ())
    out = _by_step([ok, gone, gone])
    assert out.blocked == (False, True, True)
    assert out.step_reasons == ((), ("no_profile_for_date",), ("no_profile_for_date",))
    assert out.global_reasons == ()
    assert not out.confirmed


def test_by_step_unconfirmed_component_of_the_later_profile_blocks_its_quarters():
    ok = _resolution(_comp("purchase_markup", True))
    bad = _resolution(_comp("purchase_markup", False))
    out = _by_step([ok, bad, bad])
    assert out.blocked == (False, True, True)
    assert out.step_reasons[1] == ("unconfirmed_supplier_profile:purchase_markup",)


def test_by_step_missing_energy_tax_is_per_step():
    ok = _resolution(_comp("purchase_markup", True))
    out = _by_step([ok, ok, ok], options=OPTS, rule_set=ANNOUNCED_RULES)
    # 2026 is covered by the rules, the announced 2027 tax needs the user.
    assert out.blocked == (False, True, True)
    assert out.step_reasons[1] == ("missing_energy_tax",)


def test_by_step_without_a_supplier_only_post_netting_quarters_block():
    none = Resolution(None, False, ())
    out = _by_step([none] * 3, supplier_configured=False)
    assert out.blocked == (False, True, True)
    assert out.step_reasons[0] == ()
    assert out.step_reasons[1] == ("no_supplier_profile",)


def test_by_step_global_reasons_make_the_window_unconfirmed():
    ok = _resolution(_comp("purchase_markup", True))
    out = _by_step([ok] * 3, options=None)
    assert out.global_reasons == ("no_tariff_options",)
    assert not out.confirmed
    vat = replace(DUTCH_RULES, vat=RuleValue(0.21, MISSING, "x"))
    assert _by_step([ok] * 3, rule_set=vat).global_reasons == ("missing_vat",)
    equal = _by_step([ok] * 3, import_prices=[0.3] * 3, export_prices=[0.3] * 3)
    assert equal.global_reasons == ("import_equals_export",)
    assert equal.reasons == ("import_equals_export",)
    assert equal.blocked == (False, False, False)


def test_by_step_rejects_misaligned_input():
    with pytest.raises(ValueError, match="same length"):
        _by_step([_resolution(_comp("purchase_markup", True))])


def test_by_step_unconfirmed_new_version_blocks_its_quarters():
    ok = _resolution(_comp("purchase_markup", True))
    needs = Resolution(ok.profile, True, ("profile version 2 is not confirmed",))
    out = _by_step([ok, needs, needs])
    assert out.blocked == (False, True, True)
    assert out.step_reasons[1] == ("profile_needs_confirmation",)
    assert out.reasons == ("profile_needs_confirmation",)
    assert not out.confirmed


def test_by_step_pending_profile_is_not_a_missing_profile():
    ok = _resolution(_comp("purchase_markup", True))
    bad = _resolution(_comp("purchase_markup", False))
    pending = Resolution(None, True, ("not confirmed",), bad.profile)
    out = _by_step([ok, pending, pending])
    assert out.blocked == (False, True, True)
    assert out.step_reasons[1] == (
        "profile_needs_confirmation",
        "unconfirmed_supplier_profile:purchase_markup",
    )
    assert "no_profile_for_date" not in out.reasons


def test_by_step_truly_missing_profile_keeps_no_profile_for_date():
    out = _by_step([Resolution(None, False, ())] * 3)
    assert all("no_profile_for_date" in r for r in out.step_reasons)


# --- unresolved_profile_dates: step-level, never a fallback to 2026 ---


def _cross_new_year(resolutions, options):
    # 23:45 local on 2026-12-31, then two quarters of 2027-01-01.
    return assess_tariffs_by_step(
        options, resolutions, _EDGE, AMS, supplier_configured=True
    )


def test_frank_like_2027_profile_missing_blocks_only_the_2027_quarters() -> None:
    ok = _resolution(_comp("purchase_markup", True))
    opts = replace(OPTS_TAX, unresolved_profile_dates=(date(2027, 1, 1),))
    out = _cross_new_year([ok, _NONE, _NONE], opts)
    assert out.blocked == (False, True, True)
    window = assess_tariffs(
        opts, ok, date(2026, 12, 31), starts=_EDGE, tz=AMS, supplier_configured=True
    )
    assert window.confirmed  # no window-wide reason: tariff_global_block stays False
    assert out.global_reasons == ()


def test_frank_like_2027_profile_unconfirmed_blocks_only_the_2027_quarters() -> None:
    ok = _resolution(_comp("purchase_markup", True))
    bad = _resolution(_comp("purchase_markup", False))
    opts = replace(OPTS_TAX, unresolved_profile_dates=(date(2027, 1, 1),))
    out = _cross_new_year([ok, bad, bad], opts)
    assert out.blocked == (False, True, True)
    assert out.global_reasons == ()


def test_unresolved_date_blocks_even_when_the_timeline_covers_it() -> None:
    # A 2027 quarter that resolves to the confirmed (2026) profile through a
    # fallback must still block when its date is unresolved.
    ok = _resolution(_comp("purchase_markup", True))
    opts = replace(OPTS_TAX, unresolved_profile_dates=(date(2027, 1, 1),))
    out = _cross_new_year([ok, ok, ok], opts)
    assert out.blocked == (False, True, True)
    assert out.step_reasons[1] == ("no_profile_for_quarter",)
    assert out.global_reasons == ()


def test_unresolved_dates_are_ignored_without_a_supplier() -> None:
    ok = _resolution(_comp("purchase_markup", True))
    opts = replace(OPTS_TAX, unresolved_profile_dates=(date(2027, 1, 1),))
    out = assess_tariffs_by_step(opts, [ok] * 3, _EDGE, AMS, supplier_configured=False)
    assert out.blocked == (False, False, False)


def test_unresolved_date_with_pending_profile_still_gets_no_profile_for_quarter():
    bad = _resolution(_comp("purchase_markup", False))
    pending = Resolution(None, True, (), bad.profile)
    opts = replace(OPTS_TAX, unresolved_profile_dates=(date(2027, 1, 1),))
    out = _cross_new_year([pending, pending, pending], opts)
    assert "no_profile_for_quarter" in out.step_reasons[1]
    assert "no_profile_for_date" not in out.step_reasons[1]


def _no_supplier_steps(*days: date):
    return assess_tariffs_by_step(
        OPTS_TAX,
        [None] * len(days),
        _starts(*days),
        UTC,
        supplier_configured=False,
    )


def test_no_supplier_blocks_only_the_quarters_from_the_netting_end() -> None:
    out = _no_supplier_steps(date(2026, 12, 31), date(2027, 1, 1), date(2027, 6, 1))
    assert out.blocked == (False, True, True)
    assert out.step_reasons[0] == ()
    assert all(r == ("no_supplier_profile",) for r in out.step_reasons[1:])


def test_no_supplier_in_2026_only_is_unchanged() -> None:
    out = _no_supplier_steps(date(2026, 6, 1), date(2026, 12, 31))
    assert out.blocked == (False, False)
    assert "no_supplier_profile" not in out.reasons


def test_supplier_with_confirmed_profile_has_no_no_supplier_profile() -> None:
    res = _resolution(_comp("purchase_markup", True), _comp("feed_in_markup", True))
    out = assess_tariffs_by_step(
        OPTS_TAX,
        [res, res],
        _starts(date(2027, 1, 1), date(2027, 3, 1)),
        UTC,
        supplier_configured=True,
    )
    assert "no_supplier_profile" not in out.reasons


def test_configured_supplier_without_profile_keeps_no_profile_for_date() -> None:
    out = assess_tariffs_by_step(
        OPTS_TAX,
        [None],
        _starts(date(2027, 1, 1)),
        UTC,
        supplier_configured=True,
    )
    assert "no_profile_for_date" in out.step_reasons[0]
    assert "no_supplier_profile" not in out.step_reasons[0]


def test_non_blocking_only_resolution_has_no_needs_confirmation_reason() -> None:
    res = replace(
        _resolution(_comp("purchase_markup", True), _comp("fixed_monthly", False)),
        needs_confirmation=True,
        reasons=("component fixed_monthly is unconfirmed",),
        blocks_gate=False,
    )
    out = assess_tariffs_by_step(
        OPTS_TAX, [res], _starts(D27), UTC, supplier_configured=True
    )
    assert "profile_needs_confirmation" not in out.step_reasons[0]
    assert out.blocked == (False,)


def test_blocking_resolution_keeps_needs_confirmation_reason() -> None:
    res = replace(
        _resolution(_comp("purchase_markup", True)),
        needs_confirmation=True,
        reasons=("component purchase_markup is unconfirmed",),
        blocks_gate=True,
    )
    out = assess_tariffs_by_step(
        OPTS_TAX, [res], _starts(D27), UTC, supplier_configured=True
    )
    assert "profile_needs_confirmation" in out.step_reasons[0]
