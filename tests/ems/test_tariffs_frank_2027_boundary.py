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
    resolve,
)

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
