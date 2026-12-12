"""Pure price-source selection with a cross-source plausibility check.

Sources are tried in order; the first complete, valid day wins. A second
complete source is only used to flag deviations, never to change the prices.
Fetching is injected, so this module performs no I/O and imports nothing from
Home Assistant.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from .quarters import quarters_in_day
from .types import PriceDay

# Proposed thresholds from one live observation; kept as constants for tuning.
DEFAULT_TOLERANCE_EUR_KWH = 0.005
DEFAULT_MAX_DEVIATING_SHARE = 0.05
MIN_PLAUSIBLE_EUR_KWH = -1.0
MAX_PLAUSIBLE_EUR_KWH = 5.0

STATUS_OK = "ok"
STATUS_DEVIATION = "deviation"
STATUS_UNCHECKED = "unchecked"

FetchPrices = Callable[[date], PriceDay]


@dataclass(frozen=True)
class Attempt:
    """Outcome of trying one source."""

    source: str
    ok: bool
    reason: str | None = None


@dataclass(frozen=True)
class Plausibility:
    """Result of comparing the chosen day with a second source."""

    status: str
    deviating_quarters: int = 0
    max_abs_diff: float = 0.0
    compared_with: str | None = None


@dataclass(frozen=True)
class Selection:
    """Chosen day (or None), every attempt made, and the plausibility flag."""

    day: PriceDay | None
    attempts: tuple[Attempt, ...]
    plausibility: Plausibility


def validate_price_day(day: date, price_day: PriceDay) -> str | None:
    """Return why ``price_day`` is unusable, or None when it is valid."""
    if not price_day.complete:
        return price_day.reason or "incomplete day"
    expected = quarters_in_day(day)
    if len(price_day.prices) != expected:
        return f"expected {expected} quarters, got {len(price_day.prices)}"
    for start, value in price_day.prices:
        if not math.isfinite(value):
            return f"non-finite value at {start.isoformat()}"
        if not MIN_PLAUSIBLE_EUR_KWH <= value <= MAX_PLAUSIBLE_EUR_KWH:
            return f"value {value} at {start.isoformat()} outside plausible range"
    return None


def compare_days(
    primary: PriceDay,
    other: PriceDay,
    tolerance_eur_kwh: float = DEFAULT_TOLERANCE_EUR_KWH,
    max_deviating_share: float = DEFAULT_MAX_DEVIATING_SHARE,
) -> Plausibility:
    """Compare two valid days per UTC quarter and flag a deviation."""
    other_prices = dict(other.prices)
    compared = 0
    deviating = 0
    max_diff = 0.0
    for start, value in primary.prices:
        if start not in other_prices:
            continue
        compared += 1
        diff = abs(value - other_prices[start])
        max_diff = max(max_diff, diff)
        if diff > tolerance_eur_kwh:
            deviating += 1
    if compared == 0:
        return Plausibility(STATUS_UNCHECKED, compared_with=other.source)
    status = (
        STATUS_DEVIATION if deviating / compared > max_deviating_share else STATUS_OK
    )
    return Plausibility(status, deviating, max_diff, other.source)


def select_prices(
    day: date,
    sources: Sequence[tuple[str, FetchPrices]],
    tolerance_eur_kwh: float = DEFAULT_TOLERANCE_EUR_KWH,
    max_deviating_share: float = DEFAULT_MAX_DEVIATING_SHARE,
) -> Selection:
    """Pick the first valid day in source order and cross-check one more source."""
    attempts: list[Attempt] = []
    chosen: PriceDay | None = None
    plausibility = Plausibility(STATUS_UNCHECKED)
    for name, fetch in sources:
        try:
            price_day = fetch(day)
        except Exception as err:  # any fetch failure falls back to the next source
            attempts.append(Attempt(name, False, f"fetch failed: {err}"))
            continue
        reason = validate_price_day(day, price_day)
        if reason is not None:
            attempts.append(Attempt(name, False, reason))
            continue
        attempts.append(Attempt(name, True))
        if chosen is None:
            chosen = price_day
            continue
        plausibility = compare_days(
            chosen, price_day, tolerance_eur_kwh, max_deviating_share
        )
        break
    return Selection(chosen, tuple(attempts), plausibility)
