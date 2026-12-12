"""Pure parser for Energy-Charts ``/price?bzn=NL`` documents.

Zips ``unix_seconds`` with ``price`` (EUR/MWh) into a ``PriceDay`` in EUR/kWh
for one market day. The response covers multi-day windows, so points are
filtered per UTC instant. Nothing here fetches or imports Home Assistant.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

from .quarters import QUARTER_SECONDS, market_day_of
from .types import PriceDay, build_price_day, error_price_day

SOURCE = "energycharts"
ATTRIBUTION = "Energy-Charts (Fraunhofer ISE), data licensed under CC BY 4.0"


def parse_energycharts(document: Any, day: date) -> PriceDay:
    """Parse an Energy-Charts document into the ``PriceDay`` of ``day``."""
    if not isinstance(document, dict):
        return error_price_day(day, SOURCE, "invalid document: not an object")
    seconds = document.get("unix_seconds")
    values = document.get("price")
    if not isinstance(seconds, list) or not isinstance(values, list):
        return error_price_day(day, SOURCE, "invalid document: arrays missing")
    if len(seconds) != len(values):
        return error_price_day(day, SOURCE, "invalid document: array lengths differ")

    points: dict[datetime, float] = {}
    duplicates: set[datetime] = set()
    problems: list[str] = []
    bad_time = bad_value = 0
    for sec, price in zip(seconds, values, strict=True):
        if isinstance(sec, bool) or not isinstance(sec, (int, float)):
            bad_time += 1
            continue
        try:
            start = datetime.fromtimestamp(sec, UTC)
        except (OverflowError, OSError, ValueError):
            bad_time += 1
            continue
        if market_day_of(start) != day:
            continue
        if int(sec) % QUARTER_SECONDS or sec != int(sec):
            bad_time += 1
            continue
        if (
            isinstance(price, bool)
            or not isinstance(price, (int, float))
            or not math.isfinite(price)
        ):
            bad_value += 1
            continue
        if start in points or start in duplicates:
            duplicates.add(start)
            points.pop(start, None)
            continue
        points[start] = price / 1000.0

    if bad_time:
        problems.append(f"rejected {bad_time} entries with an invalid timestamp")
    if bad_value:
        problems.append(f"rejected {bad_value} entries with a null or NaN price")
    if duplicates:
        problems.append(f"rejected {len(duplicates)} duplicate quarter starts")
    return build_price_day(day, SOURCE, points, problems)
