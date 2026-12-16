"""Simulated switch entities."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity

from .core import DOMAIN, ENTITIES
from .entity import SimBase


class SimSwitch(SimBase, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return self._store.read(self._spec.entity_id)

    async def async_turn_on(self, **kwargs) -> None:
        await self._write(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._write(False)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    store = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        SimSwitch(store, e, entry.entry_id) for e in ENTITIES if e.platform == "switch"
    )
