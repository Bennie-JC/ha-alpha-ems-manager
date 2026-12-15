"""The manual minimum SoC as the floor consumers see it.

``max(option, read-back inverter cutoff)``, never the raw option and with the
reserve ON never below the protection floor. The cutoff is only read.
"""

from __future__ import annotations

from typing import Any

from ..discharge_cutoff_read import read_discharge_cutoff_percent
from ..ems.emergency_reserve.runtime import physical_floor_percent
from ..ems_bridge import entry_options


def manual_floor_percent(coord: Any) -> float:
    """The physical floor in percent for the shadow and outage-shadow budgets."""
    config = getattr(coord, "config", None)
    minimum = float(getattr(config, "battery_min_soc_percent", 0.0) or 0.0)
    return physical_floor_percent(
        minimum,
        entry_options(coord),
        read_discharge_cutoff_percent(getattr(coord, "hass", None)),
    )
