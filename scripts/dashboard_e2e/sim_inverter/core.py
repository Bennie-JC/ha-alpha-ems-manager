"""Pure logic of the simulated inverter and charger (no Home Assistant import).

The write log, the read back and the refusal of every target that is not a
simulated entity live here so they can be unit-tested without Home Assistant.
All values are invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DOMAIN = "sim_inverter"
#: Entity id prefix after the platform dot: every simulated entity starts with it.
OBJECT_PREFIX = "sim_inverter_"


class RefusedTarget(ValueError):
    """A write or read addressed something that is not a simulated entity."""


DISPATCH_MODE_OPTIONS = (
    "State of Charge Control (2)",
    "Optimise Consumption (6)",
    "Maximise Consumption (7)",
    "Charge from PV only (1)",
)


@dataclass(frozen=True)
class SimEntity:
    platform: str  # "number", "select" or "switch"
    key: str
    name: str
    initial: Any
    options: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None

    @property
    def entity_id(self) -> str:
        return f"{self.platform}.{OBJECT_PREFIX}{self.key}"


ENTITIES: tuple[SimEntity, ...] = (
    SimEntity(
        "number",
        "max_charge_power",
        "Simulated max charge power",
        0.0,
        minimum=0.0,
        maximum=5000.0,
    ),
    SimEntity(
        "number",
        "max_discharge_power",
        "Simulated max discharge power",
        0.0,
        minimum=0.0,
        maximum=5000.0,
    ),
    SimEntity(
        "select",
        "work_mode",
        "Simulated work mode",
        "self_use",
        options=("self_use", "force_charge", "force_discharge"),
    ),
    SimEntity("switch", "charger_enabled", "Simulated charger enabled", False),
    # The Dispatch surface of the EMS (signed kW: negative charges). The mode
    # labels are the strings the package sends, pinned by a test.
    SimEntity(
        "number",
        "dispatch_power",
        "Simulated dispatch power",
        0.0,
        minimum=-20.0,
        maximum=20.0,
    ),
    SimEntity(
        "number",
        "dispatch_cutoff_soc",
        "Simulated dispatch cutoff SOC",
        100.0,
        minimum=4.0,
        maximum=100.0,
    ),
    SimEntity(
        "number",
        "dispatch_duration",
        "Simulated dispatch duration",
        0.0,
        minimum=0.0,
        maximum=480.0,
    ),
    SimEntity(
        "select",
        "dispatch_mode",
        "Simulated dispatch mode",
        DISPATCH_MODE_OPTIONS[0],
        options=DISPATCH_MODE_OPTIONS,
    ),
    SimEntity("switch", "dispatch_enable", "Simulated dispatch enable", False),
    SimEntity("switch", "dispatch_pv_switch", "Simulated dispatch PV", True),
)
ENTITY_IDS = frozenset(e.entity_id for e in ENTITIES)


class SimStore:
    """Holds the simulated values and records every accepted write."""

    def __init__(self, entities: tuple[SimEntity, ...] = ENTITIES) -> None:
        self._entities = {e.entity_id: e for e in entities}
        self._values: dict[str, Any] = {e.entity_id: e.initial for e in entities}
        self.writes: list[tuple[str, Any]] = []

    def _entity(self, entity_id: str) -> SimEntity:
        entity = self._entities.get(entity_id) if isinstance(entity_id, str) else None
        if entity is None:
            raise RefusedTarget(f"not a simulated entity: {entity_id!r}")
        return entity

    def write(self, entity_id: str, value: Any) -> Any:
        """Validate, record and store a value; refused targets record nothing."""
        entity = self._entity(entity_id)
        if entity.platform == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{entity_id} needs a number, got {value!r}")
            if not entity.minimum <= value <= entity.maximum:
                raise ValueError(f"{entity_id} out of range: {value!r}")
        elif entity.platform == "select":
            if value not in entity.options:
                raise ValueError(f"{entity_id} has no option {value!r}")
        elif not isinstance(value, bool):
            raise ValueError(f"{entity_id} needs a bool, got {value!r}")
        self.writes.append((entity_id, value))
        self._values[entity_id] = value
        return value

    def writes_for(self, entity_id: str) -> list[Any]:
        """The accepted values written to one simulated entity, oldest first."""
        self._entity(entity_id)
        return [value for target, value in self.writes if target == entity_id]

    def read(self, entity_id: str) -> Any:
        """The last written value, or the initial one."""
        self._entity(entity_id)
        return self._values[entity_id]


#: Where the simulated inverter's writes are read back. The package reads the
#: ORIGINAL helper entities (its write targets are redirected to the simulated
#: ones by the test seam), so every accepted write is mirrored onto the helper of
#: the same meaning, inside the write itself: the read-back never lags the write.
MIRRORS: dict[str, str] = {
    f"switch.{OBJECT_PREFIX}dispatch_enable": "input_boolean.alphaess_helper_dispatch",
    f"switch.{OBJECT_PREFIX}dispatch_pv_switch": (
        "input_boolean.alphaess_helper_dispatch_pv_switch"
    ),
    f"number.{OBJECT_PREFIX}dispatch_power": (
        "input_number.alphaess_helper_dispatch_power"
    ),
    f"number.{OBJECT_PREFIX}dispatch_cutoff_soc": (
        "input_number.alphaess_helper_dispatch_cutoff_soc"
    ),
    f"number.{OBJECT_PREFIX}dispatch_duration": (
        "input_number.alphaess_helper_dispatch_duration"
    ),
    f"select.{OBJECT_PREFIX}dispatch_mode": (
        "input_select.alphaess_helper_dispatch_mode"
    ),
}
#: The inverter's own discharge cutoff register (percent). Read only: the harness
#: never writes it, and nothing in the package's control path hardcodes it.
CUTOFF_SENSOR = "sensor.alphaess_discharging_cutoff_soc"
INVERTER_CUTOFF_PERCENT = 10


def mirror_call(entity_id: str, value: Any) -> tuple[str, str, dict[str, Any]] | None:
    """The helper service call that mirrors one accepted simulated write."""
    helper = MIRRORS.get(entity_id)
    if helper is None:
        return None
    domain = helper.split(".", 1)[0]
    if domain == "input_boolean":
        return domain, "turn_on" if value else "turn_off", {"entity_id": helper}
    if domain == "input_select":
        return domain, "select_option", {"entity_id": helper, "option": value}
    return domain, "set_value", {"entity_id": helper, "value": value}


def _mode_number(label: str) -> int:
    """The mode number is the trailing ``(n)`` of the select label."""
    tail = str(label).rsplit("(", 1)[-1].rstrip(")")
    return int(tail) if tail.isdigit() else 0


def readback_states(store: SimStore) -> dict[str, tuple[str, dict[str, Any]]]:
    """The dispatch register sensors the package reads, derived from the store."""
    read = store.read
    pre = OBJECT_PREFIX
    return {
        "sensor.alphaess_dispatch_start": (
            "1" if read(f"switch.{pre}dispatch_enable") else "0",
            {},
        ),
        "sensor.alphaess_dispatch_mode": (
            str(_mode_number(read(f"select.{pre}dispatch_mode"))),
            {},
        ),
        "sensor.alphaess_dispatch_active_power": (
            str(round(read(f"number.{pre}dispatch_power") * 1000)),
            {"unit_of_measurement": "W"},
        ),
        "sensor.alphaess_dispatch_soc": (
            str(read(f"number.{pre}dispatch_cutoff_soc")),
            {"unit_of_measurement": "%"},
        ),
        "sensor.alphaess_dispatch_time": (
            str(round(read(f"number.{pre}dispatch_duration") * 60)),
            {"unit_of_measurement": "s"},
        ),
        CUTOFF_SENSOR: (
            str(INVERTER_CUTOFF_PERCENT),
            {"unit_of_measurement": "%"},
        ),
    }
