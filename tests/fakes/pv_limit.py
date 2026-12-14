"""Fake PV export/production limit: a number entity in watts."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .base import FakeDevice


class FakePvLimit(FakeDevice):
    def __init__(self, hass: HomeAssistant, entity_id: str = "number.fake_pv_limit"):
        super().__init__(hass)
        self.entity_id = entity_id
        self._set(entity_id, 5000.0, min=0, max=5000, step=100)
        self.register("number", "set_value", self._number, entity_id)

    def _number(self, data) -> None:
        self.manual_change(self.entity_id, float(data["value"]))
