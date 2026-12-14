"""Read-only access to the inverter's own discharge cutoff.

Kept apart from ``alphaess_adapter`` so read-only callers (the EMS runner) never
import the module that can write.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback

from .alphaess_device import NUMBER_DISCHARGE_CUTOFF_SOC
from .normalization import parse_numeric


@callback
def read_discharge_cutoff_percent(hass: HomeAssistant | None) -> float | None:
    """The inverter's own discharge cutoff in percent, or ``None``. Read only.

    ``None`` for a missing, unavailable or non-numeric register, for a unit
    other than percent (a value in another unit is never read as percent) and
    for a value outside 0..100. Never raises.
    """
    if hass is None:
        return None
    try:
        state = hass.states.get(NUMBER_DISCHARGE_CUTOFF_SOC)
        if state is None:
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit not in (None, "", "%"):
            return None
        value = parse_numeric(state.state)
    except Exception:
        return None
    if value is None or not 0.0 <= value <= 100.0:
        return None
    return value
