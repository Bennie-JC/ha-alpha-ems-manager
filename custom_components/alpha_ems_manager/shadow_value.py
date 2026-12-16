"""Estimated euro value of the would-be shadow plan against the live plan.

Pure arithmetic, no I/O and no service call. The result is an estimate, not a
bound: both plans come from the same LP, but the end-SoC correction values the
stored-energy difference at one flat price.

Sign convention: the LP minimises cost, so ``objective_eur`` is a cost and
``profit_eur = -objective_eur`` (higher is better). A plan that ends with more
stored energy is credited that energy at the pricing basis, so the comparison is
made at equal end SoC (lesson e00413a1).
"""

from __future__ import annotations

from collections.abc import Sequence
from math import isfinite
from typing import Any

PRICING_BASIS = "mean(export_prices)"


def shadow_value_estimate(
    *,
    shadow_objective_eur: float,
    live_objective_eur: float,
    shadow_end_soc_kwh: float,
    live_end_soc_kwh: float,
    export_prices: Sequence[float],
) -> dict[str, Any] | None:
    """The report block, or ``None`` when an input is missing or not finite.

    ``delta_eur = (shadow_profit - live_profit)
    - (shadow_end_soc - live_end_soc) * mean(export_prices)``.
    """
    prices = [float(p) for p in export_prices]
    values = [
        shadow_objective_eur,
        live_objective_eur,
        shadow_end_soc_kwh,
        live_end_soc_kwh,
        *prices,
    ]
    if not prices or not all(
        isinstance(v, int | float) and isfinite(v) for v in values
    ):
        return None
    price = sum(prices) / len(prices)
    shadow_profit = -float(shadow_objective_eur)
    live_profit = -float(live_objective_eur)
    delta = (shadow_profit - live_profit) - (
        float(shadow_end_soc_kwh) - float(live_end_soc_kwh)
    ) * price
    return {
        "delta_eur": round(delta, 4),
        "is_estimate": True,
        "pricing_basis": PRICING_BASIS,
        "valuation_price_eur_kwh": round(price, 6),
        "pricing_note": (
            "flat mean price; ignores when the stored energy would be sold"
        ),
        "shadow": {
            "objective_eur": round(float(shadow_objective_eur), 4),
            "profit_eur": round(shadow_profit, 4),
            "end_soc_kwh": round(float(shadow_end_soc_kwh), 4),
        },
        "live": {
            "objective_eur": round(float(live_objective_eur), 4),
            "profit_eur": round(live_profit, 4),
            "end_soc_kwh": round(float(live_end_soc_kwh), 4),
        },
    }
