"""Fake boiler: a ``water_heater`` entity."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .base import FakeDevice


class FakeBoiler(FakeDevice):
    def __init__(
        self, hass: HomeAssistant, entity_id: str = "water_heater.fake_boiler"
    ):
        super().__init__(hass)
        self.entity_id = entity_id
        self._set(entity_id, "eco", temperature=50, min_temp=30, max_temp=75)
        self.register("water_heater", "set_temperature", self._temperature, entity_id)
        self.register("water_heater", "set_operation_mode", self._mode, entity_id)

    def _temperature(self, data) -> None:
        self.manual_change(
            self.entity_id,
            self.hass.states.get(self.entity_id).state,
            temperature=data["temperature"],
        )

    def _mode(self, data) -> None:
        self.manual_change(self.entity_id, data["operation_mode"])
