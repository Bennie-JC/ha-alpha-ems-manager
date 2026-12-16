"""Normalized day-ahead price types shared by the price parsers.

This module imports nothing from Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from .quarters import market_day_quarters


@dataclass(frozen=True)
class PriceDay:
    """Prices of one market day, keyed by UTC quarter start, in EUR/kWh.

    ``complete`` is True only when every quarter of the market day has a price
    and no entry was rejected. ``reason`` explains an incomplete result.
    ``resolution`` is ``quarter`` (published quarter prices) or ``hour`` (an
    hourly value spread over four equal quarters).
    """

    day: date
    source: str
    prices: tuple[tuple[datetime, float], ...]
    complete: bool
    reason: str | None = None
    resolution: str = "quarter"


def build_price_day(
    day: date,
    source: str,
    points: dict[datetime, float],
    problems: list[str],
) -> PriceDay:
    """Build a ``PriceDay`` from accepted points (UTC start -> EUR/kWh).

    Points outside the market day are dropped. Missing quarters and any
    ``problems`` collected by the caller make the result incomplete.
    """
    expected = market_day_quarters(day)
    prices = tuple((q, points[q]) for q in expected if q in points)
    reasons = list(problems)
    missing = len(expected) - len(prices)
    if missing:
        reasons.append(f"missing {missing} of {len(expected)} quarters")
    return PriceDay(
        day=day,
        source=source,
        prices=prices,
        complete=not reasons,
        reason="; ".join(reasons) if reasons else None,
    )


def error_price_day(day: date, source: str, reason: str) -> PriceDay:
    """Return an empty, incomplete result for an unusable document."""
    return PriceDay(day=day, source=source, prices=(), complete=False, reason=reason)
