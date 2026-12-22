"""Frank dynamic across 2026-12-31 / 2027-01-01 with the bundled catalogue."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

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


def test_frank_2027_fixed_monthly_is_confirmed_and_has_no_feed_in_bonus():
    by_kind = {c.kind: c for c in _frank(2027).components}
    assert set(by_kind) == {"feed_in_markup", "purchase_markup", "fixed_monthly"}
    assert (by_kind["fixed_monthly"].value, by_kind["fixed_monthly"].status) == (
        7.25,
        "confirmed",
    )
    assert by_kind["purchase_markup"].confirmed is True
    assert "feed_in_bonus" not in by_kind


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
    assert _quarter_2027().unconfirmed_kinds == ()


def test_frank_2027_feed_in_note_documents_the_unmodelled_advertised_fee():
    # #3549: documented in the note only, not modelled.
    by_kind = {c.kind: c for c in _frank(2027).components}
    fi = by_kind["feed_in_markup"]
    assert (fi.value, fi.confirmed) == (0.5, True)
    for text in ("0.0182", "NOT modelled", "feed_in_fee_per_kwh", "15%"):
        assert text in fi.note
    assert "feed_in_fee_per_kwh" not in by_kind
