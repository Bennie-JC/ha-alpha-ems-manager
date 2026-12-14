"""Year-to-date grid import and export totals (pure, no Home Assistant).

Recorder statistics win; the ledger's year-to-date counters are the fallback.
Statistics rows are hourly, so the nearest point at or before the local
1 January start is used as the baseline; energy between that point and the
start is attributed to the year (at most one statistics hour).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Literal, Protocol

from .netting_cap import year_key

StatPoint = tuple[datetime, float]


class LedgerYtd(Protocol):
    """Shape of the ledger's ``NettingYtd`` counters."""

    year: int | None
    import_kwh: float
    export_kwh: float
    partial_year: bool


@dataclass(frozen=True)
class YearTotals:
    """Year-to-date totals; ``source`` is never mixed between the two meters."""

    import_kwh: float
    export_kwh: float
    source: Literal["statistics", "ledger"]
    partial_year: bool


def year_start_utc(now_utc: datetime, tz: tzinfo) -> datetime:
    """Return the local 1 January 00:00 of ``now_utc``'s local year, in UTC."""
    year = year_key(now_utc, tz)
    return datetime(year, 1, 1, tzinfo=tz).astimezone(UTC)


def _positive_delta_sum(
    points: Iterable[StatPoint], start_utc: datetime, now_utc: datetime
) -> float | None:
    """Sum positive deltas from the baseline point; None if not resolvable."""
    ordered: Sequence[StatPoint] = sorted(
        (p for p in points if p[0] <= now_utc), key=lambda p: p[0]
    )
    base_idx = None
    for i, (ts, _) in enumerate(ordered):
        if ts <= start_utc:
            base_idx = i
    if base_idx is None:
        return None
    if not any(ts >= start_utc for ts, _ in ordered[base_idx:]):
        return None
    total = 0.0
    prev = ordered[base_idx][1]
    for _, value in ordered[base_idx + 1 :]:
        delta = value - prev
        if delta > 0:
            total += delta
        prev = value
    return total


def resolve_year_totals(
    import_points: Iterable[StatPoint],
    export_points: Iterable[StatPoint],
    ledger_ytd: LedgerYtd,
    now_utc: datetime,
    tz: tzinfo,
) -> YearTotals:
    """Resolve year-to-date import and export totals.

    Statistics are used when both meters cover the local year start;
    otherwise the ledger counters are returned (zeros and partial when the
    ledger belongs to another year).
    """
    start = year_start_utc(now_utc, tz)
    imp = _positive_delta_sum(import_points, start, now_utc)
    exp = _positive_delta_sum(export_points, start, now_utc)
    if imp is not None and exp is not None:
        return YearTotals(imp, exp, "statistics", False)
    if ledger_ytd.year == year_key(now_utc, tz):
        return YearTotals(
            ledger_ytd.import_kwh,
            ledger_ytd.export_kwh,
            "ledger",
            ledger_ytd.partial_year,
        )
    return YearTotals(0.0, 0.0, "ledger", True)
