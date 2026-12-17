"""Netting headroom for the current netting period (pure, no Home Assistant).

The headroom is the import-minus-export balance of the period so far. It is
resolved from recorder statistics (``sum`` points) when a basis row exists at
or within one statistics hour before the period start. When the history starts
later, a conservative lower bound is used: the covered net balance minus the
largest daily export times the number of uncovered days. Over-estimating
costs money, so every doubtful case resolves to 0.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from itertools import pairwise
from typing import Literal

from .year_totals import LedgerYtd, StatPoint

#: Netting ends on this local date; there is no carry-over.
NETTING_END_YEAR = 2027
#: Minimum covered local days before a lower bound is trusted.
MIN_COVERED_DAYS = 14
#: A last statistics point older than this (hours) makes the bound unreliable.
STALE_AFTER_H = 6.0
#: Relative difference above which a manual balance is flagged.
MANUAL_DIFF_RATIO = 0.10
_BASIS_WINDOW = timedelta(hours=1)

Reliability = Literal["complete", "partial_lower_bound", "unreliable"]
Source = Literal[
    "statistics", "baseline", "manual", "statistics_lower_bound", "ledger", "none"
]


@dataclass(frozen=True)
class NettingBaseline:
    """A dated meter read: import minus export in kWh, read on local date ``on``."""

    kwh: float
    on: date


@dataclass(frozen=True)
class NettingHeadroom:
    """Resolved headroom with its provenance."""

    headroom_kwh: float
    lower_bound_kwh: float
    reliability: Reliability
    source: Source
    period_start: datetime
    period_end: datetime
    covered_from: datetime | None
    uncovered_days: int
    gap_days: int
    reset_events: int
    last_row_age_h: float | None
    fallback_reason: str | None


def _start_for_year(year: int, period_start: tuple[int, int], tz: tzinfo) -> datetime:
    month, day = period_start
    return datetime(year, month, day, tzinfo=tz)


def netting_period_bounds(
    now_utc: datetime, tz: tzinfo, period_start: tuple[int, int]
) -> tuple[datetime, datetime]:
    """Return ``(start_utc, end_utc)`` of the netting period containing now."""
    now_local = now_utc.astimezone(tz)
    start = _start_for_year(now_local.year, period_start, tz)
    if start.astimezone(UTC) > now_utc:
        start = _start_for_year(now_local.year - 1, period_start, tz)
    next_start = _start_for_year(start.year + 1, period_start, tz)
    hard_end = datetime(NETTING_END_YEAR, 1, 1, tzinfo=tz)
    end = min(next_start.astimezone(UTC), hard_end.astimezone(UTC))
    return start.astimezone(UTC), end


def _local_date(ts: datetime, tz: tzinfo) -> date:
    return ts.astimezone(tz).date()


def _sorted(points: Iterable[StatPoint], now_utc: datetime) -> list[StatPoint]:
    return sorted((p for p in points if p[0] <= now_utc), key=lambda p: p[0])


@dataclass
class _Walk:
    positive: float = 0.0
    resets: int = 0
    gap_days: int = 0


def _walk(points: Sequence[StatPoint], tz: tzinfo) -> _Walk:
    """Positive-delta sum, negative steps (resets) and missing whole days."""
    out = _Walk()
    for (t0, v0), (t1, v1) in pairwise(points):
        delta = v1 - v0
        if delta > 0:
            out.positive += delta
        elif delta < 0:
            out.resets += 1
        missing = (_local_date(t1, tz) - _local_date(t0, tz)).days - 1
        if missing > 0:
            out.gap_days += missing
    return out


def _basis_slice(points: list[StatPoint], start: datetime) -> list[StatPoint] | None:
    """Points from the basis row on, or None without a basis row."""
    idx = None
    for i, (ts, _) in enumerate(points):
        if ts <= start:
            idx = i
    if idx is None or points[idx][0] < start - _BASIS_WINDOW:
        return None
    return points[idx:]


def _valid_manual(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return float(value)


def _valid_baseline(
    baseline: NettingBaseline | None, start: datetime, now_utc: datetime, tz: tzinfo
) -> NettingBaseline | None:
    """The baseline when finite, not negative and dated inside the period."""
    if baseline is None:
        return None
    kwh = _valid_manual(baseline.kwh)
    if kwh is None or not isinstance(baseline.on, date):
        return None
    if isinstance(baseline.on, datetime):
        return None
    if not _local_date(start, tz) <= baseline.on <= _local_date(now_utc, tz):
        return None
    return baseline


def _differs(a: float, b: float) -> bool:
    ref = max(abs(a), abs(b))
    return ref > 0 and abs(a - b) > MANUAL_DIFF_RATIO * ref


def _p90(values: list[float]) -> float:
    """Nearest-rank 90th percentile; 0.0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[math.ceil(0.9 * len(ordered)) - 1]


