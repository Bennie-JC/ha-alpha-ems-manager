"""Read-only adapter: Home Assistant energy preferences -> typed proposal.

The raw preferences come from the energy data manager; mapping them is the job
of the pure reader in ``ems.forecast.energy_prefs``. Nothing is written here.
"""

from __future__ import annotations

from typing import Any

from .ems.forecast.energy_prefs import EnergyPrefsProposal, parse_energy_prefs


async def async_read_energy_prefs(hass: Any) -> EnergyPrefsProposal | None:
    """Return the energy preferences proposal, or ``None`` when unavailable.

    ``None`` means the energy integration cannot be imported or holds no
    preferences yet. The import stays inside the function so installs without
    the energy component keep working.
    """
    try:
        from homeassistant.components.energy.data import async_get_manager
    except ImportError:
        return None
    manager = await async_get_manager(hass)
    data = manager.data
    if data is None:
        return None
    return parse_energy_prefs(data)
