"""Energy dashboard preferences reader: typed proposal, skip-not-raise, pure."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import energy_prefs
from custom_components.alpha_ems_manager.ems.forecast.energy_prefs import (
    DeviceConsumption,
    EnergyFlowMapping,
    EnergyPrefsProposal,
    parse_energy_prefs,
)

PREFS = {
    "energy_sources": [
        {
            "type": "grid",
            "flow_from": [
                {
                    "stat_energy_from": "sensor.grid_import_energy",
                    "stat_rate": "sensor.grid_import_power",
                }
            ],
            "flow_to": [{"stat_energy_to": "sensor.grid_export_energy"}],
        },
        {
            "type": "solar",
            "stat_energy_from": "sensor.pv_energy",
            "config_entry_solar_forecast": ["x"],
        },
        {
            "type": "battery",
            "stat_energy_from": "sensor.battery_discharge_energy",
            "stat_energy_to": "sensor.battery_charge_energy",
            "power_config": {"stat_rate": "sensor.battery_power"},
        },
    ],
    "device_consumption": [
        {"stat_consumption": "sensor.device_1_energy", "name": "Device 1"},
        {
            "stat_consumption": "sensor.device_2_energy",
            "stat_rate": "sensor.device_2_power",
        },
        {
            "stat_consumption": "sensor.device_3_energy",
            "included_in_stat": "sensor.device_1_energy",
        },
    ],
}


def test_none_and_empty_give_empty_proposal():
    assert parse_energy_prefs(None) == EnergyPrefsProposal()
    assert parse_energy_prefs({}) == EnergyPrefsProposal()
    assert parse_energy_prefs("junk") == EnergyPrefsProposal()  # type: ignore[arg-type]


def test_full_prefs_map_with_device_order():
    p = parse_energy_prefs(PREFS)
    assert p.grid_import == EnergyFlowMapping(
        "sensor.grid_import_energy", "sensor.grid_import_power"
    )
    assert p.grid_export == EnergyFlowMapping("sensor.grid_export_energy", None)
    assert p.pv == EnergyFlowMapping("sensor.pv_energy", None)
    assert p.battery_discharge == EnergyFlowMapping(
        "sensor.battery_discharge_energy", "sensor.battery_power"
    )
    assert p.battery_charge == EnergyFlowMapping(
        "sensor.battery_charge_energy", "sensor.battery_power"
    )
    assert p.devices == (
        DeviceConsumption("sensor.device_1_energy", None, "Device 1"),
        DeviceConsumption("sensor.device_2_energy", "sensor.device_2_power", None),
        DeviceConsumption("sensor.device_3_energy", None, None),
    )


def test_power_in_both_shapes_and_none_when_absent():
    prefs = {
        "energy_sources": [
            {
                "type": "solar",
                "stat_energy_from": "sensor.a",
                "stat_rate": "sensor.a_power",
            },
            {
                "type": "grid",
                "flow_from": [
                    {
                        "stat_energy_from": "sensor.b",
                        "power_config": {"stat_rate": "sensor.b_power"},
                    }
                ],
            },
        ]
    }
    p = parse_energy_prefs(prefs)
    assert p.pv.power == "sensor.a_power"
    assert p.grid_import.power == "sensor.b_power"
    assert (
        parse_energy_prefs(
            {"energy_sources": [{"type": "solar", "stat_energy_from": "sensor.a"}]}
        ).pv.power
        is None
    )


def test_grid_power_list_is_shared_for_import():
    prefs = {
        "energy_sources": [
            {
                "type": "grid",
                "flow_from": [{"stat_energy_from": "sensor.i"}],
                "power": [{"stat_rate": "sensor.grid_power"}],
            }
        ]
    }
    assert parse_energy_prefs(prefs).grid_import.power == "sensor.grid_power"


def test_malformed_entries_skipped_others_survive():
    prefs = {
        "energy_sources": [
            "junk",
            {"type": "solar"},
            {"type": "solar", "stat_energy_from": 5},
            {"type": "mystery", "stat_energy_from": "sensor.x"},
            {
                "type": "grid",
                "flow_from": [
                    None,
                    {"stat_energy_from": ""},
                    {"stat_energy_from": "sensor.ok"},
                ],
                "flow_to": "bad",
            },
            {"type": "solar", "stat_energy_from": "sensor.pv_ok"},
        ],
        "device_consumption": [
            None,
            {"name": "no id"},
            {"stat_consumption": 3},
            {
                "stat_consumption": "sensor.device_1_energy",
                "stat_rate": 7,
                "name": ["x"],
            },
            {"stat_consumption": "sensor.device_2_energy"},
        ],
    }
    p = parse_energy_prefs(prefs)
    assert p.grid_import == EnergyFlowMapping("sensor.ok")
    assert p.grid_export is None
    assert p.pv == EnergyFlowMapping("sensor.pv_ok")
    assert [d.stat_consumption for d in p.devices] == [
        "sensor.device_1_energy",
        "sensor.device_2_energy",
    ]
    assert p.devices[0].stat_rate is None and p.devices[0].name is None


def test_non_list_containers_do_not_raise():
    assert (
        parse_energy_prefs({"energy_sources": {}, "device_consumption": 4})
        == EnergyPrefsProposal()
    )


def test_proposal_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        parse_energy_prefs(PREFS).pv = None  # type: ignore[misc]


def test_module_imports_nothing_from_homeassistant():
    tree = ast.parse(Path(energy_prefs.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
