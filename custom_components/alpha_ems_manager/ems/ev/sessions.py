"""Learned EV charge sessions: pure records, run folding and bounded storage form.

No Home Assistant imports. A session is one closed charging run folded from the
registered EV energy (kWh per fixed interval). The record keeps only what a
multi-year pattern needs: start time, weekday, start hour, kWh, peak kW and a
season key. The list is bounded and pruning keeps the newest sessions.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

#: Most sessions kept (the newest by start time).
MAX_SESSIONS: Final = 1000
#: A run shorter than this adds nothing but noise.
MIN_SESSION_KWH: Final = 0.1
#: An interval at or above this energy rate (kW) counts as charging.
MIN_CHARGING_KW: Final = 0.5

_SEASONS: Final = (
    "winter",
    "winter",
    "spring",
    "spring",
    "spring",
    "summer",
    "summer",
    "summer",
    "autumn",
    "autumn",
    "autumn",
    "winter",
)


def season_key(moment: datetime) -> str:
    """Meteorological season of ``moment`` (winter is Dec to Feb)."""
    return _SEASONS[moment.month - 1]


@dataclass(frozen=True)
class ChargeSession:
    """One closed charging run."""

    start: datetime
    weekday: int
    start_hour: int
    kwh: float
    peak_kw: float
    season: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "weekday": self.weekday,
            "start_hour": self.start_hour,
            "kwh": round(self.kwh, 3),
            "peak_kw": round(self.peak_kw, 3),
            "season": self.season,
        }


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def session_from_dict(raw: Any) -> ChargeSession | None:
    """A session from a stored dict, or None when unusable.

    Older payloads may lack ``weekday``, ``start_hour``, ``peak_kw`` or
    ``season``: they are derived from ``start`` (peak falls back to 0).
    """
    if not isinstance(raw, Mapping):
        return None
    try:
        start = datetime.fromisoformat(str(raw["start"]))
    except (KeyError, ValueError):
        return None
    kwh = _finite(raw.get("kwh"))
    if kwh is None:
        return None
    weekday = raw.get("weekday")
    if (
        not isinstance(weekday, int)
        or isinstance(weekday, bool)
        or not 0 <= weekday <= 6
    ):
        weekday = start.weekday()
    hour = raw.get("start_hour")
    if not isinstance(hour, int) or isinstance(hour, bool) or not 0 <= hour <= 23:
        hour = start.hour
    season = raw.get("season")
    if not isinstance(season, str) or not season:
        season = season_key(start)
    return ChargeSession(
        start, weekday, hour, kwh, _finite(raw.get("peak_kw")) or 0.0, season
    )


def prune_sessions(
    sessions: Iterable[ChargeSession], limit: int = MAX_SESSIONS
) -> list[ChargeSession]:
    """Distinct sessions (by start), oldest first, keeping the newest ``limit``."""
    by_start: dict[str, ChargeSession] = {}
    for item in sessions:
        by_start[item.start.isoformat()] = item
    ordered = sorted(by_start.values(), key=lambda s: s.start)
    return ordered[-limit:] if limit > 0 else []


def fold_sessions(
    samples: Sequence[tuple[datetime, float]],
    interval: timedelta,
    *,
    min_kw: float = MIN_CHARGING_KW,
    min_kwh: float = MIN_SESSION_KWH,
) -> list[ChargeSession]:
    """Fold ``(interval start, kWh in that interval)`` samples into sessions.

    A run is consecutive samples (no gap longer than ``interval``) whose rate
    is at least ``min_kw``. The run still open at the last sample is not
    closed, so it is returned by a later call once more data arrived.
    """
    hours = interval.total_seconds() / 3600.0
    if hours <= 0:
        return []
    ordered = sorted(samples, key=lambda s: s[0])
    out: list[ChargeSession] = []
    run: list[tuple[datetime, float]] = []

    def close() -> None:
        total = sum(k for _, k in run)
        if run and total >= min_kwh:
            start = run[0][0]
            out.append(
                ChargeSession(
                    start,
                    start.weekday(),
                    start.hour,
                    total,
                    max(k for _, k in run) / hours,
                    season_key(start),
                )
            )
        run.clear()

    for moment, kwh in ordered:
        value = _finite(kwh)
        charging = value is not None and value / hours >= min_kw
        if run and moment - run[-1][0] > interval:
            close()
        if charging and value is not None:
            run.append((moment, value))
        else:
            close()
    # The trailing run may still be charging: leave it open.
    if run and ordered and ordered[-1][0] == run[-1][0]:
        run.clear()
    else:
        close()
    return out


def sessions_to_payload(sessions: Iterable[ChargeSession]) -> dict[str, Any]:
    return {"sessions": [s.to_dict() for s in prune_sessions(sessions)]}


def sessions_from_payload(raw: Any) -> list[ChargeSession]:
    """Sessions of a stored payload: a dict with ``sessions`` or a bare list."""
    items = raw.get("sessions") if isinstance(raw, Mapping) else raw
    if not isinstance(items, (list, tuple)):
        return []
    return prune_sessions(s for s in map(session_from_dict, items) if s is not None)
