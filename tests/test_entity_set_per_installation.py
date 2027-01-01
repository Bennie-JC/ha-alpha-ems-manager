"""Characterisation pin of the entity set per installation type.

Records today's behaviour: for three synthetic installation types it pins the
sensor, binary_sensor, select and switch entities (key, unit, device_class and
state_class) and asserts every unique id is ``<entry_id>_<key>``. A later issue
that adds, removes or changes an entity updates the literal maps on purpose.
Synthetic data only.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_HAS_PV,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ENTITY,
    DOMAIN,
)

from .conftest import (
    BATTERY_POWER,
    BATTERY_SOC,
    GRID_POWER,
    HOUSE_LOAD,
    PV_POWER,
    TEST_TIMEZONE,
)

PLATFORMS = ("sensor", "binary_sensor", "select", "switch")

#: Source entities the ``mock_config_entry`` fixture already carries in its data.
_PV_BATTERY = {
    CONF_HAS_PV: True,
    CONF_PV_POWER_ENTITY: PV_POWER,
    CONF_BATTERY_SOC_ENTITY: BATTERY_SOC,
    CONF_BATTERY_POWER_ENTITY: BATTERY_POWER,
    CONF_GRID_POWER_ENTITY: GRID_POWER,
    CONF_HOUSE_LOAD_ENTITY: HOUSE_LOAD,
}

OPTION_SETS: dict[str, dict[str, object]] = {
    "minimal": {},
    "pv_battery": dict(_PV_BATTERY),
    "full": {
        **_PV_BATTERY,
        CONF_EV_CHARGER_ENTITY: "sensor.synthetic_charger",
        CONF_AIRCO_PLANNING_ENABLED: True,
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_EMERGENCY_RESERVE_ENABLED: True,
        CONF_EMERGENCY_CRITICAL_LOAD_KW: 1.0,
    },
}

#: platform -> {unique id suffix: (unit, device_class, state_class)}
EXPECTED: dict[str, dict[str, dict[str, tuple]]] = {
    "minimal": {
        "binary_sensor": {
            "grid_outage": (None, "problem", None),
            "problem": (None, "problem", None),
        },
        "select": {"control_mode": (None, None, None)},
        "sensor": {
            "actual_load_so_far": ("kWh", "energy", None),
            "measured_load_so_far": ("kWh", "energy", None),
            "battery_grid_charged_today": ("kWh", "energy", None),
            "battery_pv_charged_today": ("kWh", "energy", None),
            "battery_owner": (None, "enum", None),
            "battery_planned_power": ("kW", None, "measurement"),
            "battery_power": ("kW", "power", "measurement"),
            "battery_roi": ("%", None, None),
            "net_return_after_wear": ("EUR", "monetary", None),
            "savings_vs_no_battery": ("EUR", "monetary", None),
            "savings_vs_self_consumption": ("EUR", "monetary", None),
            "battery_soc": ("%", "battery", "measurement"),
            "battery_throughput": ("kWh", None, None),
            "battery_usable_energy": ("kWh", "energy_storage", "measurement"),
            "campaign_starts_today": (None, None, None),
            "control_state": (None, "enum", None),
            "economic_action": (None, "enum", None),
            "economic_value": ("EUR", "monetary", None),
            "ev_decision_reason": (None, "enum", None),
            "ev_status": (None, "enum", None),
            "expected_base_load": ("kWh", "energy", None),
            "expected_base_load_today": ("kWh", "energy", None),
            "expected_base_load_tomorrow": ("kWh", "energy", None),
            "expected_energy_cost": ("EUR", "monetary", None),
            "expected_house_load_today": ("kWh", "energy", None),
            "expected_house_load_tomorrow": ("kWh", "energy", None),
            "expected_net_export": ("kWh", "energy", None),
            "expected_net_import": ("kWh", "energy", None),
            "expected_pv": ("kWh", "energy", None),
            "expected_remaining_load": ("kWh", "energy", None),
            "export_price": ("EUR/kWh", None, "measurement"),
            "forecast_error_trend_load": ("kWh", None, "measurement"),
            "forecast_error_trend_pv": ("kWh", None, "measurement"),
            "forecast_reliability": ("%", None, None),
            "grid_power": ("kW", "power", "measurement"),
            "house_load_power": ("kW", "power", "measurement"),
            "import_price": ("EUR/kWh", None, "measurement"),
            "lp_plan_series": (None, None, None),
            "minimum_soc_forecast": (None, "timestamp", None),
            "next_planned_action": (None, "enum", None),
            "ng_active_strategy": (None, "enum", None),
            "ng_decision_reason": (None, "enum", None),
            "ng_decision_explanation": (None, None, None),
            "ng_equivalent_cycles_today": ("cycles", None, "total"),
            "ng_fallback_reason": (None, "enum", None),
            "ng_net_return_month": ("EUR", "monetary", "total"),
            "ng_net_return_today": ("EUR", "monetary", "total"),
            "ng_net_return_week": ("EUR", "monetary", "total"),
            "ng_net_return_year": ("EUR", "monetary", "total"),
            "ng_next_action": (None, "enum", None),
            "ng_plan_horizon": ("h", "duration", None),
            "ng_plan_net_cost": ("EUR", "monetary", None),
            "ng_solve_time": ("ms", None, "measurement"),
            "payback_battery": ("y", None, None),
            "system_status": (None, "enum", None),
            "battery_efficiency": ("%", None, "measurement"),
            "steering_status": (None, "enum", None),
            "solar_power": ("kW", "power", "measurement"),
        },
        "switch": {
            "ev_charge_now": (None, None, None),
        },
    },
    "pv_battery": {
        "binary_sensor": {
            "grid_outage": (None, "problem", None),
            "problem": (None, "problem", None),
        },
        "select": {"control_mode": (None, None, None)},
        "sensor": {
            "actual_load_so_far": ("kWh", "energy", None),
            "measured_load_so_far": ("kWh", "energy", None),
            "battery_grid_charged_today": ("kWh", "energy", None),
            "battery_pv_charged_today": ("kWh", "energy", None),
            "battery_owner": (None, "enum", None),
            "battery_planned_power": ("kW", None, "measurement"),
            "battery_power": ("kW", "power", "measurement"),
            "battery_roi": ("%", None, None),
            "net_return_after_wear": ("EUR", "monetary", None),
            "savings_vs_no_battery": ("EUR", "monetary", None),
            "savings_vs_self_consumption": ("EUR", "monetary", None),
            "battery_soc": ("%", "battery", "measurement"),
            "battery_throughput": ("kWh", None, None),
            "battery_usable_energy": ("kWh", "energy_storage", "measurement"),
            "campaign_starts_today": (None, None, None),
            "control_state": (None, "enum", None),
            "economic_action": (None, "enum", None),
            "economic_value": ("EUR", "monetary", None),
            "ev_decision_reason": (None, "enum", None),
            "ev_status": (None, "enum", None),
            "expected_base_load": ("kWh", "energy", None),
            "expected_base_load_today": ("kWh", "energy", None),
            "expected_base_load_tomorrow": ("kWh", "energy", None),
            "expected_energy_cost": ("EUR", "monetary", None),
            "expected_house_load_today": ("kWh", "energy", None),
            "expected_house_load_tomorrow": ("kWh", "energy", None),
            "expected_net_export": ("kWh", "energy", None),
            "expected_net_import": ("kWh", "energy", None),
            "expected_pv": ("kWh", "energy", None),
            "expected_remaining_load": ("kWh", "energy", None),
            "export_price": ("EUR/kWh", None, "measurement"),
            "forecast_error_trend_load": ("kWh", None, "measurement"),
            "forecast_error_trend_pv": ("kWh", None, "measurement"),
            "forecast_reliability": ("%", None, None),
            "grid_power": ("kW", "power", "measurement"),
            "house_load_power": ("kW", "power", "measurement"),
            "import_price": ("EUR/kWh", None, "measurement"),
            "lp_plan_series": (None, None, None),
            "minimum_soc_forecast": (None, "timestamp", None),
            "next_planned_action": (None, "enum", None),
            "ng_active_strategy": (None, "enum", None),
            "ng_decision_reason": (None, "enum", None),
            "ng_decision_explanation": (None, None, None),
            "ng_equivalent_cycles_today": ("cycles", None, "total"),
            "ng_fallback_reason": (None, "enum", None),
            "ng_net_return_month": ("EUR", "monetary", "total"),
            "ng_net_return_today": ("EUR", "monetary", "total"),
            "ng_net_return_week": ("EUR", "monetary", "total"),
            "ng_net_return_year": ("EUR", "monetary", "total"),
            "ng_next_action": (None, "enum", None),
            "ng_plan_horizon": ("h", "duration", None),
            "ng_plan_net_cost": ("EUR", "monetary", None),
            "ng_solve_time": ("ms", None, "measurement"),
            "payback_battery": ("y", None, None),
            "system_status": (None, "enum", None),
            "battery_efficiency": ("%", None, "measurement"),
            "steering_status": (None, "enum", None),
            "solar_power": ("kW", "power", "measurement"),
        },
        "switch": {
            "ev_charge_now": (None, None, None),
        },
    },
    "full": {
        "binary_sensor": {
            "grid_outage": (None, "problem", None),
            "problem": (None, "problem", None),
        },
        "select": {"control_mode": (None, None, None)},
        "sensor": {
            "actual_load_so_far": ("kWh", "energy", None),
            "measured_load_so_far": ("kWh", "energy", None),
            "battery_grid_charged_today": ("kWh", "energy", None),
            "battery_pv_charged_today": ("kWh", "energy", None),
            "battery_owner": (None, "enum", None),
            "battery_planned_power": ("kW", None, "measurement"),
            "battery_power": ("kW", "power", "measurement"),
            "battery_roi": ("%", None, None),
            "net_return_after_wear": ("EUR", "monetary", None),
            "savings_vs_no_battery": ("EUR", "monetary", None),
            "savings_vs_self_consumption": ("EUR", "monetary", None),
            "battery_soc": ("%", "battery", "measurement"),
            "battery_throughput": ("kWh", None, None),
            "battery_usable_energy": ("kWh", "energy_storage", "measurement"),
            "campaign_starts_today": (None, None, None),
            "control_state": (None, "enum", None),
            "economic_action": (None, "enum", None),
            "economic_value": ("EUR", "monetary", None),
            "emergency_backup_hours": ("h", "duration", None),
            "emergency_interruptions": ("interruptions", None, None),
            "emergency_reserve_cost": ("EUR", "monetary", None),
            "emergency_reserve_kwh": ("kWh", "energy_storage", None),
            "emergency_reserve_percent": ("%", None, None),
            "emergency_reserve_reason": (None, None, None),
            "emergency_sources": ("sources", None, None),
            "emergency_weather_warnings": ("warnings", None, None),
            "ev_decision_reason": (None, "enum", None),
            "ev_status": (None, "enum", None),
            "expected_base_load": ("kWh", "energy", None),
            "expected_base_load_today": ("kWh", "energy", None),
            "expected_base_load_tomorrow": ("kWh", "energy", None),
            "boiler_legionella_next": (None, "timestamp", None),
            "expected_airco_today": ("kWh", "energy", None),
            "expected_airco_tomorrow": ("kWh", "energy", None),
            "expected_boiler": ("kWh", "energy", None),
            "expected_energy_cost": ("EUR", "monetary", None),
            "expected_heating_cooling": ("kWh", "energy", None),
            "expected_house_load_today": ("kWh", "energy", None),
            "expected_house_load_tomorrow": ("kWh", "energy", None),
            "expected_net_export": ("kWh", "energy", None),
            "expected_net_import": ("kWh", "energy", None),
            "expected_pv": ("kWh", "energy", None),
            "expected_remaining_load": ("kWh", "energy", None),
            "export_price": ("EUR/kWh", None, "measurement"),
            "forecast_error_trend_cop": ("kWh", None, "measurement"),
            "forecast_error_trend_load": ("kWh", None, "measurement"),
            "forecast_error_trend_pv": ("kWh", None, "measurement"),
            "forecast_reliability": ("%", None, None),
            "grid_power": ("kW", "power", "measurement"),
            "house_load_power": ("kW", "power", "measurement"),
            "import_price": ("EUR/kWh", None, "measurement"),
            "lp_plan_series": (None, None, None),
            "minimum_soc_forecast": (None, "timestamp", None),
            "next_planned_action": (None, "enum", None),
            "ng_active_strategy": (None, "enum", None),
            "ng_decision_reason": (None, "enum", None),
            "ng_decision_explanation": (None, None, None),
            "ng_equivalent_cycles_today": ("cycles", None, "total"),
            "ng_fallback_reason": (None, "enum", None),
            "ng_net_return_month": ("EUR", "monetary", "total"),
            "ng_net_return_today": ("EUR", "monetary", "total"),
            "ng_net_return_week": ("EUR", "monetary", "total"),
            "ng_net_return_year": ("EUR", "monetary", "total"),
            "ng_next_action": (None, "enum", None),
            "ng_plan_horizon": ("h", "duration", None),
            "ng_plan_net_cost": ("EUR", "monetary", None),
            "ng_solve_time": ("ms", None, "measurement"),
            "payback_battery": ("y", None, None),
            "system_status": (None, "enum", None),
            "battery_efficiency": ("%", None, "measurement"),
            "steering_status": (None, "enum", None),
            "solar_power": ("kW", "power", "measurement"),
        },
        "switch": {
            "ev_charge_now": (None, None, None),
        },
    },
}


@pytest.fixture(params=sorted(OPTION_SETS))
async def installation(
    request: pytest.FixtureRequest,
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> tuple[str, MockConfigEntry]:
    """Set up the integration with one of the three option sets."""
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={**mock_config_entry.options, **OPTION_SETS[request.param]},
        version=mock_config_entry.version,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return request.param, entry


def _plain(value: object) -> str | None:
    """Return an enum's value (or the plain string) so the pins read as literals."""
    return None if value is None else str(getattr(value, "value", value))


def _entity_map(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    prefix = f"{entry.entry_id}_"
    found: dict[str, dict[str, tuple]] = {p: {} for p in PLATFORMS}
    for ent in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        assert ent.domain in PLATFORMS, ent.entity_id
        assert ent.unique_id.startswith(prefix), ent.unique_id
        key = ent.unique_id.removeprefix(prefix)
        assert ent.unique_id == f"{entry.entry_id}_{key}"
        found[ent.domain][key] = (
            _plain(ent.unit_of_measurement),
            _plain(ent.device_class or ent.original_device_class),
            _plain((ent.capabilities or {}).get("state_class")),
        )
    return {p: dict(sorted(v.items())) for p, v in found.items()}


async def test_entity_set_per_installation(
    hass: HomeAssistant, installation: tuple[str, MockConfigEntry]
) -> None:
    name, entry = installation
    assert _entity_map(hass, entry) == EXPECTED[name]
