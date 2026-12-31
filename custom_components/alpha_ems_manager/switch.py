"""Switch platform for Alpha EMS Manager: the manual EV "charge now" switch.

The climate automation settings and the EV departure time are options now
(options flow); they have no entity.

The switch changes the LP input (the EV target is required as early as it
fits, capped at what is deliverable) and is the one manual path that writes the
Easee charger limit even while ``ev_control_stage`` is ``shadow``: the runner
writes the configured maximum current while it is on and limit 0 when it goes
off. All other gates (control mode, permit, owner, device, outage) stay. The
state lives on the coordinator and is restored after a restart (the switch is a
RestoreEntity). Restoring only sets the flag; the runner writes on its next
cycle once the cable is connected. The EMS runner turns it off at the target SoC
(planning on) and when the cable is removed, also on the first cycle after a
restart.
"""

from __future__ import annotations

from typing import Any, Final

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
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


class AlphaEmsEvChargeNowSwitch(
    CoordinatorEntity[AlphaEmsCoordinator], RestoreEntity, SwitchEntity
):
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

    async def async_added_to_hass(self) -> None:
        """Restore a requested charge-now; the runner expires it on cycle one.

        Only the flag is set here; the runner writes the charger limit on its
        next cycle when the cable is connected. An unplugged car or a reached
        target clears it on the first EMS cycle.
        """
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_ON:
            self.coordinator.ev_charge_now = True
            self.coordinator.ev_charge_now_restored = True

    @property
    def is_on(self) -> bool:
        """Return whether charge-now is requested."""
        return bool(self.coordinator.ev_charge_now)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the runner switched charge-now off after a failed takeover.

        ``takeover_failed`` (the charger did not start charging within the
        confirmation window), ``authorization_required`` (the charger still waited
        for authorization at the deadline), ``status_unavailable`` (its status
        could not be read) or ``mode_trial`` (the Control Mode is Proef, so no
        write is made); ``None`` otherwise.
        """
        runner = getattr(self.coordinator, "ems_shadow", None)
        return {"takeover_failure": getattr(runner, "ev_takeover_failure", None)}

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Request charge-now; the next LP run plans it."""
        self.coordinator.ev_charge_now = True
        self.coordinator.ev_charge_now_restored = False
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Cancel charge-now."""
        self.coordinator.ev_charge_now = False
        self.async_write_ha_state()
