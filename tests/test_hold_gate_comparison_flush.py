"""HoldGateComparisonStore: flush on unload and sample saves (#5434)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as hgc
from custom_components.alpha_ems_manager.ems_hold_gate_comparison_store import (
    HoldGateComparisonStore,
)

from .ems.integration.conftest import requires_solver
from .test_hold_gate_comparison_wiring import _MemStore, _setup, _store
from .test_hold_not_executed import START, _step, env  # noqa: F401

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.hold_gate_comparison"
DAY = "2026-03-01"


def _decision(now: datetime) -> dict[str, Any]:
    return hgc.make_decision(
        now,
        plan_benefit=1.0,
        value_old=1.35,
        value_new=0.01,
        threshold=0.02,
        worthy_threshold=0.01,
        window_ok=True,
        protects=True,
        actual_write=True,
        window_key="w1",
    )


async def test_flush_writes_decision_and_later_sample_without_waiting(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    now = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    store = HoldGateComparisonStore(hass, ENTRY)
    await store.async_load()
    # A decision recorded just now: its delayed save (60 s) is still pending.
    store.days[DAY] = hgc.fold_decision(hgc.new_day(DAY), _decision(now))
    store.schedule_save()
    assert KEY not in hass_storage
    # A sample folded after the last write, never scheduled.
    sample_at = now + timedelta(seconds=5)
    store.days[DAY] = hgc.fold_sample(
        store.days[DAY], sample_at, 800.0, 42.0, 50.0, True
    )
    assert KEY not in hass_storage

    await store.async_flush()

    stored = hass_storage[KEY]["data"]["days"][DAY]
    assert stored["decisions"] == 1
    assert stored["min_soc_pct"] == 42.0
    assert stored["last_sample_ts"] == sample_at.isoformat()
    reloaded = HoldGateComparisonStore(hass, ENTRY)
    await reloaded.async_load()
    assert reloaded.days[DAY]["decisions"] == 1
    assert reloaded.days[DAY]["min_soc_pct"] == 42.0
    assert reloaded.days[DAY]["last_sample_ts"] == sample_at.isoformat()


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
    # The saved document holds the folded sample, and a reload reads it back.
    at = START + timedelta(seconds=1)
    day = next(iter(store.days))
    assert store._store.data["days"][day]["last_sample_ts"] == at.isoformat()
    assert store._store.data["days"][day]["min_soc_pct"] == 55.5
    reloaded = _store(_MemStore(store._store.data))
    await reloaded.async_load()
    assert reloaded.days[day]["last_sample_ts"] == at.isoformat()


async def test_unload_of_a_real_entry_stores_decision_and_sample_without_waiting(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    coord = setup_integration.runtime_data
    coord.config = replace(coord.config, hold_value_cumulative=True)
    coord.decision_explanation = SimpleNamespace(benefit_eur=None)
    coord.holding_benefit = {"benefit_eur": 1.35, "benefit_cumulative_eur": 0.01}
    store = coord.hold_gate_comparison_store
    key = KEY.replace(ENTRY, setup_integration.entry_id)
    now = dt_util.now().replace(microsecond=0)
    # A decision just recorded through the real gate hook: its 60 s save is pending.
    coord._record_hold_gate_decision(
        now, now + timedelta(hours=1), 1.0, True, True, True
    )
    # A sample folded through the real sampler after that decision.
    sample_at = now + timedelta(seconds=5)
    coord._step_hold_gate_comparison(sample_at, 800.0, 42.0, 50.0)
    day = hgc.day_key(now, dt_util.get_default_time_zone())
    assert store.days[day]["decisions"] == 1
    assert key not in hass_storage

    # Unload with no waiting: no time is advanced, so no delayed save can fire.
    assert await hass.config_entries.async_unload(setup_integration.entry_id)

    stored = hass_storage[key]["data"]["days"][day]
    assert stored["decisions"] == 1
    assert stored["min_soc_pct"] == 42.0
    assert stored["last_sample_ts"] == sample_at.isoformat()
    reloaded = HoldGateComparisonStore(hass, setup_integration.entry_id)
    await reloaded.async_load()
    assert reloaded.days[day]["decisions"] == 1
    assert reloaded.days[day]["last_sample_ts"] == sample_at.isoformat()
