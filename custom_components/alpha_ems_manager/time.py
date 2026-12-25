"""Time platform for Alpha EMS Manager: the EV departure time.

The entity mirrors the ``ev_departure_time`` option (an ``HH:MM:SS`` string, the
form's time selector format) and writes it through the same options update path
as the options form. The entry's update listener then reloads the entry, which
is the one refresh a change triggers.
"""

from __future__ import annotations

from datetime import time as dt_time
from typing import Final

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AlphaEmsConfigEntry
from .const import (
    CONF_EV_DEPARTURE_TIME,
    DEFAULT_EV_DEPARTURE_TIME,
    DOMAIN,
    NAME,
)
from .coordinator import AlphaEmsCoordinator

TIME_EV_DEPARTURE: Final = "ev_departure_time"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the EV departure time."""
    async_add_entities([AlphaEmsEvDepartureTime(entry.runtime_data)])


class AlphaEmsEvDepartureTime(CoordinatorEntity[AlphaEmsCoordinator], TimeEntity):
    """The default EV departure time of day."""

    _attr_has_entity_name = True
    _attr_translation_key = TIME_EV_DEPARTURE
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AlphaEmsCoordinator) -> None:
        """Bind the time to its coordinator."""
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.entry_id}_{TIME_EV_DEPARTURE}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> dt_time | None:
        """Return the departure option as a time, or ``None`` if unreadable."""
        raw = self.coordinator.entry.options.get(
            CONF_EV_DEPARTURE_TIME, DEFAULT_EV_DEPARTURE_TIME
        )
        try:
            return dt_time.fromisoformat(str(raw))
        except ValueError:
            return None

    async def async_set_value(self, value: dt_time) -> None:
        """Write the option; the update listener reloads the entry once."""
        coordinator = self.coordinator
        coordinator.hass.config_entries.async_update_entry(
            coordinator.entry,
            options={
                **coordinator.entry.options,
                CONF_EV_DEPARTURE_TIME: value.replace(microsecond=0).isoformat(),
            },
        )
