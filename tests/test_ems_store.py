"""EmsLearnedStore: separate file, safe failure mode, removal and flush."""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    EMS_STORE_DATA_KEY,
    STORAGE_VERSION,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_store import (
    AircoWriteStore,
    BoilerWriteStore,
    EmsLearnedStore,
    EvPlanStore,
    EvWriteStore,
    PlanExecutionHoldStore,
)
from custom_components.alpha_ems_manager.storage import LearningStore

ENTRY_ID = "entry1"
KEY = f"alpha_ems_manager.{ENTRY_ID}.ems"


def _state() -> LearnedState:
    return LearnedState(load={"a": 1.5}, pv={"b": [1, 2]}, extra={"x": "y"})


def _snapshot(hass_storage: dict[str, Any]) -> str:
    return json.dumps(hass_storage[KEY], sort_keys=True)


async def test_save_then_load_round_trips(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsLearnedStore(hass, ENTRY_ID)
    store.async_save(_state())
    await store.async_flush()
    assert hass_storage[KEY]["version"] == 1
    assert await EmsLearnedStore(hass, ENTRY_ID).async_load() == _state()


async def test_missing_file_yields_empty_state(hass: HomeAssistant) -> None:
    store = EmsLearnedStore(hass, ENTRY_ID)
    assert await store.async_load() == LearnedState()
    assert not store.read_only


@pytest.mark.parametrize(
    "stored",
    [
        {"version": 1, "minor_version": 1, "key": KEY, "data": {"version": 99}},
        {"version": 1, "minor_version": 1, "key": KEY, "data": {"version": "x"}},
        {"version": 1, "minor_version": 1, "key": KEY, "data": ["not", "a", "dict"]},
    ],
)
async def test_unreadable_file_is_read_only_and_untouched(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    stored: dict[str, Any],
) -> None:
    hass_storage[KEY] = stored
    before = _snapshot(hass_storage)
    store = EmsLearnedStore(hass, ENTRY_ID)
    with caplog.at_level(logging.WARNING):
        assert await store.async_load() == LearnedState()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert store.read_only
    store.async_save(_state())
    await store.async_flush()
    await hass.async_block_till_done()
    assert _snapshot(hass_storage) == before


async def test_newer_store_version_is_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {"version": 7, "minor_version": 1, "key": KEY, "data": {}}
    before = _snapshot(hass_storage)
    store = EmsLearnedStore(hass, ENTRY_ID)
    assert await store.async_load() == LearnedState()
    assert store.read_only
    store.async_save(_state())
    await store.async_flush()
    assert _snapshot(hass_storage) == before


async def test_v2_file_loads_without_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"version": 2, "load": {"a": 1.0}, "battery": {"b": 2}},
    }
    store = EmsLearnedStore(hass, ENTRY_ID)
    state = await store.async_load()
    assert not store.read_only
    assert state.version == 3
    assert state.weather == {}
    assert state.load == {"a": 1.0} and state.battery == {"b": 2}


async def test_corrupt_json_file_is_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsLearnedStore(hass, ENTRY_ID)

    async def boom(*_a: Any, **_k: Any) -> None:
        raise ValueError("corrupt json")

    store._store.async_load = boom  # type: ignore[method-assign]
    assert await store.async_load() == LearnedState()
    assert store.read_only
    store.async_save(_state())
    await store.async_flush()
    assert KEY not in hass_storage


async def test_remove_deletes_file(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = EmsLearnedStore(hass, ENTRY_ID)
    store.async_save(_state())
    await store.async_flush()
    assert KEY in hass_storage
    await store.async_remove()
    assert KEY not in hass_storage


async def test_remove_entry_deletes_ems_and_legacy_stores(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, entry_id=ENTRY_ID)
    legacy_key = f"alpha_ems_manager.{ENTRY_ID}.learning"
    hass_storage[legacy_key] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": legacy_key,
        "data": {},
    }
    hass_storage[KEY] = {"version": 1, "minor_version": 1, "key": KEY, "data": {}}
    await async_remove_entry(hass, entry)
    assert KEY not in hass_storage
    assert legacy_key not in hass_storage


async def test_ems_save_leaves_legacy_file_byte_identical(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    legacy_key = LearningStore(hass, ENTRY_ID)._store.key
    hass_storage[legacy_key] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": legacy_key,
        "data": {"k": [1, 2, 3]},
    }
    before = json.dumps(hass_storage[legacy_key], sort_keys=True)
    store = EmsLearnedStore(hass, ENTRY_ID)
    store.async_save(_state())
    await store.async_flush()
    assert json.dumps(hass_storage[legacy_key], sort_keys=True) == before
    assert legacy_key != KEY


