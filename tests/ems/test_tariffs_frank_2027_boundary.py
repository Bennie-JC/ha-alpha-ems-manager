"""Frank dynamic across 2026-12-31 / 2027-01-01 with the bundled catalogue."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import TariffOptions
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    assess_tariffs_by_step,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    load_bundled,
    profile_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import (
    ProfileConfirmation,
    ProfileOverrides,
    UserTerms,
    field_status,
    resolve,
    unconfirmed_kinds,
)
from custom_components.alpha_ems_manager.ems.tariffs.timeline import ProfileTimeline

AMS = ZoneInfo("Europe/Amsterdam")


def _frank(year: int):
    return profile_at(load_bundled(), "frank-energie", "dynamic", date(year, 6, 1))


def test_plan_window_over_the_year_end_has_no_purchase_markup_block():
    registry = load_bundled()
    # The user confirms each profile as it stands and types their own 2027
    # fixed_monthly (the catalogue has none). purchase_markup is never typed or
    # confirmed by the user: for 2027 it must stand on the catalogue alone.
    confirmations = []
    overrides = []
    for p in registry.profiles:
        if p.supplier_id != "frank-energie":
            continue
        kinds = frozenset(c.kind for c in p.components if not c.confirmed)
        if p.valid_from.year == 2027:
            kinds -= {"fixed_monthly"}
            overrides.append(
                ProfileOverrides(
                    version=p.version,
                    valid_from=p.valid_from,
                    values=(("fixed_monthly", 4.0),),
                )
            )
        assert "purchase_markup" not in kinds or p.valid_from.year == 2026
        confirmations.append(
            ProfileConfirmation(
                version=p.version, valid_from=p.valid_from, components=kinds
            )
        )
    terms = UserTerms(
        confirmations=tuple(confirmations), profile_overrides=tuple(overrides)
    )
    # The 2027 energy tax is confirmed through the options (fixture).
    opts = TariffOptions(
        rules_from=date(2026, 1, 1),
        energy_tax_table=((date(2026, 1, 1), 0.1), (date(2027, 1, 1), 0.1)),
    )
    first = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)  # 23:00 local
    starts = [first + timedelta(minutes=15 * i) for i in range(8)]  # 22:00-23:45 UTC
    assert starts[4] == datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    resolutions = [
        resolve(registry, terms, "frank-energie", "dynamic", s.astimezone(AMS).date())
        for s in starts
    ]
    assert resolutions[0].profile.valid_from.year == 2026
    assert resolutions[4].profile.valid_from.year == 2027

    out = assess_tariffs_by_step(
        opts, resolutions, starts, AMS, supplier_configured=True
    )
    reasons = {r for step in out.step_reasons for r in step} | set(out.reasons)
    assert not [r for r in reasons if "purchase_markup" in r]
    assert out.blocked == (False,) * 8


def test_frank_2027_fixed_monthly_is_confirmed_and_the_bonus_is_unconfirmed():
    by_kind = {c.kind: c for c in _frank(2027).components}
    # #4698 adds an unconfirmed, non-blocking feed_in_bonus (never counted).
    assert set(by_kind) == {
        "feed_in_markup",
        "purchase_markup",
        "fixed_monthly",
        "feed_in_bonus",
    }
    assert by_kind["feed_in_bonus"].confirmed is False
    assert (by_kind["fixed_monthly"].value, by_kind["fixed_monthly"].status) == (
        7.25,
        "confirmed",
    )
    assert by_kind["purchase_markup"].confirmed is True


def _no_user_terms_resolution(on: date):
    return resolve(load_bundled(), UserTerms(), "frank-energie", "dynamic", on)


def test_frank_2027_is_confirmed_by_the_catalogue_without_user_terms():
    # #3434: purchase_markup and feed_in_markup are catalogue-confirmed.
    res = _no_user_terms_resolution(date(2027, 1, 1))
    assert res.profile.valid_from.year == 2027
    assert res.blocks_gate is False
    assert UserTerms().is_confirmed(res.profile) is True
    assert field_status(res.profile, UserTerms())["profile_confirmed"] is True


def test_midnight_spanning_horizon_has_no_blocked_step_without_user_terms():
    # 22:00 local on 31-12 to 02:00 local on 1-1: 16 quarters, no user terms.
    first = datetime(2026, 12, 31, 22, 0, tzinfo=AMS).astimezone(UTC)
    starts = [first + timedelta(minutes=15 * i) for i in range(16)]
    # The user confirmed the 2026 profile only; 2027 stands on the catalogue.
    p26 = _frank(2026)
    only_2026 = UserTerms(
        confirmations=(
            ProfileConfirmation(
                p26.version,
                p26.valid_from,
                frozenset(c.kind for c in p26.components if not c.confirmed),
                frozenset(c.condition for c in p26.components if c.condition),
            ),
        )
    )
    timeline = ProfileTimeline.build(
        load_bundled(), only_2026, "frank-energie", "dynamic", AMS
    )
    resolutions = timeline.resolutions(starts)
    years = [r.profile.valid_from.year for r in resolutions]
    assert years == [2026] * 8 + [2027] * 8
    opts = TariffOptions(
        rules_from=date(2026, 1, 1),
        energy_tax_table=((date(2026, 1, 1), 0.1), (date(2027, 1, 1), 0.1)),
    )
    out = assess_tariffs_by_step(
        opts, resolutions, starts, AMS, supplier_configured=True
    )
    assert out.blocked == (False,) * 16


def _quarter_2027():
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )

    (t,) = supplier_quarter_tariffs(
        [0.10],
        [datetime(2027, 6, 1, 10, 0, tzinfo=UTC)],
        load_bundled(),
        "frank-energie",
        "dynamic",
        UTC,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    return t


def test_frank_2027_confirmed_fixed_monthly_still_enters_the_cost_calculation():
    # #3548 scope change: the confirmed 7.25 stays; only a note is added.
    fm = next(c for c in _frank(2027).components if c.kind == "fixed_monthly")
    assert (fm.value, fm.confirmed, fm.status) == (7.25, True, "confirmed")
    assert "re-confirmation from the official 2027 tariff sheet pending" in fm.note
    assert "7.00 EUR/month" in fm.note
    t = _quarter_2027()
    assert t.fixed_monthly_eur == 7.25
    assert "fixed_monthly" not in t.unconfirmed_kinds


def test_frank_2027_still_passes_the_gate_with_confirmed_purchase_markup():
    # #3552 scope change: purchase_markup stays confirmed, note only.
    by_kind = {c.kind: c for c in _frank(2027).components}
    pm = by_kind["purchase_markup"]
    assert (pm.value, pm.confirmed, pm.status) == (0.01815, True, "confirmed")
    assert "Official re-confirmation is pending" in pm.note
    res = _no_user_terms_resolution(date(2027, 1, 1))
    assert res.blocks_gate is False
    assert not res.reasons
    # #4698: only the unconfirmed, non-blocking bonus is listed.
    assert _quarter_2027().unconfirmed_kinds == ("feed_in_bonus",)
    assert unconfirmed_kinds(_frank(2027), decision_relevant=True) == ()


def test_frank_2027_feed_in_models_the_advertised_markup_next_to_the_floor():
    # #3569: the markup is modelled; the 0.5 floor component stays.
    comps = [c for c in _frank(2027).components if c.kind == "feed_in_markup"]
    fixed = [c for c in comps if c.unit == "eur_per_kwh"]
    floor = [c for c in comps if c.unit == "fraction_of_supply_tariff"]
    assert len(fixed) == 1 and len(floor) == 1
    mk = fixed[0]
    assert (mk.value, mk.incl_vat, mk.confirmed, mk.status) == (
        0.01815,
        True,
        True,
        "confirmed",
    )
    assert (floor[0].value, floor[0].confirmed) == (0.5, True)
    assert "NOT modelled" not in floor[0].note
    assert "0.0182" in floor[0].note and "is modelled" in floor[0].note
    assert "feed_in_fee_per_kwh" not in {c.kind for c in _frank(2027).components}


def _calc_at(day: datetime, m: float):
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )

    (t,) = supplier_quarter_tariffs(
        [m],
        [day],
        load_bundled(),
        "frank-energie",
        "dynamic",
        UTC,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    return t


@pytest.mark.parametrize("m", [0.30, 0.02, 0.0, -0.05])
def test_frank_2027_lp_export_price_is_max_of_market_plus_markup_and_floor(m):
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        markup_fraction,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
        marginal_export_prices,
    )

    profile = _frank(2027)
    mk = sum(
        c.value
        for c in profile.components
        if c.kind == "feed_in_markup" and c.unit == "eur_per_kwh" and c.confirmed
    )
    frac = markup_fraction(profile)
    assert mk > 0.0 and frac == 0.5
    t = _calc_at(datetime(2027, 6, 1, 10, 0, tzinfo=UTC), m)
    # The floor never applies at a zero or negative market price.
    # For m > 0 the markup term always wins (m + mk > 0.5 * m); the max() only
    # guards the rule itself.
    expected = m + mk if m <= 0.0 else max(m + mk, frac * m)
    assert t.net_feed_in == pytest.approx(expected)
    lp = marginal_export_prices(
        [t.import_price], [t.net_feed_in], [False], [1.0], 100.0, 0.0
    ).prices
    assert lp[0] == pytest.approx(expected)


@pytest.mark.parametrize("m", [0.30, 0.02, 0.0, -0.05])
def test_frank_2026_feed_in_is_the_plain_market_price_without_markup_or_floor(m):
    # The 2026 markup is unconfirmed and that profile has no floor.
    t = _calc_at(datetime(2026, 6, 1, 10, 0, tzinfo=UTC), m)
    assert t.net_feed_in == pytest.approx(m)


def test_frank_feed_in_switches_rule_at_the_year_boundary_through_the_lp_vector():
    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
        marginal_export_prices,
    )

    first = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)
    starts = [first + timedelta(minutes=15 * i) for i in range(8)]
    m = 0.10
    ts = supplier_quarter_tariffs(
        [m] * 8,
        starts,
        load_bundled(),
        "frank-energie",
        "dynamic",
        AMS,
        energy_tax_excl=0.1,
        vat=0.21,
    )
    mk = _calc_at(datetime(2027, 6, 1, 10, 0, tzinfo=UTC), 0.0).net_feed_in
    feed = [t.net_feed_in for t in ts]
    # Local 00:00 on 2027-01-01 is 23:00 UTC: quarter 4 is the first 2027 one.
    assert feed[:4] == pytest.approx([m] * 4)
    assert feed[4:] == pytest.approx([m + mk] * 4)
    lp = marginal_export_prices(
        [t.import_price for t in ts], feed, [False] * 8, [1.0] * 8, 100.0, 0.0
    ).prices
    assert list(lp) == pytest.approx(feed)
