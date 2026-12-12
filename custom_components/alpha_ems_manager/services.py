"""Admin services that take over and release the battery owner model."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_DURATION,
    ATTR_ENTRY_ID,
    BATTERY_OWNER_MAX_TAKEOVER_SECONDS,
    BATTERY_OWNER_MIN_TAKEOVER_SECONDS,
    DOMAIN,
    SERVICE_COMPARE_CONTRACTS,
    SERVICE_RELEASE,
    SERVICE_TAKE_OVER,
)
from .contract_comparison import build_comparison
from .ems.tariffs.registry import load_bundled

TAKE_OVER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DURATION): vol.All(vol.Coerce(float)),
        vol.Optional(ATTR_ENTRY_ID): str,
    }
)
RELEASE_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): str})
COMPARE_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): str})


def _error(key: str, placeholders: dict[str, str] | None = None):
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _resolve_coordinator(hass: HomeAssistant, entry_id: str | None):
    """Return the coordinator of the addressed, loaded entry."""
    loaded = hass.config_entries.async_loaded_entries(DOMAIN)
    if entry_id is not None:
        entry: ConfigEntry | None = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise _error("entry_not_found")
        # Loaded-ness comes from the manager's own listing, not from a state probe.
        if entry not in loaded:
            raise _error("entry_not_loaded")
        return entry.runtime_data
    if not loaded:
        raise _error("entry_not_loaded")
    if len(loaded) > 1:
        raise _error("entry_required")
    return loaded[0].runtime_data


async def _async_take_over(call: ServiceCall) -> None:
    hass = call.hass
    duration = call.data[ATTR_DURATION]
    if not (
        BATTERY_OWNER_MIN_TAKEOVER_SECONDS
        <= duration
        <= BATTERY_OWNER_MAX_TAKEOVER_SECONDS
    ):
        raise _error(
            "takeover_duration_out_of_range",
            {
                "min": str(int(BATTERY_OWNER_MIN_TAKEOVER_SECONDS)),
                "max": str(int(BATTERY_OWNER_MAX_TAKEOVER_SECONDS)),
            },
        )
    coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
    coordinator.battery_owner.start_manual(hass.loop.time(), duration)
    coordinator.async_update_listeners()


async def _async_release(call: ServiceCall) -> None:
    hass = call.hass
    coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
    coordinator.battery_owner.release_manual(hass.loop.time())
    coordinator.async_update_listeners()


async def _async_compare_contracts(call: ServiceCall) -> dict[str, Any]:
    """Return the neutral comparison report; reads only, writes nothing."""
    hass = call.hass
    coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
    registry = await hass.async_add_executor_job(load_bundled)
    return build_comparison(coordinator, registry, dt_util.now().date())


def async_register_services(hass: HomeAssistant) -> None:
    """Register both admin-only services."""
    async_register_admin_service(
        hass, DOMAIN, SERVICE_TAKE_OVER, _async_take_over, TAKE_OVER_SCHEMA
    )
    async_register_admin_service(
        hass, DOMAIN, SERVICE_RELEASE, _async_release, RELEASE_SCHEMA
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_COMPARE_CONTRACTS,
        _async_compare_contracts,
        COMPARE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


def async_unregister_services(hass: HomeAssistant) -> None:
    """Remove every service."""
    hass.services.async_remove(DOMAIN, SERVICE_TAKE_OVER)
    hass.services.async_remove(DOMAIN, SERVICE_RELEASE)
    hass.services.async_remove(DOMAIN, SERVICE_COMPARE_CONTRACTS)
