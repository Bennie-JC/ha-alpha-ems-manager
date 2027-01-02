"""Persisted samples of cumulative inverter energy counters (pure).

A small buffer of ``(timestamp, value)`` per counter, so a restart in the
middle of a quarter still leaves the samples from before the restart. Later
code reads the samples to fill register gaps; nothing here plans, decides or
writes to a device.

Timestamps are timezone-aware and kept in UTC. Only finite, non-negative values
are stored. A sample whose value equals the last one is dropped while the last
sample is younger than ``DEDUPE_INTERVAL`` and lies in the same quarter hour
(the first sample of a quarter is always kept, as a boundary anchor). The
buffer is bounded in time (``MAX_AGE``) and in count (``MAX_SAMPLES`` per counter).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any, Final

#: Version of the persisted document.
VERSION: Final = 1
#: Samples older than this (against the newest sample) are dropped.
MAX_AGE: Final = timedelta(hours=6)
#: Hard cap per counter.
MAX_SAMPLES: Final = 200
#: An unchanged value is stored again only after this long.
DEDUPE_INTERVAL: Final = timedelta(minutes=15)


def _clean_value(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _quarter_of(ts: datetime) -> datetime:
    """Start of the UTC quarter hour that contains ``ts``."""
    return ts.replace(minute=ts.minute - ts.minute % 15, second=0, microsecond=0)


class CounterSamples:
    """Bounded per-counter sample buffer with a JSON round trip."""

    def __init__(self) -> None:
        self._data: dict[str, list[tuple[datetime, float]]] = {}

    def add(self, counter: str, ts: datetime, value: Any) -> bool:
        """Store a sample; return whether the buffer changed."""
        number = _clean_value(value)
        if number is None or not isinstance(ts, datetime) or ts.tzinfo is None:
            return False
        ts = ts.astimezone(UTC)
        rows = self._data.setdefault(counter, [])
        if rows:
            last_ts, last_value = rows[-1]
            if ts <= last_ts:
                return False
            if (
                number == last_value
                and ts - last_ts < DEDUPE_INTERVAL
                and _quarter_of(ts) == _quarter_of(last_ts)
            ):
                # Same quarter and unchanged: dropped. The first sample of a new
                # quarter is kept even when unchanged (quarter-boundary anchor).
                return False
        rows.append((ts, number))
        self._prune(rows)
        return True

    @staticmethod
    def _prune(rows: list[tuple[datetime, float]]) -> None:
        cutoff = rows[-1][0] - MAX_AGE
        while rows and rows[0][0] < cutoff:
            rows.pop(0)
        del rows[: max(0, len(rows) - MAX_SAMPLES)]

    def samples(self, counter: str) -> list[tuple[datetime, float]]:
        """Return the samples of one counter, oldest first (a copy)."""
        return list(self._data.get(counter, ()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": VERSION,
            "counters": {
                name: [[ts.isoformat(), value] for ts, value in rows]
                for name, rows in self._data.items()
                if rows
            },
        }

    @classmethod
    def from_dict(cls, raw: Any) -> CounterSamples:
        """Rebuild from a stored document; malformed input gives an empty buffer."""
        result = cls()
        try:
            if not isinstance(raw, dict) or raw.get("v") != VERSION:
                return cls()
            counters = raw.get("counters")
            if not isinstance(counters, dict):
                return cls()
            for name, rows in counters.items():
                if not isinstance(name, str) or not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, (list, tuple)) or len(row) != 2:
                        continue
                    try:
                        ts = datetime.fromisoformat(row[0])
                    except (TypeError, ValueError):
                        continue
                    result.add(name, ts, row[1])
        except Exception:
            return cls()
        return result
