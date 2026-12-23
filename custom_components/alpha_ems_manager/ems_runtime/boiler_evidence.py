"""Diagnostics evidence for the boiler sub-meter role (counts and dates only).

Pure and total: it reads the stored per-quarter ``role_kwh["boiler"]`` series and
the role's entity tuple, and never raises. A quarter stored as ``None`` (or not
finite) is missing and is never counted as 0 kWh. No entity id is returned.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

BOILER_ROLE = "boiler"
#: A day is complete when at least this share of its quarters hold a value.
COMPLETE_DAY_SHARE = 0.8
WINDOW_DAYS = 7


def _valid(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def boiler_role_evidence(
    records: Iterable[Any],
    role_entities: Mapping[str, tuple[str, ...]] | None,
    min_days: int,
    learned: bool | None = None,
) -> dict[str, Any] | None:
    """Return the boiler role evidence block, or ``None`` without a boiler role."""
    try:
        entities = (role_entities or {}).get(BOILER_ROLE)
        if not entities:
            return None
        sources = len(entities)
        first_day = None
        complete_days = 0
        per_day: list[tuple[Any, float, int]] = []
        for record in records:
            series = getattr(record, "role_kwh", {}).get(BOILER_ROLE)
            if not isinstance(series, list):
                continue
            values = [v for v in series if _valid(v)]
            if not values:
                continue
            day = record.day
            if first_day is None or day < first_day:
                first_day = day
            expected = getattr(record, "interval_count", 0) or len(series)
            if expected > 0 and len(values) >= COMPLETE_DAY_SHARE * expected:
                complete_days += 1
            per_day.append((day, float(sum(values)), len(values)))
        kwh = quarters = None
        if per_day:
            latest = max(day for day, _, _ in per_day)
            window = [row for row in per_day if (latest - row[0]).days < WINDOW_DAYS]
            kwh = round(sum(row[1] for row in window), 3)
            quarters = sum(row[2] for row in window)
        return {
            "sources": sources,
            "mapped": True,
            "first_day": first_day.isoformat() if first_day else None,
            "complete_days": complete_days,
            "kwh_last_7_days": kwh,
            "valid_quarters_last_7_days": quarters,
            "min_days_required": int(min_days),
            "learned": learned,
        }
    except Exception:  # diagnostics must never raise
        return None
