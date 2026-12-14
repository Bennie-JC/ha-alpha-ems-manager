"""Pure classification of a grid-charge target by why it buys.

No Home Assistant import, no I/O, no clock, no market input: the rule only knows
the measured SoC, the economic floor of the current step and the size of the target.
"""

from __future__ import annotations

import math

from ...const import MIN_SAFETY_BUY_KWH, PurchaseClass


def classify_purchase(
    soc_kwh: float | None,
    current_floor_kwh: float,
    target_kwh: float,
) -> tuple[PurchaseClass, float]:
    """Return ``(class, kept_kwh)`` for a grid-charge target.

    ``current_floor_kwh`` is the economic floor of the current step (from the
    snapshot), ``soc_kwh`` the measured SoC.

    ``kept_kwh`` is the energy that may be published: the target itself, except
    for a reserve recovery, where a tail beyond the shortfall is trimmed.
    An unknown or non-finite SoC is ``financial``, never recovery.
    """
    if soc_kwh is None or not math.isfinite(soc_kwh):
        return PurchaseClass.FINANCIAL, target_kwh
    if not math.isfinite(current_floor_kwh):
        return PurchaseClass.FINANCIAL, target_kwh
    shortfall = max(0.0, current_floor_kwh - soc_kwh)
    if shortfall > 0:
        if target_kwh <= shortfall + MIN_SAFETY_BUY_KWH:
            return PurchaseClass.RESERVE_RECOVERY, min(target_kwh, shortfall)
        return PurchaseClass.FINANCIAL, target_kwh
    if target_kwh < MIN_SAFETY_BUY_KWH:
        return PurchaseClass.PRECAUTIONARY_BLOCKED, 0.0
    return PurchaseClass.FINANCIAL, target_kwh
