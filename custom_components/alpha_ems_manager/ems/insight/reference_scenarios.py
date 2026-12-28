"""Reference-scenario costs (pure, no Home Assistant, no I/O, no regime logic).

The caller passes per-step prices that already belong to the right period.
A missing price is carried by ``None`` in the sequence (``StepPrice`` cannot
express it) and never falls back to the current price.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .accounting import StepFlow, StepPrice


@dataclass(frozen=True)
class ReferenceCost:
    """Cost in EUR of a reference scenario; ``cost_eur`` is None when incomplete."""

    cost_eur: float | None
    incomplete: bool
    reason: str


def no_solar_no_battery_cost(
    flows: Sequence[StepFlow], prices: Sequence[StepPrice | None]
) -> ReferenceCost:
    """Cost of buying the whole consumption from the grid at each import price.

    Load is ``baseline_load_kwh`` when set (AC basis, as ``net_return``), else
    ``load_kwh``; negative load counts as zero.
    """
    if len(flows) != len(prices):
        return ReferenceCost(
            None, True, f"flows/prices length mismatch ({len(flows)} vs {len(prices)})"
        )
    total = 0.0
    for i, (flow, price) in enumerate(zip(flows, prices, strict=True)):
        if price is None:
            return ReferenceCost(None, True, f"no import price for step {i}")
        load = (
            flow.load_kwh if flow.baseline_load_kwh is None else flow.baseline_load_kwh
        )
        if not math.isfinite(load) or not math.isfinite(price[0]):
            return ReferenceCost(None, True, f"non-finite load or price at step {i}")
        total += max(load, 0.0) * price[0]
    return ReferenceCost(total, False, "")
