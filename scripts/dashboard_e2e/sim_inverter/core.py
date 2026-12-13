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

    def read(self, entity_id: str) -> Any:
        """The last written value, or the initial one."""
        self._entity(entity_id)
        return self._values[entity_id]
