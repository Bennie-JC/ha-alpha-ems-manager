"""Shared base entity: reads and writes go through the pure ``SimStore``."""

from __future__ import annotations

from homeassistant.helpers.entity import Entity

from .core import DOMAIN, SimEntity, SimStore


class SimBase(Entity):
    _attr_should_poll = False

    def __init__(self, store: SimStore, spec: SimEntity, entry_id: str) -> None:
        self._store = store
        self._spec = spec
        self._attr_name = spec.name
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_{spec.key}"
        self.entity_id = spec.entity_id

    def _write(self, value) -> None:
        self._store.write(self._spec.entity_id, value)
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict:
        """The recorded writes, so the harness can assert them over the REST API."""
        return {"writes": self._store.writes_for(self._spec.entity_id)}
