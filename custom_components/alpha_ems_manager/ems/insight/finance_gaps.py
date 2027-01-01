"""Calendar days without a finance day row between the first and last row.

Shared by the diagnostics ``finance_days.missing_days`` list and the
net-return-after-wear sensor attributes. Pure: no I/O, stored rows only.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

#: The sensor lists at most this many gap days (entity contract: 8 per array).
MISSING_DAYS_ATTRIBUTE_CAP = 8


def missing_finance_days(rows: list[Any]) -> list[str]:
    """ISO dates between the first and last row date that have no row."""
    days: set[date] = set()
    for row in rows:
        try:
            days.add(date.fromisoformat(str(row.get("date"))))
        except (AttributeError, TypeError, ValueError):
            continue
    if len(days) < 2:
        return []
    first, last = min(days), max(days)
    return [
        (first + timedelta(days=i)).isoformat()
        for i in range((last - first).days + 1)
        if (first + timedelta(days=i)) not in days
    ]


def missing_days_attributes(rows: list[Any]) -> dict[str, Any]:
    """``missing_days`` (most recent gaps, ascending, capped) and the full count."""
    missing = missing_finance_days(rows)
    return {
        "missing_days": missing[-MISSING_DAYS_ATTRIBUTE_CAP:],
        "missing_days_total": len(missing),
    }
