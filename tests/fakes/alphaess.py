"""Fake AlphaESS dispatch registers with read-back and expiry simulation.

Synthetic: every value is invented. The fake stores the dispatch registers the
integration writes (power, duration, cutoff SoC, PV switch, mode), counts writes
per register, and reports whether the inverter is dispatching or in
self-consumption.

Behaviour encoded (our reading of the vendor documentation at
https://projects.hillviewlodge.ie/alphaess/#dispatch):

* A dispatch runs for its duration, then the inverter falls back to
  self-consumption. The cutoff SoC does NOT end the dispatch.
* ASSUMPTION (only part of the vendor page was read): reboot behaviour. The fake
  keeps its registers and the running dispatch when Home Assistant restarts;
  what the real inverter does on its own reboot is not modelled.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
)

from .base import FakeDevice

DISPATCH_ACTIVE = "dispatch"
SELF_CONSUMPTION = "self_consumption"
REGISTERS = (
    DISPATCH_POWER,
    DISPATCH_DURATION,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_PV_SWITCH,
    DISPATCH_MODE_SELECT,
)


class FakeAlphaEss(FakeDevice):
    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass)
        self.registers: dict[str, Any] = {
            DISPATCH_POWER: 0.0,
            DISPATCH_DURATION: 0.0,
            DISPATCH_CUTOFF_SOC: 10.0,
            DISPATCH_PV_SWITCH: True,
            DISPATCH_MODE_SELECT: "",
        }
        self.write_counts: Counter[str] = Counter()
        self.write_log: list[tuple[str, Any]] = []
        self.soc = 50.0
        self.elapsed_minutes = 0.0
        self._armed = False
        self._bind(hass)

    def _bind(self, hass: HomeAssistant) -> None:
        self.hass = hass
        for entity_id in REGISTERS:
            self.register(
                self._domain(entity_id), self._service(entity_id), None, entity_id
            )
        self.register("input_boolean", "turn_on", None, DISPATCH_ENABLE)
        self.register("input_boolean", "turn_off", None, DISPATCH_ENABLE)
        self.register("input_boolean", "turn_on", None, DISPATCH_PV_SWITCH)
        self.register("input_boolean", "turn_off", None, DISPATCH_PV_SWITCH)
        self._publish()

    @staticmethod
    def _domain(entity_id: str) -> str:
        return entity_id.split(".", 1)[0]

    @staticmethod
    def _service(entity_id: str) -> str:
        return {
            "input_number": "set_value",
            "input_select": "select_option",
            "input_boolean": "turn_on",
        }[entity_id.split(".", 1)[0]]

    async def _write(self, call, data, apply) -> None:  # type: ignore[override]
        entity_id = data["entity_id"]
        entity_id = entity_id if isinstance(entity_id, str) else entity_id[0]
        self.calls.append((call.domain, call.service, data))
        if self.fail_writes:
            raise HomeAssistantError(f"{call.domain}.{call.service} failed")
        if self.ignore_writes:
            return
        if call.domain == "input_number":
            value: Any = float(data["value"])
        elif call.domain == "input_select":
            value = data["option"]
        else:
            value = call.service == "turn_on"
        self.write(entity_id, value)

    # -- register model ---------------------------------------------------
    def write(self, entity_id: str, value: Any) -> None:
        """Store a register write directly (also used by the service routes)."""
        if entity_id == DISPATCH_ENABLE:
            self._armed = bool(value)
            self.elapsed_minutes = 0.0
        else:
            self.registers[entity_id] = value
            self.write_counts[entity_id] += 1
            self.write_log.append((entity_id, value))
            if entity_id == DISPATCH_DURATION:
                self.elapsed_minutes = 0.0
        self._publish()

    def read_back(self) -> dict[str, Any]:
        return dict(self.registers)

    def writes(self, entity_id: str) -> int:
        return self.write_counts[entity_id]

    @property
    def total_writes(self) -> int:
        return sum(self.write_counts.values())

    def inverter_mode(self) -> str:
        """``dispatch`` while armed and inside the duration, else self-consumption.

        The cutoff SoC is deliberately not consulted: reaching it does not end
        the dispatch.
        """
        duration = float(self.registers[DISPATCH_DURATION])
        if self._armed and self.elapsed_minutes < duration:
            return DISPATCH_ACTIVE
        return SELF_CONSUMPTION

    def advance(self, minutes: float, soc: float | None = None) -> None:
        self.elapsed_minutes += minutes
        if soc is not None:
            self.soc = soc
        self._publish()

    def expire(self) -> None:
        """Run the clock past the end of the duration."""
        self.advance(float(self.registers[DISPATCH_DURATION]) + 1)

    def restart_ha(self, new_hass: HomeAssistant) -> None:
        """Home Assistant restarts: the HA side is rebuilt, the fake keeps going."""
        self._bind(new_hass)

    def _publish(self) -> None:
        for entity_id, value in self.registers.items():
            if self._domain(entity_id) == "input_boolean":
                value = "on" if value else "off"
            self._set(entity_id, value)
        self._set(DISPATCH_ENABLE, "on" if self._armed else "off")


class ScenarioRunner:
    """Steps a :class:`FakeAlphaEss` quarter by quarter."""

    QUARTER_MINUTES = 15

    def __init__(self, fake: FakeAlphaEss) -> None:
        self.fake = fake
        self.quarter = 0
        self.history: list[dict[str, Any]] = []

    def step_quarter(
        self,
        inputs: dict[str, Any] | None = None,
        on_quarter: Callable[[FakeAlphaEss, int, dict[str, Any]], None] | None = None,
        soc: float | None = None,
    ) -> dict[str, Any]:
        """Advance 15 minutes; the caller supplies the quarter's synthetic inputs.

        ``on_quarter(fake, index, inputs)`` runs first (the caller's decision
        and writes for the quarter), then the clock advances.
        """
        inputs = dict(inputs or {})
        if on_quarter is not None:
            on_quarter(self.fake, self.quarter, inputs)
        self.fake.advance(self.QUARTER_MINUTES, soc=soc)
        record = {
            "quarter": self.quarter,
            "inputs": inputs,
            "mode": self.fake.inverter_mode(),
            "registers": self.fake.read_back(),
            "total_writes": self.fake.total_writes,
        }
        self.history.append(record)
        self.quarter += 1
        return record
