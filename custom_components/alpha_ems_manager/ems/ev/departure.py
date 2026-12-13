"""Next departure from a per-weekday table (pure, DST-correct)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta

from ..planner.ev_inputs import departure_step

_STEP = timedelta(minutes=15)


def next_departure(
    now: datetime,
    weekday_times: Mapping[int, time | None],
    steps: int = 96,
    step: timedelta = _STEP,
) -> int | None:
    """Steps from the quarter containing ``now`` to the next departure.

    ``weekday_times`` maps weekday (Monday=0) to a local time or ``None``.
    Returns ``None`` when no weekday has a time or ``now`` is naive. The result
    is clamped to ``0..steps``; a departure beyond the horizon gives ``steps``.
    """
    if now.tzinfo is None:
        return None
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        t = weekday_times.get(day.weekday())
        if not isinstance(t, time):
            continue
        candidate = datetime.combine(day, t, tzinfo=now.tzinfo)
        if candidate <= now:
            continue
        if offset == 0:
            return departure_step(now, t, steps, step)
        return _steps_to(now, candidate, steps, step)
    return None


def _steps_to(now: datetime, when: datetime, steps: int, step: timedelta) -> int:
    """Steps from the quarter containing ``now`` to ``when`` (UTC distance)."""
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % step
    delta = when.astimezone(UTC) - first
    return max(0, min(steps, math.ceil(delta / step)))
