"""Plausibility check for an own-engine price series.

Pure: no Home Assistant imports. The own engine leads the price path only while
its series passes this check; a rejected series hands the day back to the
Frank Quarter Prices fallback. Bounds are neutral defaults in EUR/kWh.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

#: Wholesale price bounds (EUR/kWh) outside which a quarter is not believed.
PRICE_MIN_EUR_KWH = -1.0
PRICE_MAX_EUR_KWH = 3.0
QUARTER = timedelta(minutes=15)

REASON_EMPTY = "empty"
REASON_OUT_OF_BOUNDS = "out_of_bounds"
REASON_GAP = "gap"
REASON_SHORT_HORIZON = "short_horizon"
REASON_STALE = "stale"


@dataclass(frozen=True)
class PlausibilityResult:
    """Outcome of the check: ``ok`` and, when not ok, the first reason."""

    ok: bool
    reason: str | None = None


def price_plausibility(
    series: Iterable[tuple[datetime, float]],
    *,
    now: datetime,
    horizon: datetime,
    min_price: float = PRICE_MIN_EUR_KWH,
    max_price: float = PRICE_MAX_EUR_KWH,
) -> PlausibilityResult:
    """Judge a series of (quarter start, EUR/kWh) rows.

    Rejected when it is empty, holds a price outside the bounds, has a gap
    between consecutive quarters, ends at or before ``now`` (stale), or ends
    before ``horizon`` (short).
    """
    rows = sorted(series)
    if not rows:
        return PlausibilityResult(False, REASON_EMPTY)
    for _, price in rows:
        if not min_price <= price <= max_price:
            return PlausibilityResult(False, REASON_OUT_OF_BOUNDS)
    for (a, _), (b, _) in pairwise(rows):
        if b - a != QUARTER:
            return PlausibilityResult(False, REASON_GAP)
    end = rows[-1][0] + QUARTER
    if end <= now:
        return PlausibilityResult(False, REASON_STALE)
    if end < horizon:
        return PlausibilityResult(False, REASON_SHORT_HORIZON)
    return PlausibilityResult(True)