def _lower_bound(
    imp: list[StatPoint],
    exp: list[StatPoint],
    start: datetime,
    now_utc: datetime,
    tz: tzinfo,
) -> tuple[float, str, datetime | None, int, _Walk, _Walk]:
    """Return (bound, reason, covered_from, uncovered_days, imp_walk, exp_walk)."""
    imp_cov = [p for p in imp if p[0] >= start]
    exp_cov = [p for p in exp if p[0] >= start]
    empty = _Walk()
    if not imp_cov or not exp_cov:
        return 0.0, "no_row_at_period_start", None, 0, empty, empty
    covered_from = max(imp_cov[0][0], exp_cov[0][0])
    imp_cov = [p for p in imp_cov if p[0] >= covered_from]
    exp_cov = [p for p in exp_cov if p[0] >= covered_from]
    last = min(imp_cov[-1][0], exp_cov[-1][0])
    uncovered = (_local_date(covered_from, tz) - _local_date(start, tz)).days
    covered_days = (_local_date(last, tz) - _local_date(covered_from, tz)).days
    iw, ew = _walk(imp_cov, tz), _walk(exp_cov, tz)
    daily: dict[date, float] = defaultdict(float)
    for (_, v0), (t1, v1) in pairwise(exp_cov):
        if v1 > v0:
            daily[_local_date(t1, tz)] += v1 - v0
    typical_daily = _p90(list(daily.values()))
    net = iw.positive - ew.positive
    age_h = (now_utc - last).total_seconds() / 3600
    if covered_days < MIN_COVERED_DAYS:
        reason = "too_short"
    elif age_h > STALE_AFTER_H:
        reason = "stale"
    elif net < 0:
        reason = "negative"
    else:
        reason = "lower_bound_used"
    bound = 0.0
    if reason == "lower_bound_used":
        bound = max(0.0, net - uncovered * typical_daily)
    return bound, reason, covered_from, uncovered, iw, ew


def resolve_netting_headroom(
    import_points: Iterable[StatPoint],
    export_points: Iterable[StatPoint],
    now_utc: datetime,
    tz: tzinfo,
    period_start: tuple[int, int],
    manual_balance_kwh: float | None,
    ledger_ytd: LedgerYtd,
    baseline: NettingBaseline | None = None,
) -> NettingHeadroom:
    """Resolve the netting headroom (kWh, never negative) of the current period.

    Order: (1) statistics with a basis row; (2) manual balance, only when the
    statistics are missing or incomplete, preceded by a dated baseline plus the
    statistics delta since its date; (3) statistics lower bound; (4) a
    complete calendar-year ledger; (5) 0.
    """
    start, end = netting_period_bounds(now_utc, tz, period_start)
    imp = _sorted(import_points, now_utc)
    exp = _sorted(export_points, now_utc)
    lasts = [p[-1][0] for p in (imp, exp) if p]
    age_h = (
        max(0.0, (now_utc - min(lasts)).total_seconds() / 3600)
        if len(lasts) == 2
        else None
    )

    def result(headroom: float, source: Source, reliability: Reliability, **kw):
        base = {
            "lower_bound_kwh": 0.0,
            "covered_from": None,
            "uncovered_days": 0,
            "gap_days": 0,
            "reset_events": 0,
            "fallback_reason": None,
        }
        base.update(kw)
        return NettingHeadroom(
            headroom_kwh=max(0.0, headroom),
            reliability=reliability,
            source=source,
            period_start=start,
            period_end=end,
            last_row_age_h=age_h,
            **base,
        )

    if now_utc >= end:
        return result(0.0, "none", "unreliable", fallback_reason="period_ended")

    manual = _valid_manual(manual_balance_kwh)
    imp_slice = _basis_slice([p for p in imp if p[0] >= start - _BASIS_WINDOW], start)
    exp_slice = _basis_slice([p for p in exp if p[0] >= start - _BASIS_WINDOW], start)
    if imp_slice is not None and exp_slice is not None:
        iw, ew = _walk(imp_slice, tz), _walk(exp_slice, tz)
        headroom = max(0.0, iw.positive - ew.positive)
        reason = (
            "manual_differs"
            if manual is not None and _differs(headroom, manual)
            else None
        )
        return result(
            headroom,
            "statistics",
            "complete",
            covered_from=min(imp_slice[0][0], exp_slice[0][0]),
            gap_days=max(iw.gap_days, ew.gap_days),
            reset_events=iw.resets + ew.resets,
            fallback_reason=reason,
        )

    valid = _valid_baseline(baseline, start, now_utc, tz)
    if valid is not None:
        base_start = datetime(
            valid.on.year, valid.on.month, valid.on.day, tzinfo=tz
        ).astimezone(UTC)
        imp_rows = [p for p in imp if p[0] >= base_start]
        exp_rows = [p for p in exp if p[0] >= base_start]
        iw, ew = _walk(imp_rows, tz), _walk(exp_rows, tz)
        covered = bool(imp_rows and exp_rows) and (
            max(imp_rows[0][0], exp_rows[0][0]) - base_start <= _BASIS_WINDOW
        )
        fresh = age_h is not None and age_h <= STALE_AFTER_H
        no_gap = iw.gap_days == 0 and ew.gap_days == 0
        return result(
            valid.kwh + iw.positive - ew.positive,
            "baseline",
            "complete" if covered and fresh and no_gap else "partial_lower_bound",
            covered_from=(
                min(imp_rows[0][0], exp_rows[0][0]) if imp_rows and exp_rows else None
            ),
            gap_days=max(iw.gap_days, ew.gap_days),
            reset_events=iw.resets + ew.resets,
        )

    if manual is not None:
        return result(manual, "manual", "complete")

    bound, reason, covered_from, uncovered, iw, ew = _lower_bound(
        imp, exp, start, now_utc, tz
    )
    stats_kw = {
        "covered_from": covered_from,
        "uncovered_days": uncovered,
        "gap_days": max(iw.gap_days, ew.gap_days),
        "reset_events": iw.resets + ew.resets,
    }
    if bound > 0:
        return result(
            bound,
            "statistics_lower_bound",
            "partial_lower_bound",
            lower_bound_kwh=bound,
            fallback_reason=reason,
            **stats_kw,
        )

    ledger_ok = (
        period_start == (1, 1)
        and ledger_ytd.year == start.astimezone(tz).year
        and not ledger_ytd.partial_year
    )
    if ledger_ok:
        return result(
            ledger_ytd.import_kwh - ledger_ytd.export_kwh,
            "ledger",
            "complete",
            fallback_reason=reason,
        )
    return result(0.0, "none", "unreliable", fallback_reason=reason, **stats_kw)
