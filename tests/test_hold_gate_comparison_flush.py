"""HoldGateComparisonStore: flush on unload and sample saves (#5434)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as hgc
from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
    HoldGateComparisonStore,
)

from .ems.integration.conftest import requires_solver
from .test_hold_gate_comparison_wiring import _setup
from .test_hold_not_executed import START, _step, env  # noqa: F401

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


def _shutdown_coord(hold_gate_store) -> SimpleNamespace:
    return SimpleNamespace(
        _cancel_arm_observation=MagicMock(),
        _capture_open_integration=MagicMock(),
        store=SimpleNamespace(async_save_now=AsyncMock()),
        runtime_store=SimpleNamespace(async_flush=AsyncMock()),
        evidence_store=SimpleNamespace(async_flush=AsyncMock()),
        history=SimpleNamespace(async_save_now=AsyncMock()),
        plan_execution_hold_store=None,
        hold_gate_comparison_store=hold_gate_store,
    )


async def test_shutdown_flushes_the_store_and_survives_a_failure() -> None:
    store = SimpleNamespace(async_flush=AsyncMock())
    coord = _shutdown_coord(store)
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    store.async_flush.assert_awaited_once()

    store.async_flush = AsyncMock(side_effect=OSError)
    coord.history.async_save_now.reset_mock()
    await AlphaEmsCoordinator.async_shutdown_store(coord)
    coord.history.async_save_now.assert_awaited_once()


@requires_solver
async def test_sampler_saves_only_after_folding_into_todays_row(env) -> None:  # noqa: F811
    store = _setup(env, old=1.35, new=0.15)
    coord = env.coord
    coord._soc_and_reserve = lambda: (55.5, 50.0)
    # No row for today yet: nothing folded, nothing saved.
    coord._step_hold_gate_comparison(START, 800.0, 55.5, 50.0)
    assert store._store.saves == 0 and not store.days
    await _step(env)
    saves = store._store.saves
    coord._step_hold_gate_comparison(START + timedelta(seconds=1), 800.0, 55.5, 50.0)
    assert store._store.saves == saves + 1
