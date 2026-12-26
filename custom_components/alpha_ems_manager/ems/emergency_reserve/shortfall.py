"""One shared reserve-shortfall tolerance (pure, no Home Assistant import).

The LP budget and every execution site derive the reserve shortfall through
:func:`reserve_shortfall_kwh`, so a gap that is only rounding noise never
produces a recovery buy on one side and a hold on the other.
"""

from __future__ import annotations

import math

# Fraction of capacity below the rounded recovery floor that is not treated as a
# shortfall. The write floor is rounded up (plus one point) while the device
# stops slightly above the nominal reserve, so a sub-point gap is rounding, not
# a real shortfall. A larger gap is still recovered in full.
RECOVERY_SHORTFALL_TOLERANCE_FRAC = 0.01


def reserve_shortfall_kwh(
    floor_kwh: float | None, soc_kwh: float | None, capacity_kwh: float | None
) -> float:
    """Gap (kWh) between the reserve floor and the SoC, 0.0 inside the tolerance.

    Returns 0.0 when an input is missing or non-finite, or when the gap is at
    most ``RECOVERY_SHORTFALL_TOLERANCE_FRAC * capacity_kwh``.
    """
    if floor_kwh is None or soc_kwh is None or capacity_kwh is None:
        return 0.0
    if not (
        math.isfinite(floor_kwh)
        and math.isfinite(soc_kwh)
        and math.isfinite(capacity_kwh)
    ):
        return 0.0
    gap = floor_kwh - soc_kwh
    if gap <= RECOVERY_SHORTFALL_TOLERANCE_FRAC * max(capacity_kwh, 0.0):
        return 0.0
    return gap
