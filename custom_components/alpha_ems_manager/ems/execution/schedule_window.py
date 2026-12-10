"""Pure evaluation of inverter charge/discharge time windows.

No Home Assistant import. Windows are ``(start, stop)`` wall-clock pairs
compared with the local time of ``now``; the caller passes a local-aware
``now``. Start is inclusive, stop is exclusive, ``start > stop`` wraps
midnight and ``start == stop`` is an empty window.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, time


def schedule_window_active(
    enabled: bool,
    windows: Sequence[tuple[time, time]],
    now: datetime,
) -> bool:
    """Return True when ``enabled`` and ``now`` falls inside any window."""
    if not enabled:
        return False
    current = now.time().replace(tzinfo=None)
    for start, stop in windows:
        start = start.replace(tzinfo=None)
        stop = stop.replace(tzinfo=None)
        if start < stop:
            if start <= current < stop:
                return True
        elif start > stop and (current >= start or current < stop):
            return True
    return False
