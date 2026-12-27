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
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)

from .base import FakeDevice

DISPATCH_ACTIVE = "dispatch"
SELF_CONSUMPTION = "self_consumption"

# UNCONFIRMED ASSUMPTION until the physical grid-off test: which inverter modes
# serve the house from the battery when the grid is down. Nothing here is
# measured. The default only trusts self-consumption; whether a running dispatch
# (e.g. a floor hold at the cutoff) also serves the house, or holds the battery
# at rest and blocks the discharge, is not known.
OFF_GRID_SERVING_MODES_DEFAULT: frozenset[str] = frozenset({SELF_CONSUMPTION})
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
        # The inverter's own (read-only) discharge cutoff; ``None`` = unavailable.
        self.inverter_cutoff: float | None = 4.0
        self.write_counts: Counter[str] = Counter()
        self.write_log: list[tuple[str, Any]] = []
        self.soc = 50.0
        # Opt-in SoC model (invented values). With the defaults the SoC only
        # moves under a dispatch power or a house load.
        self.house_load_kw = 0.0
        self.battery_capacity_kwh = 10.0
        self.cutoff_enforced = False
        # Opt-in conversion losses (1.0 = lossless, the default): the share of
        # the AC energy that reaches the pack on a charge, and the share of the
        # pack energy that reaches the AC side on a discharge.
        self.charge_efficiency = 1.0
        # Opt-in: the ``options`` attribute of the mode select (``None`` = none, as
        # before). The integration's recognition reads it before it dispatches.
        self.mode_options: tuple[str, ...] | None = None
        self.discharge_efficiency = 1.0
        # Opt-in outage model: with the grid down the inverter serves the house
        # load from the battery, never above ``max_discharge_kw``, but only in
        # the modes of ``off_grid_serving_modes`` (UNCONFIRMED, see the module
        # constant ``OFF_GRID_SERVING_MODES_DEFAULT``).
        self.off_grid = False
        self.off_grid_serving_modes: frozenset[str] = OFF_GRID_SERVING_MODES_DEFAULT
        self.max_discharge_kw: float | None = None
        self.elapsed_minutes = 0.0
        self._armed = False
        # The EMS's own owner marker (a local helper, not a register): ``None``
        # until first written, so a fake nobody claimed publishes no marker.
        self.owner_marker: bool | None = None
        self.marker_log: list[bool] = []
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
        self.register("input_boolean", "turn_on", None, BOOLEAN_EXECUTION_OWNER)
        self.register("input_boolean", "turn_off", None, BOOLEAN_EXECUTION_OWNER)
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
        elif entity_id == BOOLEAN_EXECUTION_OWNER:
            # Not a register: kept out of the register write counts.
            self.owner_marker = bool(value)
            self.marker_log.append(bool(value))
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
        if soc is not None:
            self.elapsed_minutes += minutes
            self.soc = soc
        else:
            self._drain_soc(minutes)
            self.elapsed_minutes += minutes
        self._publish()

    def _drain_soc(self, minutes: float) -> None:
        """Move the SoC by the battery flow over ``minutes``.

        Sign follows the power register: positive discharges, negative charges.
        While the dispatch runs the battery follows the power register; in
        self-consumption it serves the constant house load. With
        ``cutoff_enforced`` a discharge never takes the SoC below the cutoff
        register.
        """
        duration = float(self.registers[DISPATCH_DURATION])
        dispatch_minutes = 0.0
        if self._armed:
            dispatch_minutes = min(minutes, max(0.0, duration - self.elapsed_minutes))
        power = float(self.registers[DISPATCH_POWER])
        load = self.house_load_kw
        if self.off_grid:
            if DISPATCH_ACTIVE in self.off_grid_serving_modes:
                power = max(power, load)
            if self.max_discharge_kw is not None:
                power = min(power, self.max_discharge_kw)
                load = min(load, self.max_discharge_kw)
        kwh = (power * dispatch_minutes + load * (minutes - dispatch_minutes)) / 60.0
        # AC energy -> pack energy: a discharge drains more than it delivers, a
        # charge stores less than it takes.
        if kwh > 0:
            kwh /= self.discharge_efficiency
        else:
            kwh *= self.charge_efficiency
        new = self.soc - kwh / self.battery_capacity_kwh * 100.0
        if self.cutoff_enforced and kwh > 0:
            floor = float(self.registers[DISPATCH_CUTOFF_SOC])
            new = max(new, min(self.soc, floor))
        self.soc = min(100.0, max(0.0, new))

    def external_reset_helpers(
        self, duration: float = 5.0, cutoff: float = 4.0
    ) -> None:
        """An outside party resets the duration and cutoff helpers.

        Writes the registers directly: no write count or log entry, and the
        armed state, power and mode registers are left alone.
        """
        self.registers[DISPATCH_DURATION] = float(duration)
        self.registers[DISPATCH_CUTOFF_SOC] = float(cutoff)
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
            if entity_id == DISPATCH_MODE_SELECT and self.mode_options is not None:
                self._set(entity_id, value, options=list(self.mode_options))
                continue
            self._set(entity_id, value)
        self._set(DISPATCH_ENABLE, "on" if self._armed else "off")
        if self.owner_marker is not None:
            self._set(BOOLEAN_EXECUTION_OWNER, "on" if self.owner_marker else "off")
        self.publish_inverter_cutoff()

    def publish_inverter_cutoff(self) -> None:
        if self.inverter_cutoff is None:
            self._set(NUMBER_DISCHARGE_CUTOFF_SOC, "unavailable")
        else:
            self._set(NUMBER_DISCHARGE_CUTOFF_SOC, self.inverter_cutoff)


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
