"""Fake airco: ``climate`` entities; create several instances side by side."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .base import FakeDevice


class FakeAirco(FakeDevice):
    def __init__(self, hass: HomeAssistant, entity_id: str = "climate.fake_airco"):
        super().__init__(hass)
        self.entity_id = entity_id
        self._set(entity_id, "off", temperature=21, hvac_modes=["off", "cool", "heat"])
        self.register("climate", "set_temperature", self._temperature, entity_id)
        self.register("climate", "set_hvac_mode", self._mode, entity_id)

    def _temperature(self, data) -> None:
        state = self.hass.states.get(self.entity_id).state
        self.manual_change(self.entity_id, state, temperature=data["temperature"])

    def _mode(self, data) -> None:
        self.manual_change(self.entity_id, data["hvac_mode"])
