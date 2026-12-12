"""Ring buffer of observed indoor temperature and airco power (pure, hourly means).

Feeds the later thermal RC fit. Samples arrive at quarter boundaries. Each
series of an hour is the mean of its samples when at least ``MIN_SAMPLES`` of
the four quarters were readable, else ``None`` (a gap is never 0). Only closed
hours are exposed; the open hour's samples ride along in the state so a restart
does not lose them. Capacity is 14 days.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

CAPACITY_HOURS = 14 * 24
MIN_SAMPLES = 2
_HOUR = timedelta(hours=1)

Row = tuple[datetime, float | None, float | None]


def _hour_of(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _mean(samples: dict[int, float]) -> float | None:
    if len(samples) < MIN_SAMPLES:
        return None
    return sum(samples.values()) / len(samples)


def _load_samples(raw: Any) -> dict[int, float]:
    out: dict[int, float] = {}
    for key, value in raw.items():
        number = _finite(value)
        if number is not None:
            out[int(key)] = number
    return out


class IndoorBuffer:
    """Hourly indoor temperature (°C) and mean airco power (kW), 14 days."""

    def __init__(self) -> None:
        self._closed: dict[datetime, tuple[float | None, float | None]] = {}
        self._open_hour: datetime | None = None
        self._indoor: dict[int, float] = {}
        self._airco: dict[int, float] = {}
        #: Number of hours closed since construction (callers detect a close).
        self.hours_closed = 0

    def add(
        self, time: datetime, indoor_c: float | None, airco_kw: float | None
    ) -> None:
        """Record one quarter-boundary sample; ``None`` marks an unreadable one."""
        hour = _hour_of(time)
        if self._open_hour is not None and hour < self._open_hour:
            return
        if self._open_hour is not None and hour > self._open_hour:
            self._close_open_hour()
        if self._open_hour is None:
            self._open_hour = hour
        quarter = time.minute // 15
        indoor = _finite(indoor_c)
        if indoor is not None:
            self._indoor[quarter] = indoor
        airco = _finite(airco_kw)
        if airco is not None:
            self._airco[quarter] = airco

    def _close_open_hour(self) -> None:
        assert self._open_hour is not None
        self._closed[self._open_hour] = (_mean(self._indoor), _mean(self._airco))
        self._open_hour = None
        self._indoor = {}
        self._airco = {}
        self.hours_closed += 1
        floor = max(self._closed) - (CAPACITY_HOURS - 1) * _HOUR
        for key in [k for k in self._closed if k < floor]:
            del self._closed[key]

    def hourly(self) -> list[Row]:
        """Closed hours ``(hour, indoor_c, airco_kw)``, oldest first, gaps ``None``."""
        if not self._closed:
            return []
        out: list[Row] = []
        hour, end = min(self._closed), max(self._closed)
        while hour <= end:
            indoor, airco = self._closed.get(hour, (None, None))
            out.append((hour, indoor, airco))
            hour += _HOUR
        return out

    def to_state(self) -> dict[str, Any]:
        rows = self.hourly()
        state: dict[str, Any] = {
            "start": rows[0][0].isoformat() if rows else None,
            "indoor": [r[1] for r in rows],
            "airco_kw": [r[2] for r in rows],
        }
        if self._open_hour is not None:
            state["open"] = {
                "hour": self._open_hour.isoformat(),
                "indoor": {str(k): v for k, v in self._indoor.items()},
                "airco_kw": {str(k): v for k, v in self._airco.items()},
            }
        return state

    @classmethod
    def from_state(cls, state: Any) -> IndoorBuffer:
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
        closed: dict[datetime, tuple[float | None, float | None]] = {}
        if state.get("start"):
            start = _hour_of(datetime.fromisoformat(state["start"]))
            indoor, airco = state["indoor"], state["airco_kw"]
            if (
                not isinstance(indoor, list)
                or not isinstance(airco, list)
                or len(indoor) != len(airco)
            ):
                raise ValueError("series")
            closed = {
                start + i * _HOUR: (_finite(a), _finite(b))
                for i, (a, b) in enumerate(zip(indoor, airco, strict=True))
            }
        opened = state.get("open")
        open_hour = None
        indoor_s: dict[int, float] = {}
        airco_s: dict[int, float] = {}
        if opened is not None:
            open_hour = _hour_of(datetime.fromisoformat(opened["hour"]))
            indoor_s = _load_samples(opened["indoor"])
            airco_s = _load_samples(opened["airco_kw"])
        self._closed = dict(sorted(closed.items())[-CAPACITY_HOURS:])
        self._open_hour = open_hour
        self._indoor = indoor_s
        self._airco = airco_s
