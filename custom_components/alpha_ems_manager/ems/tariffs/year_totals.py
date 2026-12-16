"""Year-to-date grid import and export totals (pure, no Home Assistant).

Recorder statistics win; the ledger's year-to-date counters are the fallback.
A user-entered balance (2026 only) replaces a partial or foreign-year ledger.
Statistics rows are hourly, so the nearest point at or before the local
1 January start is used as the baseline; energy between that point and the
start is attributed to the year (at most one statistics hour).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import Literal, Protocol

from .netting_cap import year_key

StatPoint = tuple[datetime, float]

#: The only local year in which a manually entered balance is accepted.
MANUAL_BALANCE_YEAR = 2026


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
    source: Literal["statistics", "ledger", "manual"]
    partial_year: bool
    import_reason: str = "ok"
    export_reason: str = "ok"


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


def _reason(configured: bool, points: Sequence[StatPoint], total: float | None) -> str:
    """Why a meter's statistics were (not) used: a fixed label.

    ``no_statistics`` covers an empty list, which also stands for no recorder
    and a read error: the reader cannot tell these apart.
    """
    if not configured:
        return "not_configured"
    if not points:
        return "no_statistics"
    return "ok" if total is not None else "no_row_at_year_start"


def resolve_year_totals(
    import_points: Iterable[StatPoint],
    export_points: Iterable[StatPoint],
    ledger_ytd: LedgerYtd,
    now_utc: datetime,
    tz: tzinfo,
    *,
    import_configured: bool = True,
    export_configured: bool = True,
    manual_balance_kwh: float | None = None,
) -> YearTotals:
    """Resolve year-to-date import and export totals.

    Priority: (1) statistics for both meters; (2) a complete ledger of the
    current year; (3) ``manual_balance_kwh`` (import minus export, 0 or more),
    only in local year 2026 and when the ledger is partial or of another year;
    (4) the partial ledger (zeros and partial when it belongs to another year).
    """
    start = year_start_utc(now_utc, tz)
    import_list = list(import_points)
    export_list = list(export_points)
    imp = _positive_delta_sum(import_list, start, now_utc)
    exp = _positive_delta_sum(export_list, start, now_utc)
    imp_reason = _reason(import_configured, import_list, imp)
    exp_reason = _reason(export_configured, export_list, exp)
    if imp is not None and exp is not None:
        return YearTotals(imp, exp, "statistics", False, imp_reason, exp_reason)
    year = year_key(now_utc, tz)
    ledger_current = ledger_ytd.year == year
    if ledger_current and not ledger_ytd.partial_year:
        return YearTotals(
            ledger_ytd.import_kwh,
            ledger_ytd.export_kwh,
            "ledger",
            False,
            imp_reason,
            exp_reason,
        )
    if (
        year == MANUAL_BALANCE_YEAR
        and isinstance(manual_balance_kwh, (int, float))
        and not isinstance(manual_balance_kwh, bool)
        and math.isfinite(manual_balance_kwh)
        and manual_balance_kwh >= 0
    ):
        return YearTotals(
            float(manual_balance_kwh), 0.0, "manual", False, imp_reason, exp_reason
        )
    if ledger_current:
        return YearTotals(
            ledger_ytd.import_kwh,
            ledger_ytd.export_kwh,
            "ledger",
            ledger_ytd.partial_year,
            imp_reason,
            exp_reason,
        )
    return YearTotals(0.0, 0.0, "ledger", True, imp_reason, exp_reason)
