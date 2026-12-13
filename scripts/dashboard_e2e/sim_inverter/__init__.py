"""Simulated inverter and charger for the dashboard e2e harness.

Copied into the temporary Home Assistant config by ``scripts.dashboard_e2e.seed``
only; it never ships with the integration. It exposes number, select and switch
entities whose writes are recorded and read back (see ``core``). Nothing here
talks to hardware, and no option points at it until a scenario wires it in.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .core import DOMAIN, SimStore

PLATFORMS = ["number", "select", "switch"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = SimStore()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return ok
