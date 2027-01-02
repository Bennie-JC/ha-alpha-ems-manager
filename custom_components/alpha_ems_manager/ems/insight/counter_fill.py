"""Counter-delta fill for one quarter of battery charge and discharge (pure).

Estimates the charge and discharge energy (kWh) of one quarter from the two
cumulative inverter energy counters, for quarters where the metered flow
register lost coverage (for example around a restart). Each direction is
computed independently and carries either a value or a reason, never both.
No Home Assistant import, no service call, no write.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

SOURCE_COUNTER_DELTA = "counter_delta"

REASON_MISSING = "counter_missing"
REASON_GAP = "counter_gap"
REASON_RESET = "counter_reset"

# A decrease up to this size between adjacent samples is resolution noise
# (the counters have 0.1 kWh resolution) and counts as equal.
RESET_TOLERANCE_KWH = 0.05
# Surrounding samples further apart than this make the interpolation unsafe.
MAX_BRACKET_SPAN = timedelta(minutes=45)


@dataclass(frozen=True)
class CounterFill:
    """Estimated kWh per direction, or a reason when it cannot be estimated."""

    charge_kwh: float | None
    discharge_kwh: float | None
    charge_reason: str | None
    discharge_reason: str | None
    source: str = SOURCE_COUNTER_DELTA
    #: Sub-reason per failed direction (``counter_missing`` / ``counter_gap`` /
    #: ``counter_reset``), kept when a caller folds the reason into a coarser
    #: token. ``None`` when no direction failed.
    detail: dict[str, str] | None = None


def _boundary(
    window: list[tuple[datetime, float]], at: datetime
) -> tuple[float | None, str | None]:
    """Interpolate the (monotone) window at ``at``."""
    before = None
    after = None
    for ts, value in window:
        if ts <= at:
            before = (ts, value)
        if ts >= at and after is None:
            after = (ts, value)
    if before is None or after is None:
        return None, REASON_GAP
    if after[0] - before[0] > MAX_BRACKET_SPAN:
        return None, REASON_GAP
    span = (after[0] - before[0]).total_seconds()
    if span <= 0:
        return before[1], None
    frac = (at - before[0]).total_seconds() / span
    return before[1] + (after[1] - before[1]) * frac, None


def _direction(
    samples: Sequence[tuple[datetime, float]] | None,
    start: datetime,
    end: datetime,
    metered: float | None,
) -> tuple[float | None, str | None]:
    if not samples or len(samples) < 2:
        return None, REASON_MISSING
    ordered = sorted(samples, key=lambda s: s[0])
    # Only the samples that bracket the quarter matter for reset checks.
    first = 0
    for i, (ts, _) in enumerate(ordered):
        if ts <= start:
            first = i
    last = len(ordered) - 1
    for i, (ts, _) in enumerate(ordered):
        if ts >= end:
            last = i
            break
    window = ordered[first : last + 1]
    cleaned: list[tuple[datetime, float]] = []
    for ts, raw in window:
        value = float(raw)
        if not math.isfinite(value):
            return None, REASON_RESET
        if cleaned:
            prev = cleaned[-1][1]
            if value < prev - RESET_TOLERANCE_KWH:
                return None, REASON_RESET
            value = max(value, prev)
        cleaned.append((ts, value))
    at_start, reason = _boundary(cleaned, start)
    if reason is not None:
        return None, reason
    at_end, reason = _boundary(cleaned, end)
    if reason is not None:
        return None, reason
    delta = at_end - at_start  # type: ignore[operator]
    if metered is not None:
        try:
            m = float(metered)
        except (TypeError, ValueError):
            m = 0.0
        if math.isfinite(m) and m > 0:
            delta -= m
    return max(delta, 0.0), None


def fill_quarter(
    charge_samples: Sequence[tuple[datetime, float]] | None,
    discharge_samples: Sequence[tuple[datetime, float]] | None,
    quarter_start: datetime,
    quarter_end: datetime,
    *,
    metered_charge_kwh: float | None = None,
    metered_discharge_kwh: float | None = None,
) -> CounterFill:
    """Estimate charge and discharge kWh of one quarter from the counters."""
    results = []
    for samples, metered in (
        (charge_samples, metered_charge_kwh),
        (discharge_samples, metered_discharge_kwh),
    ):
        try:
            results.append(_direction(samples, quarter_start, quarter_end, metered))
        except Exception:
            results.append((None, REASON_MISSING))
    (c_val, c_reason), (d_val, d_reason) = results
    detail = {
        name: reason
        for name, value, reason in (
            ("charge", c_val, c_reason),
            ("discharge", d_val, d_reason),
        )
        if value is None and reason
    }
    return CounterFill(c_val, d_val, c_reason, d_reason, detail=detail or None)
