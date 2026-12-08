"""Solve-time statistics over a rolling window (pure, no Home Assistant)."""

from __future__ import annotations

import math
from collections import deque
from typing import Any

STATUS_OK = "ok"
STATUS_TIMEOUT = "timeout"
STATUS_ERROR = "error"
STATUSES = (STATUS_OK, STATUS_TIMEOUT, STATUS_ERROR)


def _nearest_rank(sorted_values: list[float], pct: float) -> float:
    """Nearest-rank percentile of a non-empty ascending list."""
    rank = max(1, math.ceil(pct / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


class SolveTimings:
    """Ring buffer of solve durations with nearest-rank p50/p95."""

    def __init__(self, maxlen: int = 288) -> None:
        if maxlen < 1:
            raise ValueError("maxlen must be >= 1")
        self._entries: deque[tuple[float, str]] = deque(maxlen=maxlen)

    def record(self, ms: float, status: str = STATUS_OK) -> None:
        """Record one solve; the oldest entry is dropped beyond maxlen."""
        if status not in STATUSES:
            raise ValueError(f"unknown status: {status!r}")
        if not math.isfinite(ms) or ms < 0:
            raise ValueError("ms must be a finite, non-negative number")
        self._entries.append((float(ms), status))

    def summary(self) -> dict[str, Any]:
        """Return count, p50/p95/max in ms and non-ok counts for the window."""
        count = len(self._entries)
        timeouts = sum(1 for _, s in self._entries if s == STATUS_TIMEOUT)
        errors = sum(1 for _, s in self._entries if s == STATUS_ERROR)
        if count == 0:
            return {
                "count": 0,
                "p50_ms": None,
                "p95_ms": None,
                "max_ms": None,
                "timeouts": 0,
                "errors": 0,
            }
        values = sorted(ms for ms, _ in self._entries)
        return {
            "count": count,
            "p50_ms": _nearest_rank(values, 50),
            "p95_ms": _nearest_rank(values, 95),
            "max_ms": values[-1],
            "timeouts": timeouts,
            "errors": errors,
        }
