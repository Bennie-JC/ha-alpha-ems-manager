"""Ring buffer of observed outdoor temperature (pure, hourly means).

Samples arrive at quarter boundaries. An hour value is the mean of its samples
when at least ``MIN_SAMPLES`` of the four quarters were readable, else ``None``
(a gap is never 0). Only closed hours are exposed; the open hour's samples ride
along in the state so a restart does not lose them. Capacity is 35 days.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

CAPACITY_HOURS = 35 * 24
MIN_SAMPLES = 2
_HOUR = timedelta(hours=1)


def _hour_of(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


class ObsBuffer:
    """Hourly outdoor temperature, oldest dropped beyond 840 hours."""

    def __init__(self) -> None:
        self._closed: dict[datetime, float | None] = {}
        self._open_hour: datetime | None = None
        self._samples: dict[int, float] = {}
        #: Number of hours closed since construction (callers detect a close).
        self.hours_closed = 0

    def add(self, time: datetime, temperature_c: float | None) -> None:
        """Record one quarter-boundary sample; ``None`` marks an unreadable one."""
        hour = _hour_of(time)
        if self._open_hour is not None and hour < self._open_hour:
            return
        if self._open_hour is not None and hour > self._open_hour:
            self._close_open_hour()
        if self._open_hour is None:
            self._open_hour = hour
        value = _finite(temperature_c)
        if value is not None:
            self._samples[_hour_index(time)] = value

    def _close_open_hour(self) -> None:
        assert self._open_hour is not None
        values = list(self._samples.values())
        self._closed[self._open_hour] = (
            sum(values) / len(values) if len(values) >= MIN_SAMPLES else None
        )
        self._open_hour = None
        self._samples = {}
        self.hours_closed += 1
        newest = max(self._closed)
        floor = newest - (CAPACITY_HOURS - 1) * _HOUR
        for key in [k for k in self._closed if k < floor]:
            del self._closed[key]

    def hourly(self) -> list[tuple[datetime, float | None]]:
        """Closed hours, oldest first, gaps filled with ``None``."""
        if not self._closed:
            return []
        start, end = min(self._closed), max(self._closed)
        out: list[tuple[datetime, float | None]] = []
        hour = start
        while hour <= end:
            out.append((hour, self._closed.get(hour)))
            hour += _HOUR
        return out

    def to_state(self) -> dict[str, Any]:
        rows = self.hourly()
        state: dict[str, Any] = {
            "start": rows[0][0].isoformat() if rows else None,
            "hourly": [value for _, value in rows],
        }
        if self._open_hour is not None:
            state["open"] = {
                "hour": self._open_hour.isoformat(),
                "samples": {str(k): v for k, v in self._samples.items()},
            }
        return state

    @classmethod
    def from_state(cls, state: Any) -> ObsBuffer:
        """Rebuild from ``to_state``; corrupt input gives an empty buffer."""
        buf = cls()
        try:
            buf._load(state)
        except Exception:
            return cls()
        return buf

    def _load(self, state: Any) -> None:
        if not isinstance(state, dict):
            return
        closed: dict[datetime, float | None] = {}
        if state.get("start"):
            start = _hour_of(datetime.fromisoformat(state["start"]))
            hourly = state["hourly"]
            if not isinstance(hourly, list):
                raise ValueError("hourly")
            closed = {start + i * _HOUR: _finite(v) for i, v in enumerate(hourly)}
        opened = state.get("open")
        open_hour = None
        samples: dict[int, float] = {}
        if opened is not None:
            open_hour = _hour_of(datetime.fromisoformat(opened["hour"]))
            for key, value in opened["samples"].items():
                number = _finite(value)
                if number is not None:
                    samples[int(key)] = number
        self._closed = dict(sorted(closed.items())[-CAPACITY_HOURS:])
        self._open_hour = open_hour
        self._samples = samples


def _hour_index(moment: datetime) -> int:
    """Quarter index inside the hour (0-3); a repeat sample overwrites."""
    return moment.minute // 15


def obs_summary(buf: ObsBuffer, now: datetime) -> dict[str, Any]:
    """Counts and ages only (no values) to diagnose an empty temperature history.

    The last sample time is the newest readable quarter boundary: from the open
    hour when it holds samples, else the last quarter of the newest closed hour
    that has a value.
    """
    rows = buf.hourly()
    with_value = [hour for hour, value in rows if value is not None]
    last = None
    if buf._open_hour is not None and buf._samples:
        last = buf._open_hour + timedelta(minutes=15 * max(buf._samples))
    elif with_value:
        last = with_value[-1] + timedelta(minutes=45)
    age = None if last is None else max(0, round((now - last).total_seconds() / 60.0))
    return {
        "obs_hours_closed": len(rows),
        "obs_hours_with_value": len(with_value),
        "obs_last_sample_age_min": age,
        "obs_open_hour_samples": len(buf._samples),
    }
