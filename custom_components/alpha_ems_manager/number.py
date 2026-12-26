"""Number platform for Alpha EMS Manager: no entities any more.

The EV target state of charge number (``ev_doelladingsniveau``) is gone: the car's
own charge limit is the target, and ``ev_target_soc`` stays only as the fallback
target in the EV options form. The platform stays so setup can remove the stale
entity registry entry of that number once.
"""

from __future__ import annotations

from typing import Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AlphaEmsConfigEntry
from .const import DOMAIN

#: Unique id suffix of the removed EV target number.
_REMOVED_EV_TARGET_SOC: Final = "ev_target_soc"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add nothing; drop the registry entry of the removed EV target number."""
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "number", DOMAIN, f"{entry.entry_id}_{_REMOVED_EV_TARGET_SOC}"
    )
    if entity_id is not None:
        registry.async_remove(entity_id)
