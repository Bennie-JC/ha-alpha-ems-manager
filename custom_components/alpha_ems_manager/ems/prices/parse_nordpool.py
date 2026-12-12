"""Pure parser for Nord Pool dataportal ``DayAheadPrices`` documents.

Converts the JSON document (area NL, EUR/MWh) into a ``PriceDay`` in EUR/kWh,
keyed by UTC quarter start. Bad documents give an incomplete result with a
reason instead of an exception. Nothing here fetches or imports Home Assistant.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

from .quarters import QUARTER_SECONDS, market_day_of
from .types import PriceDay, build_price_day, error_price_day

SOURCE = "nordpool"
AREA = "NL"


def _parse_instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def _entries(document: Any, area: str) -> list[tuple[Any, Any, Any]]:
    """Adapter: return (deliveryStart, deliveryEnd, price) per entry.

    All access to the document shape lives here so a change of the real
    response format is a local fix. Raises ``ValueError`` on a wrong shape.
    """
    if not isinstance(document, dict):
        raise ValueError("document is not an object")
    rows = document.get("multiAreaEntries")
    if not isinstance(rows, list):
        raise ValueError("multiAreaEntries missing")
    out: list[tuple[Any, Any, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            out.append((None, None, None))
            continue
        per_area = row.get("entryPerArea")
        price = per_area.get(area) if isinstance(per_area, dict) else None
        out.append((row.get("deliveryStart"), row.get("deliveryEnd"), price))
    return out


def parse_nordpool(document: Any, day: date, area: str = AREA) -> PriceDay:
    """Parse a Nord Pool document into the ``PriceDay`` of market day ``day``."""
    try:
        entries = _entries(document, area)
    except ValueError as err:
        return error_price_day(day, SOURCE, f"invalid document: {err}")

    points: dict[datetime, float] = {}
    duplicates: set[datetime] = set()
    problems: list[str] = []
    bad_value = bad_span = 0
    for raw_start, raw_end, raw_price in entries:
        start = _parse_instant(raw_start)
        end = _parse_instant(raw_end)
        if start is None or end is None:
            bad_span += 1
            continue
        if market_day_of(start) != day:
            continue
        if (end - start).total_seconds() != QUARTER_SECONDS:
            bad_span += 1
            continue
        if (
            isinstance(raw_price, bool)
            or not isinstance(raw_price, (int, float))
            or not math.isfinite(raw_price)
        ):
            bad_value += 1
            continue
        if start in points or start in duplicates:
            duplicates.add(start)
            points.pop(start, None)
            continue
        points[start] = raw_price / 1000.0

    if bad_value:
        problems.append(f"rejected {bad_value} entries with a missing or NaN price")
    if bad_span:
        problems.append(f"rejected {bad_span} entries with an invalid time span")
    if duplicates:
        problems.append(f"rejected {len(duplicates)} duplicate quarter starts")
    return build_price_day(day, SOURCE, points, problems)
