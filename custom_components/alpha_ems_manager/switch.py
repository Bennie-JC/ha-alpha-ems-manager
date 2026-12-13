"""Switch platform for Alpha EMS Manager: the manual EV "charge now" switch.

The switch only changes the LP input (the EV target is required as early as it
fits, capped at what is deliverable). It never writes to the charger itself:
every write stays behind the existing write gates and the outage rule. The
state lives in memory on the coordinator, so it is off after a restart. The EMS
runner turns it off at the target SoC and when the cable is removed.
"""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AlphaEmsConfigEntry
from .const import DOMAIN, NAME
from .coordinator import AlphaEmsCoordinator

SWITCH_EV_CHARGE_NOW: Final = "ev_charge_now"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the EV charge-now switch."""
    async_add_entities([AlphaEmsEvChargeNowSwitch(entry.runtime_data)])


class AlphaEmsEvChargeNowSwitch(CoordinatorEntity[AlphaEmsCoordinator], SwitchEntity):
    """On while the EV should be charged to its target as soon as possible."""

    _attr_has_entity_name = True
    _attr_name = "EV charge now"
    _attr_translation_key = SWITCH_EV_CHARGE_NOW

    def __init__(self, coordinator: AlphaEmsCoordinator) -> None:
        """Bind the switch to its coordinator."""
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{SWITCH_EV_CHARGE_NOW}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def is_on(self) -> bool:
        """Return whether charge-now is requested."""
        return bool(self.coordinator.ev_charge_now)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Request charge-now; the next LP run plans it."""
        self.coordinator.ev_charge_now = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Cancel charge-now."""
        self.coordinator.ev_charge_now = False
        self.async_write_ha_state()
