"""Netting headroom resolver: statistics, lower bound, manual, ledger."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.tariffs.netting_headroom import (
    NettingBaseline,
    netting_period_bounds,
    resolve_netting_headroom,
)
from custom_components.alpha_ems_manager.ems.tariffs.year_totals import (
    year_start_utc,
)

AMS = ZoneInfo("Europe/Amsterdam")
CAL = (1, 1)


@dataclass
class Ledger:
    year: int | None = None
    import_kwh: float = 0.0
    export_kwh: float = 0.0
    partial_year: bool = True


NO_LEDGER = Ledger()


def local(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=AMS).astimezone(UTC)


def series(first, hours, step, base=1000.0, skip=()):
    """Hourly cumulative sum from ``first``; ``step(local_dt)`` is the delta."""
    out, total = [], base
    for i in range(hours + 1):
        ts = first + timedelta(hours=i)
        if i:
            total += step(ts.astimezone(AMS))
        if i not in skip:
            out.append((ts, total))
    return out


def imp_step(dt):
    return 10.0 if dt.hour == 12 else 0.0


def exp_step(dt):
    return 3.0 if dt.hour == 12 else 0.0


def resolve(
    imp, exp, now, period_start=CAL, manual=None, ledger=NO_LEDGER, baseline=None
):
    return resolve_netting_headroom(
        imp, exp, now, AMS, period_start, manual, ledger, baseline
    )


def test_ac1_full_history_is_import_minus_export():
    first = local(2026, 1, 1) - timedelta(hours=1)
    now = local(2026, 3, 1, 12)
    hours = int((now - first).total_seconds() // 3600)
    imp, exp = series(first, hours, imp_step), series(first, hours, exp_step)
    r = resolve(imp, exp, now)
    days = 59  # 1 Jan .. 28 Feb noon deltas, plus 1 Mar noon
    assert r.headroom_kwh == (days + 1) * (10.0 - 3.0)
    assert (r.reliability, r.source) == ("complete", "statistics")
    assert r.uncovered_days == 0
    assert r.fallback_reason is None


def _partial(now, covered_days, exp_extra_day=None):
    first = local(2026, 3, 12)  # 70 local days after 1 Jan
    hours = int((now - first).total_seconds() // 3600)

    def exp(dt):
        if dt.hour != 12:
            return 0.0
        return 5.0 if exp_extra_day == dt.date().day else 3.0

    return series(first, hours, imp_step), series(first, hours, exp)


def test_ac2_lower_bound_after_70_uncovered_days():
    now = local(2026, 4, 5, 13)
    first = local(2026, 3, 12)
    hours = int((now - first).total_seconds() // 3600)

    def exp(dt):  # 1 kWh per noon, 50 kWh on one outlier day
        if dt.hour != 12:
            return 0.0
        return 50.0 if (dt.month, dt.day) == (3, 20) else 1.0

    def imp(dt):
        return 100.0 if dt.hour == 12 else 0.0

    r = resolve(series(first, hours, imp), series(first, hours, exp), now)
    covered_net = 25 * 100.0 - (24 * 1.0 + 50.0)
    expected = covered_net - 70 * 1.0  # p90 of daily exports, not the 50 max
    assert r.lower_bound_kwh == expected
    assert r.headroom_kwh == expected
    assert r.reliability == "partial_lower_bound"
    assert r.source == "statistics_lower_bound"
    assert r.fallback_reason == "lower_bound_used"
    assert r.covered_from == first and r.uncovered_days == 70


def test_lower_bound_reason_is_lower_bound_used():
    now = local(2026, 4, 5, 13)
    first = local(2026, 3, 12)
    hours = int((now - first).total_seconds() // 3600)
    imp = series(first, hours, lambda dt: 100.0 if dt.hour == 12 else 0.0)
    exp = series(first, hours, exp_step)
    r = resolve(imp, exp, now)
    assert r.source == "statistics_lower_bound"
    assert r.fallback_reason == "lower_bound_used"
    assert r.lower_bound_kwh == 25 * 100.0 - 25 * 3.0 - 70 * 3.0


def test_empty_coverage_keeps_no_row_at_period_start():
    now = local(2026, 4, 5, 13)
    first = local(2026, 3, 12)
    hours = int((now - first).total_seconds() // 3600)
    imp = series(first, hours, imp_step)
    for exp in ([], [(local(2025, 12, 1), 5.0)]):
        r = resolve(imp, exp, now)
        assert r.lower_bound_kwh == 0.0
        assert r.fallback_reason == "no_row_at_period_start"
        assert r.source == "none"


def test_ac3_too_short():
    now = local(2026, 3, 20, 13)  # 8 covered days
    imp, exp = _partial(now, 8)
    r = resolve(imp, exp, now)
    assert (r.lower_bound_kwh, r.headroom_kwh) == (0.0, 0.0)
    assert r.fallback_reason == "too_short"
    assert r.reliability == "unreliable" and r.source == "none"


def test_ac3_stale_last_point():
    first = local(2026, 3, 12)
    last = local(2026, 4, 5, 13)
    hours = int((last - first).total_seconds() // 3600)
    imp = series(first, hours, lambda dt: 100.0 if dt.hour == 12 else 0.0)
    exp = series(first, hours, lambda dt: 0.1 if dt.hour == 12 else 0.0)
    fresh = resolve(imp, exp, last + timedelta(hours=1))
    assert fresh.headroom_kwh > 0
    stale = resolve(imp, exp, last + timedelta(hours=7))
    assert stale.headroom_kwh == 0.0
    assert stale.fallback_reason == "stale"
    assert stale.last_row_age_h == 7.0


def test_ac3_negative_covered_net():
    now = local(2026, 4, 5, 13)
    first = local(2026, 3, 12)
    hours = int((now - first).total_seconds() // 3600)
    imp = series(first, hours, lambda dt: 1.0 if dt.hour == 12 else 0.0)
    exp = series(first, hours, lambda dt: 5.0 if dt.hour == 12 else 0.0)
    r = resolve(imp, exp, now)
    assert r.headroom_kwh == 0.0
    assert r.fallback_reason == "negative"


def test_ac4_manual_only_when_statistics_missing():
    r = resolve([], [], local(2026, 6, 1), manual=123.0)
    assert (r.headroom_kwh, r.source) == (123.0, "manual")
    # incomplete statistics (history starts late) also use the manual balance
    now = local(2026, 4, 5, 13)
    imp, exp = _partial(now, 24)
    assert resolve(imp, exp, now, manual=50.0).source == "manual"


def _full(now):
    first = local(2026, 1, 1) - timedelta(hours=1)
    hours = int((now - first).total_seconds() // 3600)
    return series(first, hours, imp_step), series(first, hours, exp_step)


def test_ac4_complete_statistics_win_over_manual():
    now = local(2026, 2, 1, 13)
    imp, exp = _full(now)
    stat = resolve(imp, exp, now).headroom_kwh
    same = resolve(imp, exp, now, manual=stat * 1.05)
    assert same.source == "statistics" and same.headroom_kwh == stat
    assert same.fallback_reason is None
    differs = resolve(imp, exp, now, manual=stat * 1.5)
    assert differs.source == "statistics" and differs.headroom_kwh == stat
    assert differs.fallback_reason == "manual_differs"


def test_ac5_period_start_july():
    now = local(2026, 8, 1, 13)
    first = local(2026, 3, 1)  # points before the period are ignored
    hours = int((now - first).total_seconds() // 3600)
    # before 1 July the import is huge; it must not count
    imp = series(
        first,
        hours,
        lambda dt: (10.0 if dt.hour == 12 else 0.0) * (1 if dt.month >= 7 else 50),
    )
    exp = series(first, hours, exp_step)
    r = resolve(imp, exp, now, period_start=(7, 1))
    assert r.period_start == local(2026, 7, 1)
    assert r.period_end == local(2027, 1, 1)
    assert r.headroom_kwh == 32 * (10.0 - 3.0)  # 1 Jul .. 1 Aug noon
    assert r.source == "statistics"


def test_ac5_period_bounds_before_start_use_previous_year():
    start, end = netting_period_bounds(local(2026, 5, 1), AMS, (7, 1))
    assert start == local(2025, 7, 1) and end == local(2026, 7, 1)


def test_ac6_after_2026_is_zero_and_bounds_match_year_start():
    now = local(2027, 1, 1, 1)
    imp, exp = _full(local(2026, 12, 31))
    r = resolve(imp, exp, now, manual=100.0, ledger=Ledger(2027, 9, 1, False))
    assert r.headroom_kwh == 0.0 and r.source == "none"
    mid = local(2026, 6, 15)
    start, end = netting_period_bounds(mid, AMS, CAL)
    assert start == year_start_utc(mid, AMS)
    assert end == local(2027, 1, 1)
    assert resolve(imp, exp, local(2026, 12, 31, 12)).period_end == local(2027, 1, 1)


def test_ac7_negative_delta_is_a_reset_not_a_reduction():
    now = local(2026, 2, 1, 13)
    imp, exp = _full(now)
    clean = resolve(imp, exp, now)
    assert clean.reset_events == 0
    cut = 20 * 24
    rebased = imp[:cut] + [(t, v - 500.0) for t, v in imp[cut:]]
    r = resolve(rebased, exp, now)
    assert r.reset_events == 1
    assert r.headroom_kwh == clean.headroom_kwh


def test_ac8_multi_day_gap():
    now = local(2026, 2, 1, 13)
    imp, exp = _full(now)
    # drop all points of 10 Jan 12:00 .. 13 Jan 12:00 exclusive: 3 missing days
    lo, hi = local(2026, 1, 10, 12), local(2026, 1, 14, 0)
    keep = lambda p: not (lo < p[0] < hi)  # noqa: E731
    full = resolve(imp, exp, now)
    gapped = resolve([p for p in imp if keep(p)], [p for p in exp if keep(p)], now)
    assert gapped.headroom_kwh == full.headroom_kwh  # the delta counts fully
    assert gapped.gap_days == 3  # 11, 12, 13 Jan have no point
    assert full.gap_days == 0


def test_ac9_ledger_used_when_complete_and_none_otherwise():
    now = local(2026, 6, 1)
    ok = resolve([], [], now, ledger=Ledger(2026, 100.0, 30.0, False))
    assert (ok.headroom_kwh, ok.source, ok.reliability) == (70.0, "ledger", "complete")
    partial = resolve([], [], now, ledger=Ledger(2026, 100.0, 30.0, True))
    assert (partial.headroom_kwh, partial.source) == (0.0, "none")
    other_year = resolve([], [], now, ledger=Ledger(2025, 100.0, 30.0, False))
    assert (other_year.headroom_kwh, other_year.source) == (0.0, "none")


def test_ac9_module_is_pure():
    import ast
    import inspect

    from custom_components.alpha_ems_manager.ems.tariffs import netting_headroom

    tree = ast.parse(inspect.getsource(netting_headroom))
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.level == 0:
            mods.add((n.module or "").split(".")[0])
    assert not mods & {"homeassistant", "aiohttp", "os", "pathlib", "requests"}


def _new_year_basis(now):
    first = local(2026, 1, 1) - timedelta(hours=1)
    hours = int((now - first).total_seconds() // 3600)
    return series(first, hours, imp_step), series(first, hours, exp_step)


def test_headroom_one_minute_before_new_year():
    now = local(2026, 12, 31, 23) + timedelta(minutes=59)
    imp, exp = _new_year_basis(now)
    r = resolve(imp, exp, now)
    assert r.source == "statistics"
    assert r.headroom_kwh == 365 * (10.0 - 3.0)  # noon deltas 1 Jan .. 31 Dec
    assert r.fallback_reason is None
    assert r.period_end == local(2027, 1, 1)


def test_headroom_zero_at_new_year():
    now = local(2027, 1, 1)
    imp, exp = _new_year_basis(now)
    r = resolve(imp, exp, now)
    assert r.headroom_kwh == 0.0
    assert r.source == "none"
    assert r.fallback_reason == "period_ended"


def test_restart_at_midnight_is_stateless():
    for now in (
        local(2026, 12, 31, 23) + timedelta(minutes=59),
        local(2027, 1, 1),
    ):
        imp, exp = _new_year_basis(now)
        assert resolve(imp, exp, now) == resolve(imp, exp, now)


def _from_date(first_day, now):
    """Series starting at local midnight of ``first_day`` (no basis row at 1 Jan)."""
    first = local(first_day.year, first_day.month, first_day.day)
    hours = int((now - first).total_seconds() // 3600)
    return series(first, hours, imp_step), series(first, hours, exp_step)


def test_baseline_plus_delta():
    now = local(2026, 4, 5, 13)
    imp, exp = _from_date(date(2026, 4, 1), now)
    b = NettingBaseline(500.0, date(2026, 4, 1))
    r = resolve(imp, exp, now, manual=99.0, baseline=b)
    # 1 Apr..5 Apr noon deltas: 5 * (10 - 3)
    assert r.headroom_kwh == 500.0 + 5 * 7.0
    assert (r.source, r.reliability) == ("baseline", "complete")
    # clamped at zero when exports exceed the baseline
    big = _from_date(date(2026, 4, 1), now)
    exp_big = [(t, v * 10) for t, v in big[1]]
    low = resolve(big[0], exp_big, now, baseline=NettingBaseline(0.0, date(2026, 4, 1)))
    assert low.headroom_kwh == 0.0 and low.source == "baseline"


def test_baseline_outside_period_ignored():
    now = local(2026, 4, 5, 13)
    imp, exp = _from_date(date(2026, 4, 1), now)
    for bad in (
        NettingBaseline(500.0, date(2025, 12, 31)),
        NettingBaseline(500.0, date(2026, 4, 6)),
        NettingBaseline(-1.0, date(2026, 4, 1)),
        NettingBaseline(float("nan"), date(2026, 4, 1)),
    ):
        r = resolve(imp, exp, now, manual=42.0, baseline=bad)
        assert (r.source, r.headroom_kwh) == ("manual", 42.0)
    # same rows, no baseline: unchanged manual path
    assert resolve(imp, exp, now, manual=42.0).source == "manual"
    # July period: a baseline from the previous period is ignored
    r = resolve(
        imp,
        exp,
        local(2026, 8, 1, 13),
        period_start=(7, 1),
        baseline=NettingBaseline(5.0, date(2026, 6, 30)),
    )
    assert r.source != "baseline"


def test_statistics_basis_row_beats_baseline():
    now = local(2026, 2, 1, 13)
    imp, exp = _full(now)
    stat = resolve(imp, exp, now).headroom_kwh
    r = resolve(imp, exp, now, baseline=NettingBaseline(9999.0, date(2026, 1, 15)))
    assert (r.source, r.headroom_kwh) == ("statistics", stat)


def test_baseline_partial_coverage_is_reliability_partial():
    now = local(2026, 4, 5, 13)
    b = NettingBaseline(500.0, date(2026, 4, 1))
    # rows start two days after the baseline date
    imp, exp = _from_date(date(2026, 4, 3), now)
    late = resolve(imp, exp, now, baseline=b)
    assert (late.source, late.reliability) == ("baseline", "partial_lower_bound")
    assert late.headroom_kwh == 500.0 + 3 * 7.0
    # stale last row
    imp, exp = _from_date(date(2026, 4, 1), now - timedelta(hours=10))
    stale = resolve(imp, exp, now, baseline=b)
    assert stale.reliability == "partial_lower_bound"
    # a multi-day gap in the rows
    imp, exp = _from_date(date(2026, 4, 1), now)

    def cut(rows):
        return [p for p in rows if not local(2026, 4, 2) <= p[0] < local(2026, 4, 4)]

    gap = resolve(cut(imp), cut(exp), now, baseline=b)
    assert gap.reliability == "partial_lower_bound" and gap.gap_days > 0
    # no rows at all: baseline alone, partial
    none = resolve([], [], now, baseline=b)
    assert (none.headroom_kwh, none.reliability) == (500.0, "partial_lower_bound")
