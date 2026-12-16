"""Year-to-date totals resolver: statistics first, ledger fallback."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.tariffs import year_totals
from custom_components.alpha_ems_manager.ems.tariffs.year_totals import (
    resolve_year_totals,
    year_start_utc,
)
from custom_components.alpha_ems_manager.ems_ledger_store import NettingYtd

AMS = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)
START = datetime(2025, 12, 31, 23, tzinfo=UTC)  # local 1 Jan 2026, Amsterdam
LEDGER = NettingYtd(year=2026, import_kwh=7.0, export_kwh=3.0, partial_year=True)


def _series(first, values, step_h=24):
    return [(first + timedelta(hours=step_h * i), v) for i, v in enumerate(values)]


def test_statistics_positive_deltas_since_start():
    imp = _series(START - timedelta(hours=1), [100.0, 101.0, 103.0, 106.0])
    exp = _series(START, [50.0, 51.0, 51.5])
    r = resolve_year_totals(imp, exp, LEDGER, NOW, AMS)
    assert (r.import_kwh, r.export_kwh) == (6.0, 1.5)
    assert r.source == "statistics"
    assert r.partial_year is False


def test_no_start_point_falls_back_to_ledger():
    imp = _series(START + timedelta(hours=5), [1.0, 2.0])
    exp = _series(START + timedelta(hours=5), [1.0, 2.0])
    r = resolve_year_totals(imp, exp, LEDGER, NOW, AMS)
    assert (r.import_kwh, r.export_kwh, r.source) == (7.0, 3.0, "ledger")
    assert r.partial_year is True
    full = NettingYtd(year=2026, import_kwh=7.0, export_kwh=3.0, partial_year=False)
    assert resolve_year_totals([], [], full, NOW, AMS).partial_year is False


def test_only_a_point_before_start_is_not_enough():
    pts = _series(START - timedelta(hours=3), [1.0])
    r = resolve_year_totals(pts, pts, LEDGER, NOW, AMS)
    assert r.source == "ledger"


def test_reset_never_goes_negative():
    imp = _series(START, [100.0, 110.0, 2.0, 5.0])
    exp = _series(START, [0.0, 1.0, 2.0, 3.0])
    r = resolve_year_totals(imp, exp, LEDGER, NOW, AMS)
    assert r.import_kwh == 13.0  # 10 + 0 (reset step dropped) + 3
    assert r.import_kwh >= 0 and r.export_kwh == 3.0


def test_missing_export_meter_uses_ledger_for_both():
    imp = _series(START, [1.0, 5.0])
    r = resolve_year_totals(imp, [], LEDGER, NOW, AMS)
    assert (r.import_kwh, r.export_kwh, r.source) == (7.0, 3.0, "ledger")


def test_start_is_derived_from_timezone():
    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)  # 00:30 local, 1 Jan 2027
    assert year_start_utc(now, AMS) == datetime(2026, 12, 31, 23, tzinfo=UTC)
    assert year_start_utc(now, ZoneInfo("UTC")) == datetime(2026, 1, 1, tzinfo=UTC)
    # Through the resolver: a start point at 2026-12-31T23:00Z counts for
    # Amsterdam (new year, zero totals) but the UTC year has a different start.
    pts = [(datetime(2026, 12, 31, 23, tzinfo=UTC), 10.0), (now, 10.2)]
    r = resolve_year_totals(pts, pts, LEDGER, now, AMS)
    assert r.source == "statistics" and abs(r.import_kwh - 0.2) < 1e-9
    r_utc = resolve_year_totals(pts, pts, LEDGER, now, ZoneInfo("UTC"))
    assert r_utc.source == "ledger"


def test_previous_year_ledger_is_not_used():
    old = NettingYtd(year=2025, import_kwh=9.0, export_kwh=8.0, partial_year=False)
    r = resolve_year_totals([], [], old, NOW, AMS)
    assert (r.import_kwh, r.export_kwh) == (0.0, 0.0)
    assert (r.source, r.partial_year) == ("ledger", True)
    unset = NettingYtd()
    assert resolve_year_totals([], [], unset, NOW, AMS).partial_year is True


def test_resolver_uses_year_key():
    with patch.object(year_totals, "year_key", return_value=2025) as m:
        resolve_year_totals([], [], LEDGER, NOW, AMS)
    assert m.called


def test_statistics_covering_the_start_report_ok_reasons():
    imp = _series(START - timedelta(hours=1), [100.0, 101.0])
    exp = _series(START, [50.0, 51.0])
    r = resolve_year_totals(imp, exp, LEDGER, NOW, AMS)
    assert (r.source, r.partial_year) == ("statistics", False)
    assert (r.import_reason, r.export_reason) == ("ok", "ok")


def test_meter_without_a_row_at_the_start_names_that_meter():
    imp = _series(START, [100.0, 101.0])
    late = _series(START + timedelta(hours=5), [1.0, 2.0])
    r = resolve_year_totals(imp, late, LEDGER, NOW, AMS)
    assert r.source == "ledger"
    assert (r.import_reason, r.export_reason) == ("ok", "no_row_at_year_start")
    r = resolve_year_totals(late, imp, LEDGER, NOW, AMS)
    assert (r.import_reason, r.export_reason) == ("no_row_at_year_start", "ok")


def test_not_configured_wins_over_the_point_state():
    pts = _series(START, [1.0, 2.0])
    r = resolve_year_totals(pts, pts, LEDGER, NOW, AMS, import_configured=False)
    assert (r.import_reason, r.export_reason) == ("not_configured", "ok")
    r = resolve_year_totals([], [], LEDGER, NOW, AMS, export_configured=False)
    assert (r.import_reason, r.export_reason) == ("no_statistics", "not_configured")


def test_empty_list_for_a_configured_meter_is_no_statistics():
    r = resolve_year_totals([], [], LEDGER, NOW, AMS)
    assert (r.import_reason, r.export_reason) == ("no_statistics", "no_statistics")
    assert r.source == "ledger"


def test_reasons_are_kept_for_a_ledger_of_another_year():
    old = NettingYtd(year=2025, import_kwh=9.0, export_kwh=8.0, partial_year=False)
    r = resolve_year_totals([], [], old, NOW, AMS, import_configured=False)
    assert (r.import_reason, r.export_reason) == ("not_configured", "no_statistics")


def test_default_reasons_are_ok_for_direct_constructors():
    r = year_totals.YearTotals(1.0, 2.0, "ledger", True)
    assert (r.import_reason, r.export_reason) == ("ok", "ok")


def _boundary(offset_h):
    """One row at START + offset_h, one clearly later row (so a delta exists)."""
    return [
        (START + timedelta(hours=offset_h), 10.0),
        (START + timedelta(hours=3), 14.0),
    ]


def test_row_exactly_at_the_local_year_start_is_a_baseline():
    r = resolve_year_totals(_boundary(0), _boundary(0), LEDGER, NOW, AMS)
    assert (r.source, r.import_kwh, r.import_reason) == ("statistics", 4.0, "ok")


def test_row_one_hour_before_the_start_is_a_baseline_with_one_hour_tolerance():
    r = resolve_year_totals(_boundary(-1), _boundary(-1), LEDGER, NOW, AMS)
    assert (r.source, r.import_kwh, r.import_reason) == ("statistics", 4.0, "ok")


def test_row_one_hour_after_the_start_is_no_baseline():
    r = resolve_year_totals(_boundary(1), _boundary(1), LEDGER, NOW, AMS)
    assert r.source == "ledger"
    assert r.import_reason == r.export_reason == "no_row_at_year_start"


def test_only_rows_before_the_start_are_no_row_at_year_start():
    pts = [(START - timedelta(hours=2), 1.0), (START - timedelta(hours=1), 2.0)]
    r = resolve_year_totals(pts, pts, LEDGER, NOW, AMS)
    assert r.import_reason == "no_row_at_year_start"


def test_boundary_is_dst_safe_in_summer_and_winter_zones():
    # Winter start is 23:00Z; the baseline is the local midnight in both years.
    now = datetime(2027, 6, 1, 12, tzinfo=UTC)
    start = datetime(2026, 12, 31, 23, tzinfo=UTC)
    pts = [(start, 5.0), (start + timedelta(hours=2), 6.0)]
    r = resolve_year_totals(pts, pts, LEDGER, now, AMS)
    assert (r.source, r.import_kwh) == ("statistics", 1.0)
    shifted = [(start - timedelta(hours=1), 5.0), (start + timedelta(hours=2), 6.0)]
    assert resolve_year_totals(shifted, shifted, LEDGER, now, AMS).source == (
        "statistics"
    )


# --- manual year-to-date balance (priority and guards) ---------------------

NOW_2027 = datetime(2027, 1, 5, 12, tzinfo=UTC)
PARTIAL = NettingYtd(year=2026, import_kwh=12.3, export_kwh=0.0, partial_year=True)
COMPLETE = NettingYtd(year=2026, import_kwh=7.0, export_kwh=3.0, partial_year=False)


def test_manual_balance_replaces_a_partial_ledger():
    r = resolve_year_totals([], [], PARTIAL, NOW, AMS, manual_balance_kwh=250.0)
    assert (r.source, r.partial_year) == ("manual", False)
    assert (r.import_kwh, r.export_kwh) == (250.0, 0.0)


def test_manual_balance_replaces_a_ledger_of_another_year():
    other = NettingYtd(year=2025, import_kwh=9.0, export_kwh=1.0, partial_year=False)
    r = resolve_year_totals([], [], other, NOW, AMS, manual_balance_kwh=40.0)
    assert (r.source, r.import_kwh, r.export_kwh) == ("manual", 40.0, 0.0)
    r = resolve_year_totals([], [], NettingYtd(), NOW, AMS, manual_balance_kwh=0.0)
    assert (r.source, r.import_kwh, r.partial_year) == ("manual", 0.0, False)


def test_statistics_win_over_the_manual_balance():
    imp = _series(START - timedelta(hours=1), [100.0, 101.0, 103.0])
    exp = _series(START, [50.0, 51.0, 51.5])
    r = resolve_year_totals(imp, exp, PARTIAL, NOW, AMS, manual_balance_kwh=250.0)
    assert r.source == "statistics"
    assert (r.import_kwh, r.export_kwh) == (3.0, 1.5)


def test_complete_current_year_ledger_wins_over_the_manual_balance():
    r = resolve_year_totals([], [], COMPLETE, NOW, AMS, manual_balance_kwh=250.0)
    assert (r.source, r.partial_year) == ("ledger", False)
    assert (r.import_kwh, r.export_kwh) == (7.0, 3.0)


def test_unset_manual_balance_keeps_the_partial_ledger():
    r = resolve_year_totals([], [], PARTIAL, NOW, AMS)
    assert (r.source, r.partial_year, r.import_kwh) == ("ledger", True, 12.3)
    r = resolve_year_totals([], [], NettingYtd(), NOW, AMS, manual_balance_kwh=None)
    assert (r.source, r.partial_year, r.import_kwh) == ("ledger", True, 0.0)


def test_manual_balance_is_ignored_outside_2026():
    ledger = NettingYtd(year=2027, import_kwh=1.0, export_kwh=0.0, partial_year=True)
    r = resolve_year_totals([], [], ledger, NOW_2027, AMS, manual_balance_kwh=250.0)
    assert (r.source, r.partial_year, r.import_kwh) == ("ledger", True, 1.0)
    r = resolve_year_totals(
        [], [], NettingYtd(), NOW_2027, AMS, manual_balance_kwh=250.0
    )
    assert (r.source, r.import_kwh, r.partial_year) == ("ledger", 0.0, True)


def test_manual_balance_uses_the_local_year_at_the_boundary():
    # 31 Dec 23:30 UTC is already 1 Jan 2027 in Amsterdam.
    now = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)
    r = resolve_year_totals([], [], PARTIAL, now, AMS, manual_balance_kwh=250.0)
    assert r.source == "ledger"


def test_invalid_manual_balances_are_ignored():
    for bad in (-1.0, float("nan"), float("inf"), True, "250"):
        r = resolve_year_totals([], [], PARTIAL, NOW, AMS, manual_balance_kwh=bad)
        assert r.source == "ledger" and r.partial_year is True, bad


def test_manual_balance_gives_headroom_to_the_marginal_export_price():
    from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
        marginal_export_prices,
    )

    def prices(totals):
        return marginal_export_prices(
            [0.30],
            [0.05],
            [True],
            [1.0],
            totals.import_kwh,
            totals.export_kwh,
            partial_year=totals.partial_year,
        ).prices

    manual = resolve_year_totals([], [], PARTIAL, NOW, AMS, manual_balance_kwh=250.0)
    partial = resolve_year_totals([], [], PARTIAL, NOW, AMS)
    assert prices(partial) == (0.05,)  # budget 0: export at the feed-in price
    assert prices(manual) == (0.30,)  # 250 kWh of room left: netted at import
