"""Wiring of the EMS-NG learned state: loaded at setup, saved on finalised quarters."""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant, ServiceRegistry
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import DOMAIN, EMS_STORE_DATA_KEY
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    BatteryEstimate,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from custom_components.alpha_ems_manager.ems_runtime import (
    load_models as learned_mod_models,
)
from custom_components.alpha_ems_manager.ems_store import EmsLearnedStore
from custom_components.alpha_ems_manager.quarter import QuarterResult


def _key(entry: MockConfigEntry) -> str:
    return f"{DOMAIN}.{entry.entry_id}.ems"


def _state() -> LearnedState:
    return LearnedState(extra={"wiring": {"k": 1}})


def _quarter(coverage: float) -> QuarterResult:
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    return QuarterResult(
        start_utc=start, day=start.date(), slot=40, energy_kwh=0.5, coverage=coverage
    )


def _full_day() -> Any:
    from custom_components.alpha_ems_manager.storage import DayRecord

    return DayRecord(day=datetime(2026, 5, 31).date(), tz_key="UTC")


@pytest.fixture
def stored(
    hass_storage: dict[str, Any], mock_config_entry: MockConfigEntry
) -> LearnedState:
    state = _state()
    hass_storage[_key(mock_config_entry)] = {
        "version": 1,
        "minor_version": 1,
        "key": _key(mock_config_entry),
        "data": state.to_dict(),
    }
    return state


async def test_stored_state_is_loaded_at_setup(
    hass: HomeAssistant,
    stored: LearnedState,
    setup_integration: MockConfigEntry,
) -> None:
    # ``stored`` precedes ``setup_integration`` so the file exists at setup.
    mock_config_entry = setup_integration
    coordinator = mock_config_entry.runtime_data
    assert coordinator.ems_learned == stored
    assert (
        coordinator.ems_store
        is hass.data[EMS_STORE_DATA_KEY][mock_config_entry.entry_id]
    )


