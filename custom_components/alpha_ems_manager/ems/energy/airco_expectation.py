"""Expected airco energy for the rest of today and for tomorrow (display only).

Pure: no Home Assistant imports. The per-quarter means come from the measurement
history (``profiled_role_means``); this module only picks the quarters of the
two days and sums them. It never reads a plan input or a steering switch.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, tzinfo

QUARTER = timedelta(minutes=15)


def expected_airco_kwh(
    role_means_by_quarter: Sequence[float], first_quarter: int, quarters: int
) -> float:
    """Sum of ``quarters`` per-quarter means from index ``first_quarter`` on.

    ``role_means_by_quarter[i]`` is the expected airco energy (kWh) of forecast
    quarter ``i``. A slice past the end of the list is simply shorter.
    """
    if first_quarter < 0 or quarters <= 0:
        return 0.0
    chunk = role_means_by_quarter[first_quarter : first_quarter + quarters]
    return float(sum(chunk))


def day_quarter_starts(now: datetime, tz: tzinfo) -> tuple[list[datetime], int, int]:
    """Quarter starts from the next quarter boundary to the end of tomorrow.

    Returns ``(starts, today_quarters, tomorrow_quarters)``. Today runs from the
    next quarter boundary to local midnight, tomorrow covers the whole local day
    (92, 96 or 100 quarters). Days follow the local date, so DST days are right.
    """
    # Step in UTC: wall-clock arithmetic would skip or repeat the DST hour.
    utc_now = now.astimezone(UTC)
    local = now.astimezone(tz)
    floor = utc_now.replace(minute=utc_now.minute // 15 * 15, second=0, microsecond=0)
    cursor = floor + QUARTER
    today = local.date()
    tomorrow = today + timedelta(days=1)
    starts: list[datetime] = []
    today_n = tomorrow_n = 0
    while True:
        day = cursor.astimezone(tz).date()
        if day > tomorrow:
            break
        starts.append(cursor)
        if day == today:
            today_n += 1
        else:
            tomorrow_n += 1
        cursor += QUARTER
    return starts, today_n, tomorrow_n
