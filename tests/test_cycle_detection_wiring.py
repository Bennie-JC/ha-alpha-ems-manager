"""Charge-cycle detection through the real coordinator ``_sample`` (#3793)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.insight.battery_inventory_buckets import (
    BucketState,
)
from custom_components.alpha_ems_manager.ems.insight.charge_cost_inventory import (
    InventoryState,
)
from custom_components.alpha_ems_manager.ems.insight.cycle_detection import CycleState
from custom_components.alpha_ems_manager.ems_finance_day_store import FinanceDayStore
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import BATTERY_POWER, set_sensor
from .start_cooldown_helpers import _coordinator
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: The sensor reads negative while charging in this fixture.
CHARGE, DISCHARGE, IDLE = -2000, 2000, 0


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def _start(hass, config_data, frank, monkeypatch):
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    cursor = coordinator.battery_flow_meter._charge._cursor
    start = cursor.replace(minute=cursor.minute // 15 * 15, second=0, microsecond=0)
    coordinator._cycle_state = CycleState()
    coordinator._cycles_by_day = {}
    return coordinator, start + timedelta(minutes=15)


async def _noop() -> None:
    return None


def _run(hass, coordinator, start, first, last, watts):
    for minute in range(first, last + 1, 5):
        set_sensor(hass, BATTERY_POWER, watts, "W", "power")
        coordinator._sample(start + timedelta(minutes=minute))


async def _reload(hass: HomeAssistant) -> FinanceDayStore:
    store = FinanceDayStore(hass, "wiring")
    await store.async_load()
    return store


def _cycles(coordinator) -> list[dict[str, Any]]:
    return [c for day in coordinator._cycles_by_day.values() for c in day]


async def test_sample_detects_a_cycle_and_settles_it_with_the_inventory(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, start = await _start(hass, config_data, frank, monkeypatch)
    # The inventory the runner kept: 4 kWh bought at 0.10 EUR per kWh.
    coordinator.purchase_value_store = SimpleNamespace(
        read_only=False,
        verified=True,
        async_flush=_noop,
        buckets=BucketState(grid=InventoryState(kwh_dc=4.0, value_eur=0.4)),
    )
    coordinator.current_prices = lambda now: (0.30, 0.05)
    coordinator.learned_battery = SimpleNamespace(
        standby_w=30.0, confidence={"standby_w": 0.9}
    )
    _run(hass, coordinator, start, 0, 55, CHARGE)
    _run(hass, coordinator, start, 60, 85, IDLE)
    _run(hass, coordinator, start, 90, 120, DISCHARGE)
    _run(hass, coordinator, start, 125, 200, IDLE)
    cycles = _cycles(coordinator)
    assert len(cycles) == 1
    assert cycles[0]["charged_kwh"] > 1.5
    assert cycles[0]["discharged_kwh"] > 0.8
    # Settled for real: a figure, not None, when every input is known.
    assert cycles[0]["net_yield_reason"] is None, cycles[0]
    assert isinstance(cycles[0]["net_yield_eur"], float)


async def test_unknown_inventory_gives_none_with_a_reason(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, start = await _start(hass, config_data, frank, monkeypatch)
    coordinator.purchase_value_store = None
    _run(hass, coordinator, start, 0, 55, CHARGE)
    _run(hass, coordinator, start, 60, 90, DISCHARGE)
    _run(hass, coordinator, start, 95, 200, IDLE)
    (cycle,) = _cycles(coordinator)
    assert cycle["net_yield_eur"] is None and cycle["net_yield_reason"]


async def test_cycle_state_survives_a_restart_mid_cycle(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, start = await _start(hass, config_data, frank, monkeypatch)
    coordinator.purchase_value_store = None
    store = await _reload(hass)
    coordinator.finance_day_store = store
    # One whole cycle, then a second one that is still open at the restart.
    _run(hass, coordinator, start, 0, 55, CHARGE)
    _run(hass, coordinator, start, 60, 90, DISCHARGE)
    _run(hass, coordinator, start, 95, 140, IDLE)
    _run(hass, coordinator, start, 145, 200, CHARGE)
    assert len(_cycles(coordinator)) == 1
    assert coordinator._cycle_state.phase == "charge"
    coordinator._persist_cycle_state()
    await store.async_flush()

    # Restart: a fresh store reads the document, a fresh state restores from it.
    reloaded = await _reload(hass)
    coordinator.finance_day_store = reloaded
    coordinator._cycle_state = CycleState()
    coordinator._cycles_by_day = {}
    coordinator.restore_cycle_state()
    assert len(_cycles(coordinator)) == 1
    assert coordinator._cycle_state.phase == "charge"
    assert coordinator._cycle_state.charged_kwh > 1.0

    # The open cycle goes on after the restart and closes with its old charge.
    resume = start + timedelta(minutes=210)
    for i in range(0, 40, 5):
        set_sensor(hass, BATTERY_POWER, DISCHARGE, "W", "power")
        coordinator._sample(resume + timedelta(minutes=i))
    for i in range(40, 120, 5):
        set_sensor(hass, BATTERY_POWER, IDLE, "W", "power")
        coordinator._sample(resume + timedelta(minutes=i))
    cycles = _cycles(coordinator)
    assert len(cycles) == 2
    assert cycles[1]["charged_kwh"] > 1.5  # charge from before the restart kept


async def test_restart_of_the_store_keeps_nothing_when_read_only(
    hass: HomeAssistant,
) -> None:
    store = await _reload(hass)
    assert store.cycle_doc is None
    assert store.set_cycle_doc({"carry": None, "by_day": {}})
    assert store.cycle_doc == {"carry": None, "by_day": {}}


async def test_open_cycle_survives_a_real_entry_reload(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """The stop path persists the state and ``async_setup_entry`` restores it."""
    from custom_components.alpha_ems_manager.const import DOMAIN

    coordinator, start = await _start(hass, config_data, frank, monkeypatch)
    _run(hass, coordinator, start, 0, 55, CHARGE)
    _run(hass, coordinator, start, 60, 85, IDLE)
    # Two more charging samples inside the save throttle: only the stop path
    # can persist what they added.
    for minute in (86, 87):
        set_sensor(hass, BATTERY_POWER, CHARGE, "W", "power")
        coordinator._sample(start + timedelta(minutes=minute))
    assert coordinator._cycle_state.phase == "charge"
    charged = coordinator._cycle_state.charged_kwh
    assert charged is not None and charged > 1.0
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    restored = entry.runtime_data
    assert restored is not coordinator
    assert restored._cycle_state.phase == "charge"
    assert restored._cycle_state.charged_kwh == pytest.approx(charged)
