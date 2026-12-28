"""Optional inverter grid import/export counters: read-only, off by default."""

from __future__ import annotations

import numpy as np
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_config_flow import open_options
from .test_investment_plan_unchanged import _night_problem, _wear

_KEYS = (
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY,
)


class _Entry:
    def __init__(self, options=None):
        self.data: dict = {}
        self.options = options or {}


def test_keys_are_stable() -> None:
    assert _KEYS == (
        "inverter_grid_import_energy_entity",
        "inverter_grid_export_energy_entity",
    )


def test_config_default_is_none_for_both() -> None:
    cfg = SourceConfig.from_entry(_Entry())
    assert cfg.inverter_grid_import_energy_entity is None
    assert cfg.inverter_grid_export_energy_entity is None


def test_config_exposes_both_entity_ids() -> None:
    cfg = SourceConfig.from_entry(
        _Entry({_KEYS[0]: "sensor.inv_in", _KEYS[1]: "sensor.inv_out"})
    )
    assert cfg.inverter_grid_import_energy_entity == "sensor.inv_in"
    assert cfg.inverter_grid_export_energy_entity == "sensor.inv_out"


def test_battery_plan_identical_with_default_configuration() -> None:
    """Default config: the executed night plan is the same as with the options."""
    wear = _wear({}).eur_per_dc_kwh
    a = build_and_solve(_night_problem(wear))
    wear_on = _wear({_KEYS[0]: "sensor.a", _KEYS[1]: "sensor.b"}).eur_per_dc_kwh
    b = build_and_solve(_night_problem(wear_on))
    assert float(a.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(a.charge_ac_kwh, b.charge_ac_kwh)
    assert np.array_equal(a.discharge_ac_kwh, b.discharge_ac_kwh)
    assert np.array_equal(a.soc_kwh, b.soc_kwh)
    assert a.emergency_floor_kwh == b.emergency_floor_kwh
    assert a.physical_floor_kwh == b.physical_floor_kwh


async def test_advanced_page_saves_keeps_and_clears(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    schema = {str(k) for k in result["data_schema"].schema}
    for key in _KEYS:
        assert key in schema and f"clear_{key}" in schema
    # Serialise like the frontend, then submit.
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {_KEYS[0]: "sensor.inv_in", _KEYS[1]: "sensor.inv_out"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[_KEYS[0]] == "sensor.inv_in"
    assert setup_integration.options[_KEYS[1]] == "sensor.inv_out"

    # Empty submit keeps both.
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[_KEYS[0]] == "sensor.inv_in"
    assert setup_integration.options[_KEYS[1]] == "sensor.inv_out"

    # Ticking one clear box clears only that key.
    result = await open_options(hass, setup_integration.entry_id, "advanced")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {f"clear_{_KEYS[0]}": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup_integration.options[_KEYS[0]] is None
    assert setup_integration.options[_KEYS[1]] == "sensor.inv_out"
