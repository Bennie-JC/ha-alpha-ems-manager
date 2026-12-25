"""Fake EV charger: number (current), switch (charging), select, Easee service."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .base import FakeDevice


class FakeEvCharger(FakeDevice):
    def __init__(self, hass: HomeAssistant, prefix: str = "fake_ev") -> None:
        super().__init__(hass)
        self.current = f"number.{prefix}_current"
        self.switch = f"switch.{prefix}_charging"
        self.mode = f"select.{prefix}_mode"
        self._set(self.current, 6.0, min=6, max=32, step=1)
        self._set(self.switch, "off")
        self._set(self.mode, "eco", options=["eco", "fast"])
        self.register("number", "set_value", self._number, self.current)
        self.register("switch", "turn_on", lambda d: self._turn(d, "on"), self.switch)
        self.register("switch", "turn_off", lambda d: self._turn(d, "off"), self.switch)
        self.register("select", "select_option", self._select, self.mode)
        self.register("easee", "set_charger_dynamic_limit", self._easee)
        self.register("easee", "action_command", lambda data: None)

    def _number(self, data) -> None:
        self.manual_change(data["entity_id"], float(data["value"]))

    def _turn(self, data, state: str) -> None:
        self.manual_change(data["entity_id"], state)

    def _select(self, data) -> None:
        self.manual_change(data["entity_id"], data["option"])

    def _easee(self, data) -> None:
        self.manual_change(self.current, float(data["current"]))
