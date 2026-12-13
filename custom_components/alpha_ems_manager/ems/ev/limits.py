"""Energy an EV charger can deliver before departure (pure, never raises)."""

from __future__ import annotations

import math

from .const import IMPORT_LIMIT_MARGIN


def max_deliverable_kwh(
    power_max_kw: float,
    steps_to_departure: int,
    step_hours: float,
    efficiency: float,
    import_limit_kw: float | None = None,
) -> float:
    """Most energy (kWh delivered to the car) charged before departure.

    The charge power is bounded by ``power_max_kw`` and, when a limit is set, by
    ``import_limit_kw`` times ``IMPORT_LIMIT_MARGIN``. Invalid input gives 0.
    """
    try:
        power = float(power_max_kw)
        if import_limit_kw is not None:
            if not math.isfinite(float(import_limit_kw)):
                return 0.0
            power = min(power, float(import_limit_kw) * IMPORT_LIMIT_MARGIN)
        total = max(0, int(steps_to_departure)) * power * step_hours * efficiency
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return max(0.0, total) if math.isfinite(total) else 0.0
