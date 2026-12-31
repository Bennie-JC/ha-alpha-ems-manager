"""HoldGateComparisonStore: flush on unload and sample saves (#5434)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as hgc
from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
    HoldGateComparisonStore,
)

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.hold_gate_comparison"
DAY = "2026-03-01"


async def test_flush_writes_unsaved_changes_without_waiting(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = HoldGateComparisonStore(hass, ENTRY)
    await store.async_load()
    store.days[DAY] = hgc.new_day(DAY)
    store.schedule_save()
    # A sample folded after the last write and never scheduled.
    store.days[DAY]["marker_sample"] = True
    assert KEY not in hass_storage
    await store.async_flush()
    assert DAY in hass_storage[KEY]["data"]["days"]
    reloaded = HoldGateComparisonStore(hass, ENTRY)
    await reloaded.async_load()
    assert DAY in reloaded.days


async def test_flush_with_nothing_recorded_is_harmless(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = HoldGateComparisonStore(hass, ENTRY)
    await store.async_load()
    await store.async_flush()
    assert hass_storage[KEY]["data"] == {"days": {}}
