"""Invented beta.63 option set for the upgrade test of the actuation path.

Pytest-free and standard library only, like ``beta58_seed.py``. Everything here
is invented (``*.test_*`` entity ids, round numbers); it holds no household data.
"""

from __future__ import annotations

from typing import Any

ENTRY_ID = "01TESTBETA63ENTRY"

#: The config-entry minor version a beta.63 installation stores.
BETA63_MINOR_VERSION = 8

#: Invented device entities the beta.63 entry points at.
BOILER = "water_heater.test_boiler"
AIRCO = "climate.test_airco"
EV_CHARGER = "test-ev-charger-device"

#: ``data`` of a beta.63 entry (sources and hardware, invented).
BETA63_DATA: dict[str, Any] = {
    "name": "Test Home",
    "battery_capacity_kwh": 10.0,
    "battery_max_charge_kw": 5.0,
    "battery_max_discharge_kw": 5.0,
    "battery_power_sign": "positive_charges",
    "grid_power_sign": "positive_imports",
    "has_pv": True,
    "use_pv_forecast": False,
}

#: ``options`` of a beta.63 entry: the old per-device execution flags are on, the
#: outage automatic control is off and the mode is still the old ``shadow``.
BETA63_OPTIONS: dict[str, Any] = {
    "control_horizon_minutes": 45,
    "control_mode": "shadow",
    "control_execution_enabled": True,
    "ev_control_enabled": True,
    "ev_charger_device": EV_CHARGER,
    "ev_max_current_a": 16,
    "boiler_control_enabled": True,
    "boiler_device": BOILER,
    "airco_control_enabled": True,
    "airco_device": AIRCO,
    "outage_automatic_control": False,
}
