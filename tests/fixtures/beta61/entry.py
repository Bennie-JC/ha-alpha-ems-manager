"""Invented beta.61 config entry (version 2, minor 5) for the 2.5 -> 2.7 tests.

Standard library only. Every value is made up: ``sensor.test_*`` entity ids and
round numbers; no household data.
"""

from __future__ import annotations

from typing import Any

ENTRY_ID = "01TESTBETA61ENTRY"
TITLE = "Test Home"
VERSION = 2
MINOR_VERSION = 5

DATA: dict[str, Any] = {
    "name": "Test Home",
    "house_load_entity": "sensor.test_house_load",
    "battery_soc_entity": "sensor.test_battery_soc",
}
#: Options a beta.61 entry carries: kept ones, plus two retired keys.
OPTIONS: dict[str, Any] = {
    "control_horizon_minutes": 45,
    "steering": "ems_lp",
    "custom_note": [1, 2, 3],
    "ev_label": "Test car",
    "boiler_control_confirmed": True,
}
#: Supplier options of a beta.61 entry that never confirmed a profile version.
SUPPLIER_OPTIONS: dict[str, Any] = {
    "supplier_id": "test-supplier",
    "contract_id": "test-contract",
}
