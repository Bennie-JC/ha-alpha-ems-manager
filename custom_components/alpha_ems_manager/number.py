"""Number platform for Alpha EMS Manager: the EV target state of charge.

The entity mirrors the ``ev_target_soc`` option (stored as a 0-1 fraction, shown
as 0-100 %) and writes it through the same options update path as the options
form. The entry's update listener then reloads the entry, which is the one
refresh a change triggers. The entity keeps no state of its own, so the form
and the entity cannot disagree.
"""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AlphaEmsConfigEntry
from .config_flow import _validate_ev_vehicle
from .const import DOMAIN, NAME
from .coordinator import AlphaEmsCoordinator
from .ems.ev.const import (
    CONF_EV_CHARGE_LIMIT,
    CONF_EV_MIN_SOC,
    CONF_EV_TARGET_SOC,
    DEFAULT_EV_CHARGE_LIMIT,
    DEFAULT_EV_MIN_SOC,
    DEFAULT_EV_TARGET_SOC,
)

NUMBER_EV_TARGET_SOC: Final = "ev_target_soc"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the EV target SoC number."""
    async_add_entities([AlphaEmsEvTargetSocNumber(entry.runtime_data)])


def _fraction(options: Any, key: str, default: float) -> float:
    """Return a 0-1 option, or the default when unset or unreadable."""
    try:
        return float(options.get(key, default))
    except (TypeError, ValueError):
        return default


class AlphaEmsEvTargetSocNumber(CoordinatorEntity[AlphaEmsCoordinator], NumberEntity):
    """The EV target state of charge in percent."""

    _attr_has_entity_name = True
    _attr_translation_key = NUMBER_EV_TARGET_SOC
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: AlphaEmsCoordinator) -> None:
        """Bind the number to its coordinator."""
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{NUMBER_EV_TARGET_SOC}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | None:
        """Return the target SoC option in percent (default when unset)."""
        raw = self.coordinator.entry.options.get(
            CONF_EV_TARGET_SOC, DEFAULT_EV_TARGET_SOC
        )
        try:
            value = float(raw) * 100
        except (TypeError, ValueError):
            return None
        return round(min(100.0, max(0.0, value)), 1)

    async def async_set_native_value(self, value: float) -> None:
        """Write the option; the update listener reloads the entry once."""
        percent = min(100.0, max(0.0, float(value)))
        coordinator = self.coordinator
        options = coordinator.entry.options
        # Same min <= target <= charge limit rule as the options form.
        errors = _validate_ev_vehicle(
            {
                CONF_EV_MIN_SOC: _fraction(
                    options, CONF_EV_MIN_SOC, DEFAULT_EV_MIN_SOC
                ),
                CONF_EV_TARGET_SOC: round(percent / 100, 4),
                CONF_EV_CHARGE_LIMIT: _fraction(
                    options, CONF_EV_CHARGE_LIMIT, DEFAULT_EV_CHARGE_LIMIT
                ),
            }
        )
        if errors:
            raise ServiceValidationError(
                "The EV target state of charge must be between the minimum "
                f"state of charge and the charge limit ({', '.join(errors.values())})."
            )
        coordinator.hass.config_entries.async_update_entry(
            coordinator.entry,
            options={
                **coordinator.entry.options,
                CONF_EV_TARGET_SOC: round(percent / 100, 4),
            },
        )
