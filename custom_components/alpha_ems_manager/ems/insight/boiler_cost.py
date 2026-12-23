"""Realised boiler energy and cost of one sealed day (pure, no HA imports).

``boiler_kwh`` is the sum of the boiler role quarters. ``boiler_cost_eur`` is
the sum of quarter kWh times that quarter's all-in import price (REALISED).
``boiler_flat_cost_eur`` is the same kWh at the day's time-weighted mean import
price: an unsteered, evenly spread REFERENCE (THEORETICAL), never a saving
claim. Every value is ``None`` (never 0) when fewer than
``BOILER_MIN_COVERAGE`` of the day's quarters have both a reading and a price.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

#: Minimum share of the day's quarters that need a boiler reading and a price.
BOILER_MIN_COVERAGE = 0.8

BoilerDayCost = tuple[float | None, float | None, float | None]


def _ok(value: float | None) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def boiler_day_cost(
    boiler_kwh: Sequence[float | None] | None,
    buy_prices: Sequence[float | None] | None,
    quarters: int,
) -> BoilerDayCost:
    """``(boiler_kwh, boiler_cost_eur, boiler_flat_cost_eur)`` of one day.

    ``quarters`` is the number of quarters the day has (92, 96 or 100 on a DST
    day). Quarters lacking a reading or a price are left out of all three sums;
    the day is ``(None, None, None)`` below the coverage threshold. The flat
    reference uses the plain mean of the day's priced quarters (equal lengths,
    so time-weighted).
    """
    none: BoilerDayCost = (None, None, None)
    if not boiler_kwh or not buy_prices or quarters <= 0:
        return none
    covered = 0
    kwh_total = cost_total = 0.0
    for i in range(min(quarters, len(boiler_kwh), len(buy_prices))):
        kwh, price = boiler_kwh[i], buy_prices[i]
        if not _ok(kwh) or not _ok(price):
            continue
        covered += 1
        kwh_total += kwh
        cost_total += kwh * price
    if covered < BOILER_MIN_COVERAGE * quarters:
        return none
    priced = [p for p in buy_prices[:quarters] if _ok(p)]
    mean_price = sum(priced) / len(priced)
    return kwh_total, cost_total, kwh_total * mean_price
