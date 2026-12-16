"""Shared base entity: reads and writes go through the pure ``SimStore``."""

from __future__ import annotations

from homeassistant.helpers.entity import Entity

from .core import DOMAIN, SimEntity, SimStore, mirror_call, readback_states


def publish_readback(hass, store: SimStore) -> None:
    """Publish the dispatch register sensors from the store (no lag)."""
    for entity_id, (state, attrs) in readback_states(store).items():
        hass.states.async_set(entity_id, state, attrs)


async def mirror_write(hass, store: SimStore, entity_id: str, value) -> None:
    """Mirror one accepted write onto its helper and the register sensors."""
    call = mirror_call(entity_id, value)
    if call is not None:
        domain, service, data = call
        await hass.services.async_call(domain, service, data, blocking=True)
    publish_readback(hass, store)


class SimBase(Entity):
    _attr_should_poll = False

    def __init__(self, store: SimStore, spec: SimEntity, entry_id: str) -> None:
        self._store = store
        self._spec = spec
        self._attr_name = spec.name
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_{spec.key}"
        self.entity_id = spec.entity_id

    async def _write(self, value) -> None:
        self._store.write(self._spec.entity_id, value)
        self.async_write_ha_state()
        await mirror_write(self.hass, self._store, self._spec.entity_id, value)

    @property
    def extra_state_attributes(self) -> dict:
        """The recorded writes, so the harness can assert them over the REST API."""
        return {"writes": self._store.writes_for(self._spec.entity_id)}
