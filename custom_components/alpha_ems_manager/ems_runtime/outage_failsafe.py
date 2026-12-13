"""Runtime adapter of the outage failsafe: persists the latch, raises the notice.

Only the ``shadow_forced`` key of the outage approval store is written, so the
owner's simulation approval is never touched. Nothing here clears the latch by
itself: ``async_clear_failsafe`` is called only from the owner's re-enable path
in the options flow.
"""

from __future__ import annotations

from typing import Any

from ..ems.outage.failsafe import FailsafeState
from .owner_notices import clear_outage_failsafe_issue, raise_outage_failsafe_issue


async def async_on_failsafe_trip(
    hass: Any, store: Any, state: FailsafeState, reason: str
) -> bool:
    """Persist the latch and raise one owner notice; True when newly latched."""
    if state.shadow_forced is not True:
        return False
    if (await store.async_load()).get("shadow_forced") is True:
        return False
    await store.async_save({"shadow_forced": True})
    raise_outage_failsafe_issue(hass, reason)
    return True


async def async_clear_failsafe(hass: Any, store: Any) -> None:
    """Clear the latch and the notice (owner re-enable path only)."""
    await store.async_save({"shadow_forced": False})
    clear_outage_failsafe_issue(hass)
