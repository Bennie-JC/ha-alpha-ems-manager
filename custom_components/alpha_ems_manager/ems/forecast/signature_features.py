"""Daily feature rows (energy, mean temperature, HDD, CDD) for the signature model.

Pure module: no Home Assistant imports, no clock access. Missing data is never
zero-filled; a day is returned only when it is complete.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

MIN_TEMP_HOURS = 20
_QUARTER = timedelta(minutes=15)
_HOUR = timedelta(hours=1)


@dataclass(frozen=True)
class DailyRow:
    day: date
    energy_kwh: float
    mean_temp_c: float
    hdd: float
    cdd: float


def _require_aware(name: str, value: datetime) -> None:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{name} must be timezone-aware")


def _local_midnight_utc(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)


def daily_rows(
    quarters: Sequence[tuple[datetime, float | None]],
    obs: Sequence[tuple[datetime, float | None]],
    now: datetime,
    tz: tzinfo,
    t_heat_c: float = 15.0,
    t_cool_c: float = 22.0,
) -> tuple[DailyRow, ...]:
    """Complete local days strictly before ``now`` as feature rows, ascending."""
    _require_aware("now", now)
    for ts, _ in quarters:
        _require_aware("quarter timestamp", ts)
    for ts, _ in obs:
        _require_aware("obs timestamp", ts)
    if not quarters or not obs:
        return ()

    today = now.astimezone(tz).date()

    slots: dict[datetime, float] = {}
    for ts, value in quarters:
        if value is None:
            continue
        slots.setdefault(ts.astimezone(UTC), float(value))

    temps: dict[datetime, float] = {}
    for ts, value in obs:
        if value is None:
            continue
        hour = ts.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        temps.setdefault(hour, float(value))

    candidates = {ts.astimezone(tz).date() for ts in slots}
    rows: list[DailyRow] = []
    for day in sorted(d for d in candidates if d < today):
        start = _local_midnight_utc(day, tz)
        end = _local_midnight_utc(day + timedelta(days=1), tz)
        n_quarters = (end - start) // _QUARTER
        energy = 0.0
        complete = True
        for k in range(n_quarters):
            value = slots.get(start + k * _QUARTER)
            if value is None:
                complete = False
                break
            energy += value
        if not complete:
            continue
        n_hours = (end - start) // _HOUR
        hourly = [
            t for k in range(n_hours) if (t := temps.get(start + k * _HOUR)) is not None
        ]
        if len(hourly) < MIN_TEMP_HOURS:
            continue
        mean = sum(hourly) / len(hourly)
        rows.append(
            DailyRow(
                day=day,
                energy_kwh=energy,
                mean_temp_c=mean,
                hdd=max(t_heat_c - mean, 0.0),
                cdd=max(mean - t_cool_c, 0.0),
            )
        )
    return tuple(rows)
