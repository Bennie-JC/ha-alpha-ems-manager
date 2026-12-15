"""Constant source sensors with a valid state from the first moment."""

from __future__ import annotations

from datetime import timedelta

import voluptuous as vol
from homeassistant.components.sensor import PLATFORM_SCHEMA, SensorEntity
from homeassistant.helpers.event import async_track_time_interval

ROWS = "sensors"
#: A live meter reports again and again; the control gate refuses a source whose
#: last update is old, so a constant reading is re-reported on this interval.
HEARTBEAT = timedelta(seconds=20)
#: The state of charge is moved by the harness (the drive loop), not by the stub.
STATIC_DEVICE_CLASSES = ("battery",)
PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend({vol.Required(ROWS): [dict]})


class SimSource(SensorEntity):
    """One synthetic sensor: id, state, unit, device class and state class."""

    _attr_should_poll = False
    _attr_force_update = True

    def __init__(self, row: dict) -> None:
        object_id = row["entity_id"].split(".", 1)[1]
        self.entity_id = row["entity_id"]
        self._attr_unique_id = object_id
        self._attr_name = object_id.replace("_", " ").title()
        self._attr_native_value = row["state"]
        self._attr_native_unit_of_measurement = row["unit"]
        self._attr_device_class = row["device_class"]
        self._attr_state_class = row["state_class"]

    async def async_added_to_hass(self) -> None:
        if self._attr_device_class in STATIC_DEVICE_CLASSES:
            return

        async def beat(_now) -> None:
            self.async_write_ha_state()

        self.async_on_remove(async_track_time_interval(self.hass, beat, HEARTBEAT))


async def async_setup_platform(hass, config, async_add_entities, discovery_info=None):
    async_add_entities([SimSource(row) for row in config[ROWS]])
