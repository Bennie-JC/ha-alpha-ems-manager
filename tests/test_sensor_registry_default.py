"""Ten technical sensors are disabled by default on new installs (#5322)."""

from __future__ import annotations

import inspect
from unittest.mock import patch

from homeassistant.helpers import entity_registry as er

from custom_components.alpha_ems_manager import diagnostics, sensor
from custom_components.alpha_ems_manager.diagnostics import _sensor_states_block

from . import upgrade_fixtures as uf
from .test_option_gated_sensor_cleanup import _entry, _setup, _unique_ids

DISABLED_BY_DEFAULT = frozenset(
    {
        "emergency_weather_warnings",
        "emergency_interruptions",
        "emergency_reserve_cost",
        "emergency_sources",
        "measured_load_so_far",
        "expected_remaining_load",
        "ng_solve_time",
        "forecast_error_trend_load",
        "forecast_error_trend_pv",
        "outage_shadow_decision",
    }
)


def _all_descriptions() -> list:
    """Every description from the module-level tuples, independent of options."""
    return [
        *sensor.SENSORS,
        *sensor.EMERGENCY_RESERVE_SENSORS,
        *sensor.EXPECTATION_SENSORS,
        *sensor.EXPECTATION_TOTAL_SENSORS,
        *sensor.EXPECTATION_EV_DAY_SENSORS,
        sensor.EXPECTATION_EV_SENSOR,
        sensor.EXPECTATION_HEATING_COOLING_SENSOR,
        sensor.EXPECTATION_BOILER_SENSOR,
        *sensor.EXPECTATION_AIRCO_SENSORS,
        *sensor.OUTAGE_SENSORS,
        *sensor.FORECAST_ERROR_TREND_SENSORS,
    ]


def test_ten_keys_are_disabled_and_all_others_enabled() -> None:
    """AC-1 and AC-2: looked up in the module tuples, not through option gating."""
    by_key = {d.key: d for d in _all_descriptions()}
    # AC-2: the test fails if a key is missing from every tuple.
    assert set(by_key) >= DISABLED_BY_DEFAULT
    assert "forecast_error_trend_cop" in by_key
    for key in DISABLED_BY_DEFAULT:
        assert by_key[key].entity_registry_enabled_default is False, key
    for key, description in by_key.items():
        if key in DISABLED_BY_DEFAULT or key in sensor.DUPLICATE_SENSOR_KEYS:
            continue
        assert description.entity_registry_enabled_default is True, key


async def test_existing_enabled_entry_is_not_touched(
    hass, mock_config_entry, source_entities
) -> None:
    """AC-3: setup writes no update to an already enabled registry entry."""
    entry = _entry(hass, mock_config_entry)
    row = uf.register_sensor(hass, entry, "ng_solve_time")
    assert row.disabled_by is None
    with patch.object(
        er.EntityRegistry, "async_update_entity", autospec=True
    ) as update:
        await _setup(hass, entry)
    assert f"{entry.entry_id}_ng_solve_time" in _unique_ids(hass, entry)
    assert er.async_get(hass).async_get(row.entity_id).disabled_by is None
    assert all(call.args[1] != row.entity_id for call in update.call_args_list)


async def test_disabled_keys_are_still_created_and_evaluated(
    hass, mock_config_entry, source_entities
) -> None:
    """AC-4: the flag only changes the registry default; descriptions stay."""
    entry = _entry(hass, mock_config_entry)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    created = {d.key for d in sensor.created_sensor_descriptions(coordinator)}
    always = {
        "ng_solve_time",
        "measured_load_so_far",
        "expected_remaining_load",
        "forecast_error_trend_load",
        "forecast_error_trend_pv",
    }
    assert always <= created
    # New installs: the rows exist but are disabled by the integration default.
    registry = er.async_get(hass)
    for key in always:
        entity_id = registry.async_get_entity_id(
            "sensor", sensor.DOMAIN, f"{entry.entry_id}_{key}"
        )
        assert entity_id is not None, key
        assert registry.async_get(entity_id).disabled_by is (
            er.RegistryEntryDisabler.INTEGRATION
        )
    # The diagnostics block reads descriptions, never the registry flag.
    assert "entity_registry_enabled_default" not in inspect.getsource(
        diagnostics._sensor_states_block
    )
    assert isinstance(_sensor_states_block(coordinator), dict)
