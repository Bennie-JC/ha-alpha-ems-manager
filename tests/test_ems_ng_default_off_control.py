"""Every active control path added since beta.58 is OFF by default.

Two installs are proved: an entry migrated from the literal beta.58 fixture
(config entry 2.1 -> 2.2) and a fresh entry created through the config flow.
In both, the effective value of every control flag is its off value, and a
recording wrapper over ``hass.services.async_call`` sees no write call during
several refresh cycles. The wrapper sits on the one method every module uses,
so it covers EV, climate, water heater and battery alike, whichever service the
battery adapter picks.

An AST scan pins the set of modules that call ``services.async_call``, so a new
caller fails here until it is classified as write or read-only.
"""

from __future__ import annotations

import ast
import copy
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceRegistry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    SOLCAST_DOMAIN,
    SOLCAST_SERVICE_DIAGNOSTIC,
    SOLCAST_SERVICE_QUERY_FORECAST,
    WEATHER_DOMAIN,
    WEATHER_SERVICE_GET_FORECASTS,
)

from .conftest import TEST_TIMEZONE, set_sensor
from .fixtures.beta58_seed import (
    BETA58_OPTIONS_FIXTURE,
    DATA_KEYS,
    SOURCE_STATES,
    plant_documents,
)
from .test_config_flow import battery_step, grid_step, start, submit, user_step

#: The retired option value, spelled out for these tests.
STEERING_LEGACY_DP = "legacy_dp"

COMPONENT_DIR = Path("custom_components/alpha_ems_manager")

WRITE_MODULES = {"easee_write", "airco_write", "boiler_write", "alphaess_adapter"}
READ_ONLY_MODULES = {"solcast_source", "weather_source"}

#: The only services a default install may call: forecast reads.
READ_ONLY_CALLS = {
    (WEATHER_DOMAIN, WEATHER_SERVICE_GET_FORECASTS),
    (SOLCAST_DOMAIN, SOLCAST_SERVICE_DIAGNOSTIC),
    (SOLCAST_DOMAIN, SOLCAST_SERVICE_QUERY_FORECAST),
}

#: (option key, default constant name, expected off value).
OFF_FLAGS = (
    (const.CONF_STEERING, "DEFAULT_STEERING", STEERING_LEGACY_DP),
    (
        const.CONF_CONTROL_EXECUTION_ENABLED,
        "DEFAULT_CONTROL_EXECUTION_ENABLED",
        False,
    ),
    (const.CONF_EV_PLANNING_ENABLED, "DEFAULT_EV_PLANNING_ENABLED", False),
    (const.CONF_EV_CONTROL_ENABLED, "DEFAULT_EV_CONTROL_ENABLED", False),
    (const.CONF_BOILER_FORECAST_ENABLED, "DEFAULT_BOILER_FORECAST_ENABLED", False),
    (const.CONF_BOILER_CONTROL_CONFIRMED, "DEFAULT_BOILER_CONTROL_CONFIRMED", False),
    (const.CONF_BOILER_CONTROL_ENABLED, "DEFAULT_BOILER_CONTROL_ENABLED", False),
    (const.CONF_BOILER_PLANNING_ENABLED, "DEFAULT_BOILER_PLANNING_ENABLED", False),
    (const.CONF_AIRCO_PLANNING_ENABLED, "DEFAULT_AIRCO_PLANNING_ENABLED", False),
    (const.CONF_AIRCO_CONTROL_ENABLED, "DEFAULT_AIRCO_CONTROL_ENABLED", False),
    (const.CONF_WEATHER_LOAD_ENABLED, "DEFAULT_WEATHER_LOAD_ENABLED", False),
    (const.CONF_HORIZON_EXTENDED_ENABLED, "DEFAULT_HORIZON_EXTENDED_ENABLED", False),
    (const.CONF_EXPORT_FLOOR_EUR_KWH, "DEFAULT_EXPORT_FLOOR_EUR_KWH", ""),
    (const.CONF_FEED_IN_FEE_EUR_KWH, "DEFAULT_FEED_IN_FEE_EUR_KWH", 0.0),
    (const.CONF_TARIFF_RULES_FROM, "DEFAULT_TARIFF_RULES_FROM", ""),
)

