"""Switch platform for Alpha EMS Manager: the manual EV "charge now" switch.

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
from homeassistant.const import STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AlphaEmsConfigEntry
from .const import CONF_CLIMATE_CENTRAL_ON, CONF_CLIMATE_EXCLUDED_ROOMS, DOMAIN, NAME
from .coordinator import AlphaEmsCoordinator
from .ems.execution.room_block import (
    RoomBlockState,
    excluded_room_ids,
    set_auto_included,
    set_central,
)
from .ems.execution.rooms import read_rooms
from .entity_cleanup import remove_switch_registry_entries
from .room_labels import room_label

SWITCH_EV_CHARGE_NOW: Final = "ev_charge_now"
SWITCH_CLIMATE_AUTO: Final = "climate_auto"
ROOM_AUTO_PREFIX: Final = "room_auto_"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the EV charge-now, central climate and per-room auto switches."""
    coordinator = entry.runtime_data
    rooms = read_rooms(entry.options)
    stale = _stale_room_switch_keys(hass, entry, {room.id for room in rooms})
    remove_switch_registry_entries(hass, entry, stale)
    async_add_entities(
        [
            AlphaEmsEvChargeNowSwitch(coordinator),
            AlphaEmsClimateAutoSwitch(coordinator),
            *(
                AlphaEmsRoomAutoSwitch(coordinator, r.id, room_label(hass, r))
                for r in rooms
            ),
        ]
    )


def _stale_room_switch_keys(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry, room_ids: set[str]
) -> frozenset[str]:
    """Keys of this entry's registered room switches whose room is gone."""
    prefix = f"{entry.entry_id}_{ROOM_AUTO_PREFIX}"
    registry = er.async_get(hass)
    stale: set[str] = set()
    for registered in er.async_entries_for_config_entry(registry, entry.entry_id):
        if registered.domain != "switch" or registered.platform != DOMAIN:
            continue
        unique_id = registered.unique_id
        if not unique_id.startswith(prefix):
            continue
        if unique_id[len(prefix) :] not in room_ids:
            stale.add(unique_id[len(entry.entry_id) + 1 :])
    return frozenset(stale)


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


class _RoomControlSwitch(CoordinatorEntity[AlphaEmsCoordinator], SwitchEntity):
    """Base of the switches backed by the persisted room block state.

    They only change ``coordinator.room_block_state`` and persist it through
    ``coordinator.room_control_store``. They touch no battery, boiler or EV
    state and no control mode; manual airco use stays possible.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AlphaEmsCoordinator, key: str) -> None:
        """Bind the switch to its coordinator."""
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    def _next_state(self, on: bool) -> RoomBlockState:
        raise NotImplementedError

    async def _set(self, on: bool) -> None:
        state = self._next_state(on)
        self.coordinator.room_block_state = state
        store = self.coordinator.room_control_store
        if store is not None:
            await store.async_save(state)
        entry = self.coordinator.entry
        room_ids = [room.id for room in read_rooms(entry.options)]
        self.hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                CONF_CLIMATE_CENTRAL_ON: state.central_on,
                CONF_CLIMATE_EXCLUDED_ROOMS: excluded_room_ids(state, room_ids),
            },
        )
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch on and persist."""
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch off and persist."""
        await self._set(False)


class AlphaEmsClimateAutoSwitch(_RoomControlSwitch):
    """Central switch: off blocks automatic climate control in every room."""

    _attr_translation_key = SWITCH_CLIMATE_AUTO
    _attr_name = "Automatic climate control"

    def __init__(self, coordinator: AlphaEmsCoordinator) -> None:
        """Bind the switch to its coordinator."""
        super().__init__(coordinator, SWITCH_CLIMATE_AUTO)

    @property
    def is_on(self) -> bool:
        """Return whether automatic climate control is allowed."""
        return self.coordinator.room_block_state.central_on

    def _next_state(self, on: bool) -> RoomBlockState:
        return set_central(self.coordinator.room_block_state, on)


class AlphaEmsRoomAutoSwitch(_RoomControlSwitch):
    """Per-room switch: whether the room takes part in automatic control.

    Turning it on is also the way to lift an exclusion again.
    """

    _attr_translation_key = "room_auto"

    def __init__(
        self, coordinator: AlphaEmsCoordinator, room_id: str, room_name: str
    ) -> None:
        """Bind the switch to its coordinator and room."""
        super().__init__(coordinator, f"{ROOM_AUTO_PREFIX}{room_id}")
        self._room_id = room_id
        self._attr_translation_placeholders = {"room": room_name}

    @property
    def is_on(self) -> bool:
        """Return whether the room is included in automatic control."""
        room = self.coordinator.room_block_state.rooms.get(self._room_id)
        return True if room is None else room.auto_included

    def _next_state(self, on: bool) -> RoomBlockState:
        return set_auto_included(self.coordinator.room_block_state, self._room_id, on)
