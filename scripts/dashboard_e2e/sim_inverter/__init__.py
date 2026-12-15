"""Simulated inverter and charger for the dashboard e2e harness.

Copied into the temporary Home Assistant config by ``scripts.dashboard_e2e.seed``
only; it never ships with the integration. It exposes number, select and switch
entities whose writes are recorded and read back (see ``core``). Nothing here
talks to hardware, and no option points at it until a scenario wires it in.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError

from .core import DOMAIN, ENTITY_IDS, SimStore
from .entity import publish_readback

#: The fake services the test-only write redirect may target, and the platform
#: service each one is answered with. Every call is checked against the simulated
#: entity ids first, so nothing outside this stub is ever written.
SERVICES = {
    "set_value": ("number", "set_value"),
    "select_option": ("select", "select_option"),
    "turn_on": ("switch", "turn_on"),
    "turn_off": ("switch", "turn_off"),
}

PLATFORMS = ["number", "select", "switch"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    store = SimStore()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = store
    publish_readback(hass, store)
    _register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return ok


def _register_services(hass: HomeAssistant) -> None:
    for name, (platform, platform_service) in SERVICES.items():
        if hass.services.has_service(DOMAIN, name):
            continue

        async def handle(call: ServiceCall, _p=platform, _s=platform_service) -> None:
            target = call.data.get("entity_id")
            if not isinstance(target, str) or target not in ENTITY_IDS:
                raise ServiceValidationError(f"not a simulated entity: {target!r}")
            await hass.services.async_call(
                _p, _s, dict(call.data), blocking=True, context=call.context
            )

        hass.services.async_register(DOMAIN, name, handle)