CYCLES = 3


def _effective(entry: MockConfigEntry, key: str, default_name: str) -> Any:
    merged = {**entry.data, **entry.options}
    return merged.get(key, getattr(const, default_name))


def _assert_every_flag_off(entry: MockConfigEntry) -> None:
    for key, default_name, off_value in OFF_FLAGS:
        assert _effective(entry, key, default_name) == off_value, key


def _record_calls(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> list:
    """Record every service call from any module, and never call through."""
    calls: list[tuple[str, str]] = []

    async def record(
        self: ServiceRegistry, domain: str, service: str, *args: Any, **kwargs: Any
    ) -> None:
        calls.append((domain, service))

    # ``ServiceRegistry`` uses ``__slots__``, so the class is patched.
    monkeypatch.setattr(ServiceRegistry, "async_call", record)
    return calls


def _seed_sources(hass: HomeAssistant) -> None:
    for entity_id, state, unit, device_class, state_class in SOURCE_STATES:
        set_sensor(hass, entity_id, state, unit, device_class, state_class)


async def _drive_cycles(hass: HomeAssistant, entry: MockConfigEntry, freezer) -> None:
    assert entry.state is ConfigEntryState.LOADED
    coordinator = entry.runtime_data
    for _ in range(CYCLES):
        freezer.tick(timedelta(minutes=15))
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        # Not vacuous: the coordinator ran and produced data this cycle.
        assert coordinator.last_update_success
        assert coordinator.data is not None


def _assert_no_write(calls: list[tuple[str, str]]) -> None:
    assert [c for c in calls if c not in READ_ONLY_CALLS] == []


async def test_migrated_beta58_entry_has_every_control_path_off(
    hass: HomeAssistant,
    hass_storage: dict,
    frank_config_entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    freezer,
) -> None:
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    _seed_sources(hass)
    hass_storage.update(copy.deepcopy(plant_documents("placeholder")))
    merged = {
        **BETA58_OPTIONS_FIXTURE,
        "frank_entry_id": frank_config_entry.entry_id,
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test EMS",
        data={k: v for k, v in merged.items() if k in DATA_KEYS},
        options={k: v for k, v in merged.items() if k not in DATA_KEYS},
        version=2,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    hass_storage.update(copy.deepcopy(plant_documents(entry.entry_id)))
    assert (entry.version, entry.minor_version) == (2, 1)
    calls = _record_calls(hass, monkeypatch)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    _assert_every_flag_off(entry)
    assert _effective(entry, const.CONF_STEERING, "DEFAULT_STEERING") == (
        STEERING_LEGACY_DP
    )
    await _drive_cycles(hass, entry, freezer)
    _assert_no_write(calls)


async def test_fresh_config_flow_entry_has_every_control_path_off(
    hass: HomeAssistant,
    hass_storage: dict,
    source_entities: None,
    frank_config_entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    freezer,
) -> None:
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    _seed_sources(hass)
    result = await start(hass)
    result = await submit(hass, result["flow_id"], user_step())
    result = await submit(hass, result["flow_id"], battery_step())
    result = await submit(
        hass, result["flow_id"], {const.CONF_PV_POWER_ENTITY: "sensor.test_pv_power"}
    )
    result = await submit(hass, result["flow_id"], grid_step())
    calls = _record_calls(hass, monkeypatch)
    result = await submit(
        hass,
        result["flow_id"],
        {const.CONF_FRANK_ENTRY_ID: frank_config_entry.entry_id},
    )
    assert result["type"] == "create_entry"
    entry = result["result"]
    hass_storage.update(copy.deepcopy(plant_documents(entry.entry_id)))
    await hass.async_block_till_done()

    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    _assert_every_flag_off(entry)
    await _drive_cycles(hass, entry, freezer)
    _assert_no_write(calls)


def test_only_the_six_classified_modules_call_a_service() -> None:
    callers = set()
    for path in sorted(COMPONENT_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "async_call"
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "services"
            ):
                callers.add(path.stem)
    assert not WRITE_MODULES & READ_ONLY_MODULES
    assert callers == WRITE_MODULES | READ_ONLY_MODULES