async def test_load_happens_before_first_refresh(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    stored: LearnedState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[LearnedState] = []
    original = coordinator_module.AlphaEmsCoordinator.async_config_entry_first_refresh

    async def spy(self: Any) -> None:
        seen.append(self.ems_learned)
        await original(self)

    monkeypatch.setattr(
        coordinator_module.AlphaEmsCoordinator, "async_config_entry_first_refresh", spy
    )
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert seen == [stored]


async def test_no_file_gives_empty_state(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    assert setup_integration.runtime_data.ems_learned == LearnedState()
    assert _key(setup_integration) not in hass_storage


async def test_corrupt_file_is_left_untouched(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    corrupt = {
        "version": 7,  # newer than the store handles: unreadable, read-only
        "minor_version": 1,
        "key": _key(mock_config_entry),
        "data": {"load": "not-a-section"},
    }
    hass_storage[_key(mock_config_entry)] = corrupt
    before = json.dumps(corrupt, sort_keys=True)
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    coordinator = mock_config_entry.runtime_data
    assert coordinator.ems_learned == LearnedState()
    coordinator._ems_persist()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert json.dumps(hass_storage[_key(mock_config_entry)], sort_keys=True) == before


async def test_ingest_saves_once_with_the_learned_state(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    store = MagicMock(spec=EmsLearnedStore)
    coordinator.ems_store = store
    coordinator._weather_learn_day = dt_util.now().date()  # daily learning done
    coordinator._ingest([_quarter(1.0)], [])
    store.async_save.assert_called_once_with(coordinator.ems_learned)
    assert store.async_save.call_args.args[0] is coordinator.ems_learned


async def test_ingest_stores_the_load_models_and_keeps_thermal_keys(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    store = MagicMock(spec=EmsLearnedStore)
    coordinator.ems_store = store
    coordinator._weather_learn_day = dt_util.now().date()  # daily learning done
    coordinator.ems_learned = dataclasses.replace(
        coordinator.ems_learned, thermal={"keep": {"k": 1}}
    )
    models = {"keep": {"k": 1}, "base": {"k0": 1.0}, "airco": {"k0": 0.5}}
    with (
        patch.object(learned_mod_models, "learn_load_models", return_value=models),
        patch.object(coordinator.store, "learned_days", return_value=[_full_day()]),
    ):
        coordinator._ingest([_quarter(1.0)], [])
    thermal = coordinator.ems_learned.thermal
    # The COP learner (#891) stores its result next to the load models.
    assert "cop" in thermal
    assert thermal == {**models, "cop": thermal["cop"]}
    assert thermal["keep"] == {"k": 1}
    # One save from the COP gate (apply_cop_gate persists) and one from ingest;
    # both carry the final state, the last one is the ingest save.
    assert store.async_save.call_count == 2
    store.async_save.assert_called_with(coordinator.ems_learned)


async def test_ingest_without_accepted_quarter_does_not_save(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    store = MagicMock(spec=EmsLearnedStore)
    coordinator.ems_store = store
    coordinator._ingest([_quarter(0.0)], [])
    coordinator._ingest([], [])
    store.async_save.assert_not_called()


async def test_failing_save_is_logged_not_raised(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    coordinator = setup_integration.runtime_data
    store = MagicMock(spec=EmsLearnedStore)
    store.async_save.side_effect = RuntimeError("disk full")
    coordinator.ems_store = store
    coordinator._weather_learn_day = dt_util.now().date()  # daily learning done
    with caplog.at_level(logging.WARNING):
        coordinator._ingest([_quarter(1.0)], [])
    store.async_save.assert_called_once()
    assert any(
        r.levelno == logging.WARNING and "disk full" in r.getMessage()
        for r in caplog.records
    )


async def test_persist_without_store_is_a_noop(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ems_store = None
    coordinator._ems_persist()


async def test_unload_still_flushes_through_hass_data(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ems_learned = _state()
    coordinator._ems_persist()
    assert _key(setup_integration) not in hass_storage
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert hass_storage[_key(setup_integration)]["data"] == _state().to_dict()
    assert setup_integration.entry_id not in hass.data[EMS_STORE_DATA_KEY]


async def test_learning_the_battery_survives_a_later_quarter_save(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ems_learned = _state()
    coordinator.config = dataclasses.replace(
        coordinator.config, battery_capacity_kwh=10.0
    )
    estimate = BatteryEstimate(standby_w=30.0, round_trip=0.9, capacity_kwh=9.0)
    # #2298: standby and capacity come from the full estimate, the round trip
    # only from the 7-day window estimate (no fallback to the full value).
    windowed = BatteryEstimate(
        None,
        0.9,
        None,
        confidence={"round_trip": 0.8},
        round_trip_raw=0.9,
        round_trip_visible=0.9,
        windows_valid=6,
    )
    # Pin the learner's clock so the stamped ``last_trusted`` day is known.
    now = dt_util.now()
    with (
        patch.object(learned_mod, "estimate", return_value=estimate),
        patch.object(learned_mod, "estimate_windowed", return_value=windowed),
        patch.object(learned_mod.dt_util, "now", return_value=now),
    ):
        await coordinator.async_learn_battery()
    # The quarter save schedules the daily learning job when the date changed;
    # that job would run unpatched after the ``with`` block and re-learn from
    # the single ingested quarter. Mark today's learning as done (as the weather
    # test does) so only the pinned learner result is saved.
    coordinator._battery_learn_day = now.date()
    coordinator._ingest([_quarter(1.0)], [])
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    saved = hass_storage[_key(setup_integration)]["data"]
    # The learner stamps its source-set report (#2412) on top of the merge.
    stamped = dataclasses.replace(
        learned_mod.merge_windowed(estimate, windowed),
        days_used=0,
        days_skipped=0,
        mixed_meter_devices=False,
        source_match="matched",
        legacy_days_used=0,
        # #2428: a trusted windowed round trip (confidence 0.8, 6 windows) is
        # kept as the last trusted value, stamped with the learner's day.
        last_trusted={
            "value_pct": 90.0,
            "confidence": 0.8,
            "day": now.date().isoformat(),
        },
    )
    assert saved["battery"] == dataclasses.asdict(stamped)
    assert saved["battery"]["round_trip"] == 0.9
    assert saved["battery"]["standby_w"] == 30.0
    assert saved["battery"]["capacity_kwh"] == 9.0
    assert saved["battery"]["windows_valid"] == 6
    assert saved["wiring"] == {"k": 1}


def _weather_coordinator(coordinator: Any) -> MagicMock:
    store = MagicMock(spec=EmsLearnedStore)
    coordinator.ems_store = store
    coordinator.ems_learned = LearnedState(weather={"obs": {"keep": 1}})
    return store


async def test_teach_stores_error_table(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    store = _weather_coordinator(coordinator)
    learned_mod.teach_weather_errors(coordinator, UTC)
    store.async_save.assert_called_once_with(coordinator.ems_learned)
    weather = coordinator.ems_learned.weather
    assert set(weather["error_table"]) == {"0", "6", "12", "24", "48", "96"}
    assert weather["error_table"]["0"]["bias_k"] == 0.0
    assert weather["obs"] == {"keep": 1}


async def test_weather_learning_runs_without_battery_capacity(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    store = _weather_coordinator(coordinator)
    coordinator.config = dataclasses.replace(
        coordinator.config, battery_capacity_kwh=None
    )
    coordinator._weather_learn_day = None
    noon = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    learned_mod.schedule_weather_learning(coordinator, noon, UTC)
    learned_mod.schedule_weather_learning(coordinator, noon, UTC)
    store.async_save.assert_called_once_with(coordinator.ems_learned)
    assert "error_table" in coordinator.ems_learned.weather
    next_day = datetime(2026, 6, 2, 0, 5, tzinfo=UTC)
    learned_mod.schedule_weather_learning(coordinator, next_day, UTC)
    assert store.async_save.call_count == 2


async def _setup_recording(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    """Set up ``entry`` and record the state seen when the first refresh starts."""
    seen: dict[str, Any] = {"modes": [], "calls": [], "gate": []}
    original = coordinator_module.AlphaEmsCoordinator.async_config_entry_first_refresh

    async def spy(self: Any) -> None:
        seen["modes"].append(self.control_mode)
        try:
            await original(self)
        finally:
            seen["calls_at_refresh_end"] = list(seen["calls"])
            seen["updates_at_refresh_end"] = list(seen["updates"])
            seen["gate"].append(self.ems_shadow._restart_gate_block())

    monkeypatch.setattr(
        coordinator_module.AlphaEmsCoordinator, "async_config_entry_first_refresh", spy
    )
    real_call = ServiceRegistry.async_call

    async def record_call(
        self: Any, domain: str, service: str, *args: Any, **kw: Any
    ) -> Any:
        seen["calls"].append((domain, service))
        return await real_call(self, domain, service, *args, **kw)

    real_update = ConfigEntries.async_update_entry
    seen["updates"] = []

    def record_update(self: Any, entry: Any, **kw: Any) -> bool:
        seen["updates"].append(kw)
        return real_update(self, entry, **kw)

    with (
        patch.object(ServiceRegistry, "async_call", record_call),
        patch.object(ConfigEntries, "async_update_entry", record_update),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
    return seen


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("active", "active"),
        ("trial", "trial"),
        ("off", "off"),
        ("shadow", "trial"),
        ("bogus", "off"),
    ],
)
async def test_stored_control_mode_is_set_before_first_refresh(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    monkeypatch: pytest.MonkeyPatch,
    stored: str,
    expected: str,
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={"control_mode": stored}
    )
    seen = await _setup_recording(hass, mock_config_entry, monkeypatch)
    assert seen["modes"] == [expected]
    # Up to the end of the first refresh no update (so no update listener and no
    # reload) touches the control mode; the select's own later restore may
    # still normalise the option, as before. The unrelated schema migration of
    # the fixture entry may write too.
    for kw in seen["updates_at_refresh_end"]:
        assert kw.get("options", {}).get("control_mode", stored) == stored


async def test_active_first_refresh_holds_the_gate_and_writes_nothing(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={"control_mode": "active"}
    )
    seen = await _setup_recording(hass, mock_config_entry, monkeypatch)
    assert seen["modes"] == ["active"]
    assert seen["calls_at_refresh_end"] == []
    gate = seen["gate"][0]
    assert gate is not None
    assert gate["pending"] is True
