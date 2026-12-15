"""Simulated number entities."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity

from .core import DOMAIN, ENTITIES
from .entity import SimBase


class SimNumber(SimBase, NumberEntity):
    @property
    def native_min_value(self) -> float:
        return self._spec.minimum

    @property
    def native_max_value(self) -> float:
        return self._spec.maximum

    @property
    def native_value(self) -> float:
        return self._store.read(self._spec.entity_id)

    async def async_set_native_value(self, value: float) -> None:
        await self._write(value)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SimNumber(store, e, entry.entry_id) for e in ENTITIES if e.platform == "number"
    )
