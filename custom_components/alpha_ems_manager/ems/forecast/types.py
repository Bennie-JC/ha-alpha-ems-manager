"""Forecast series types with P10/P50/P90 and a causality check (pure Python)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

STEP_MINUTES = 15

# A timestamp (timezone-aware) and a value in kWh per quarter.
Sample = tuple[datetime, float]
# Samples sorted ascending by timestamp.
History = Sequence[Sample]


def _require_aware(name: str, value: datetime) -> None:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class ForecastSeries:
    """Quarter-hour forecast with P10/P50/P90, issued at ``issued_at``."""

    issued_at: datetime
    start: datetime
    step_minutes: int
    p10: tuple[float, ...]
    p50: tuple[float, ...]
    p90: tuple[float, ...]

    def __post_init__(self) -> None:
        _require_aware("issued_at", self.issued_at)
        _require_aware("start", self.start)
        if self.step_minutes != STEP_MINUTES:
            raise ValueError(f"step_minutes must be {STEP_MINUTES}")
        if not len(self.p10) == len(self.p50) == len(self.p90):
            raise ValueError("p10, p50 and p90 must have equal length")
        for lo, mid, hi in zip(self.p10, self.p50, self.p90, strict=True):
            if not lo <= mid <= hi:
                raise ValueError("percentiles must satisfy p10 <= p50 <= p90")


class Forecaster(Protocol):
    """Builds a forecast from history; must only use samples before issued_at."""

    def forecast(
        self, history: History, issued_at: datetime, horizon_steps: int
    ) -> ForecastSeries: ...


def assert_causal(
    forecaster: Forecaster,
    history: History,
    issued_at: datetime,
    horizon_steps: int,
) -> None:
    """Assert that the forecast does not depend on samples at or after issued_at.

    Runs the forecaster on the past only, then on the full history plus
    synthetic future samples (added when the history holds none).
    """
    _require_aware("issued_at", issued_at)
    past = [s for s in history if s[0] < issued_at]
    future = [s for s in history if s[0] >= issued_at]
    if not future:
        step = timedelta(minutes=STEP_MINUTES)
        future = [(issued_at + i * step, 1.0e6 + i) for i in range(horizon_steps + 1)]
    baseline = forecaster.forecast(past, issued_at, horizon_steps)
    with_future = forecaster.forecast([*past, *future], issued_at, horizon_steps)
    if baseline != with_future:
        raise AssertionError("forecast depends on samples at or after issued_at")
