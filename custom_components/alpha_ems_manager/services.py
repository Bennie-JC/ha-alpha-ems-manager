"""Admin services that take over and release the battery owner model."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_DURATION,
    ATTR_ENTRY_ID,
    BATTERY_OWNER_MAX_TAKEOVER_SECONDS,
    BATTERY_OWNER_MIN_TAKEOVER_SECONDS,
    DOMAIN,
    SERVICE_COMPARE_CONTRACTS,
    SERVICE_OUTAGE_PRIORITY_OVERRIDE,
    SERVICE_RELEASE,
    SERVICE_RESET_LEARNED_BIAS,
    SERVICE_TAKE_OVER,
)
from .contract_comparison import build_comparison
from .ems.forecast.error_trend import BIAS_QUANTITIES
from .ems.outage.const import CONF_OUTAGE_PROTECTED_EXTRA, OUTAGE_PRIORITIES
from .ems.outage.override import (
    OVERRIDE_MAX_SECONDS,
    OVERRIDE_MIN_SECONDS,
    PriorityOverrides,
)
from .ems.outage.policy_schema import KIND_AREA, KIND_DEVICE
from .ems.outage.protected import (
    DeviceRef,
    ProtectedCategory,
    is_protected,
)
from .ems.outage.resolver import resolve_device
from .ems.outage.store import OutageConfigStore
from .ems_runtime.learned import persist_bias_correction, restore_bias_correction
from .ems_runtime.registry_notice import async_load_registry

TAKE_OVER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DURATION): vol.All(vol.Coerce(float)),
        vol.Optional(ATTR_ENTRY_ID): str,
    }
)
ATTR_DEVICE_ID = "device_id"
ATTR_PRIORITY = "priority"
OVERRIDE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): vol.All(str, vol.Length(min=1)),
        vol.Required(ATTR_PRIORITY): vol.In(OUTAGE_PRIORITIES),
        vol.Required(ATTR_DURATION): vol.Coerce(float),
        vol.Optional(ATTR_ENTRY_ID): str,
    }
)
RELEASE_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): str})
ATTR_QUANTITY = "quantity"
RESET_BIAS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_QUANTITY): vol.In((*BIAS_QUANTITIES, "all")),
        vol.Optional(ATTR_ENTRY_ID): str,
    }
)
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
    registry = await async_load_registry(hass)
    return build_comparison(coordinator, registry, dt_util.now().date())


async def _async_reset_learned_bias(call: ServiceCall) -> None:
    """Clear the stored bias correction of one quantity (or both).

    Touches only the ``bias_correction`` runtime section; calls no service.
    """
    coordinator = _resolve_coordinator(call.hass, call.data.get(ATTR_ENTRY_ID))
    restore_bias_correction(coordinator).reset(call.data[ATTR_QUANTITY])
    persist_bias_correction(coordinator)
    coordinator.async_update_listeners()


async def _async_outage_priority_override(call: ServiceCall) -> None:
    """Temporarily change one device's outage priority (memory only).

    Refuses an unselected or protected device and a bad duration. Makes no
    actuator call: the planner reads the override and only the gate acts.
    """
    hass = call.hass
    device_id = call.data[ATTR_DEVICE_ID]
    duration = call.data[ATTR_DURATION]
    if not (
        isinstance(duration, float)
        and OVERRIDE_MIN_SECONDS <= duration <= OVERRIDE_MAX_SECONDS
    ):
        raise _error(
            "override_duration_out_of_range",
            {
                "min": str(int(OVERRIDE_MIN_SECONDS)),
                "max": str(int(OVERRIDE_MAX_SECONDS)),
            },
        )
    coordinator = _resolve_coordinator(hass, call.data.get(ATTR_ENTRY_ID))
    entry = coordinator.config_entry
    policy = await OutageConfigStore(hass, entry.entry_id).async_load()
    device = dr.async_get(hass).async_get(device_id)
    resolved = resolve_device(
        policy,
        device_id,
        device.area_id if device is not None else None,
        [t.target_id for t in policy.targets if t.kind == KIND_AREA],
        [t.target_id for t in policy.targets if t.kind == KIND_DEVICE],
    )
    if resolved is None:
        raise _error("override_device_not_selected")
    target = next(
        (
            t
            for t in policy.targets
            if t.kind == KIND_DEVICE and t.target_id == device_id
        ),
        None,
    )
    categories = (
        {ProtectedCategory.ESSENTIAL_CONTROL.value}
        if target is not None and target.essential_control
        else set()
    )
    extra = entry.options.get(CONF_OUTAGE_PROTECTED_EXTRA) or ()
    if is_protected(DeviceRef(frozenset(categories)), extra):
        raise _error("override_device_protected")
    overrides = getattr(coordinator, "outage_priority_overrides", None)
    if not isinstance(overrides, PriorityOverrides):
        overrides = coordinator.outage_priority_overrides = PriorityOverrides()
    overrides.set(device_id, call.data[ATTR_PRIORITY], hass.loop.time(), duration)
    coordinator.async_update_listeners()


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
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_OUTAGE_PRIORITY_OVERRIDE,
        _async_outage_priority_override,
        OVERRIDE_SCHEMA,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_RESET_LEARNED_BIAS,
        _async_reset_learned_bias,
        RESET_BIAS_SCHEMA,
    )


def async_unregister_services(hass: HomeAssistant) -> None:
    """Remove every service."""
    hass.services.async_remove(DOMAIN, SERVICE_TAKE_OVER)
    hass.services.async_remove(DOMAIN, SERVICE_RELEASE)
    hass.services.async_remove(DOMAIN, SERVICE_COMPARE_CONTRACTS)
    hass.services.async_remove(DOMAIN, SERVICE_OUTAGE_PRIORITY_OVERRIDE)
    hass.services.async_remove(DOMAIN, SERVICE_RESET_LEARNED_BIAS)