@pytest.mark.usefixtures("setup_integration")
async def test_unload_flushes_pending_state(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
) -> None:
    key = f"alpha_ems_manager.{mock_config_entry.entry_id}.ems"
    store = hass.data[EMS_STORE_DATA_KEY][mock_config_entry.entry_id]
    store.async_save(_state())
    assert key not in hass_storage  # delayed, not yet written
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert hass_storage[key]["data"] == _state().to_dict()
    assert mock_config_entry.entry_id not in hass.data[EMS_STORE_DATA_KEY]


@pytest.mark.parametrize(
    ("store_cls", "suffix"),
    [
        (EvPlanStore, "ev_plan"),
        (BoilerWriteStore, "boiler_write"),
        (AircoWriteStore, "airco_write"),
        (PlanExecutionHoldStore, "plan_execution_hold"),
    ],
)
async def test_write_stores_save_load_and_tolerate_garbage(
    hass: HomeAssistant, hass_storage: dict[str, Any], store_cls: Any, suffix: str
) -> None:
    key = f"alpha_ems_manager.{ENTRY_ID}.{suffix}"
    store = store_cls(hass, ENTRY_ID)
    assert await store.async_load() == {}
    await store.async_save({"a": 1})
    assert await store_cls(hass, ENTRY_ID).async_load() == {"a": 1}
    hass_storage[key]["data"] = ["not", "a", "dict"]
    assert await store_cls(hass, ENTRY_ID).async_load() == {}

    async def boom(*_a: Any, **_k: Any) -> None:
        raise ValueError("corrupt json")

    store._store.async_load = boom  # type: ignore[method-assign]
    assert await store.async_load() == {}


async def test_remove_entry_deletes_all_three_write_stores(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, entry_id=ENTRY_ID)
    keys = []
    for cls in (
        EvWriteStore,
        EvPlanStore,
        BoilerWriteStore,
        AircoWriteStore,
        PlanExecutionHoldStore,
    ):
        await cls(hass, ENTRY_ID).async_save({"a": 1})
        keys.append(cls(hass, ENTRY_ID)._store.key)
    assert all(k in hass_storage for k in keys)
    await async_remove_entry(hass, entry)
    assert not any(k in hass_storage for k in keys)


async def test_setup_loads_ev_plan_store_into_restore(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    setup_integration: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup hands the stored dict to restore_ev_plan and keeps the store."""
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    entry_id = mock_config_entry.entry_id
    key = f"alpha_ems_manager.{entry_id}.ev_plan"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"plan": [1.0]},
    }
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(ShadowRunner, "restore_ev_plan", lambda _s, d: seen.append(d))
    assert await hass.config_entries.async_unload(entry_id)
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    assert seen == [{"plan": [1.0]}]
    coordinator = mock_config_entry.runtime_data
    assert isinstance(coordinator.ev_plan_store, EvPlanStore)


def _stored_leak(day: str, lost: float) -> dict[str, Any]:
    return {
        "version": 1,
        "leaks": {
            day: [
                {
                    "quarter_start": f"{day}T02:00:00+00:00",
                    "kwh_lost": lost,
                    "kwh_excluded": 0.0,
                    "adjustment": "applied",
                    "price_eur_kwh": 0.2,
                    "soc_start_pct": 60.0,
                    "soc_end_pct": 58.0,
                }
            ]
        },
    }


async def test_setup_restores_hold_leaks_schedules_saves_and_flushes_on_unload(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_config_entry: MockConfigEntry,
    setup_integration: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real setup restores the stored leaks, hooks the save and unload flushes."""
    entry_id = mock_config_entry.entry_id
    key = f"alpha_ems_manager.{entry_id}.plan_execution_hold"
    scheduled: list[Any] = []
    monkeypatch.setattr(
        PlanExecutionHoldStore,
        "schedule_save",
        lambda _s, data_func: scheduled.append(data_func),
    )
    # unload first: its flush would overwrite a pre-loaded document
    assert await hass.config_entries.async_unload(entry_id)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": _stored_leak("2030-03-05", 0.7),
    }
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry.runtime_data
    assert isinstance(coordinator.plan_execution_hold_store, PlanExecutionHoldStore)
    tracker = coordinator.ems_shadow.plan_execution
    days = tracker.hold_leak()["days"]
    assert days["2030-03-05"]["kwh_lost_total"] == 0.7
    # the tracker's callback is the coordinator's debounced save
    assert scheduled == []
    tracker.on_leak_added()
    assert len(scheduled) == 1
    assert scheduled[0]() == tracker.export_leaks()
    # the unload flush writes the newest evidence (a second day added in memory)
    tracker.restore_leaks(
        {
            "version": 1,
            "leaks": {
                **_stored_leak("2030-03-05", 0.7)["leaks"],
                **_stored_leak("2030-03-06", 0.3)["leaks"],
            },
        }
    )
    assert await hass.config_entries.async_unload(entry_id)
    assert set(hass_storage[key]["data"]["leaks"]) == {"2030-03-05", "2030-03-06"}
