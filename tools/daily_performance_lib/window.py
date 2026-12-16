"""The 24 h window (17:00-17:00 Europe/Amsterdam) and its quarter grid."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
STEP_H = 0.25
WINDOW_START_HOUR = 17


@dataclass(frozen=True)
class Window:
    start: datetime  # UTC
    end: datetime  # UTC
    quarters: tuple[datetime, ...]  # UTC quarter starts

    @property
    def n(self) -> int:
        return len(self.quarters)

    def local_dates(self) -> list[date]:
        return [q.astimezone(TZ).date() for q in self.quarters]


def parse_instant(value: object) -> datetime:
    """Parse an ISO string or an epoch number into an aware UTC datetime."""
    if isinstance(value, bool):
        raise ValueError(f"not a time: {value!r}")
    if isinstance(value, int | float):
        return datetime.fromtimestamp(float(value), UTC)
    if not isinstance(value, str):
        raise ValueError(f"not a time: {value!r}")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def build_window(window_start: str) -> Window:
    """Window from a local date (17:00 that day) or an ISO time (naive = local)."""
    if len(window_start) == 10:
        local = datetime.combine(
            date.fromisoformat(window_start), time(WINDOW_START_HOUR), TZ
        )
    else:
        local = datetime.fromisoformat(window_start)
        local = (
            local.replace(tzinfo=TZ) if local.tzinfo is None else local.astimezone(TZ)
        )
    end_local = datetime.combine(local.date() + timedelta(days=1), local.time(), TZ)
    start, end = local.astimezone(UTC), end_local.astimezone(UTC)
    quarters: list[datetime] = []
    q = start
    while q < end:
        quarters.append(q)
        q += STEP
    return Window(start=start, end=end, quarters=tuple(quarters))
