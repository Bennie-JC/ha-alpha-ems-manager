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
