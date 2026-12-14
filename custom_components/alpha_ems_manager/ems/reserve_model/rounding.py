"""The one place where a floor in percent becomes a device cutoff."""

from __future__ import annotations

import math

from ...const import CONTROL_CUTOFF_MAX_PERCENT, CONTROL_CUTOFF_MIN_PERCENT


def rounded_cutoff_percent(floor_soc_percent: float) -> int:
    """Return the discharge cutoff for a floor: ``ceil(floor) + 1``, clamped.

    The device register truncates, so one extra percent keeps the device from
    stopping below the floor. Clamped into the helper's own range. A
    non-finite floor gives the maximum (the conservative direction).
    """
    if not math.isfinite(floor_soc_percent):
        return CONTROL_CUTOFF_MAX_PERCENT
    target = math.ceil(floor_soc_percent) + 1
    return min(CONTROL_CUTOFF_MAX_PERCENT, max(CONTROL_CUTOFF_MIN_PERCENT, target))
