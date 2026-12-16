"""Simulated select entities."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity

from .core import DOMAIN, ENTITIES
from .entity import SimBase


class SimSelect(SimBase, SelectEntity):
    @property
    def options(self) -> list[str]:
        return list(self._spec.options)

    @property
    def current_option(self) -> str:
        return self._store.read(self._spec.entity_id)

    async def async_select_option(self, option: str) -> None:
        await self._write(option)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SimSelect(store, e, entry.entry_id) for e in ENTITIES if e.platform == "select"
    )
