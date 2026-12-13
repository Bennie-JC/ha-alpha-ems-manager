"""Option keys, defaults and reason codes of the pure EV core.

SoC values are fractions 0..1 internally; energies are kWh; distances km.
Existing EV keys in the integration ``const.py`` are not redefined here.
"""

from __future__ import annotations

from typing import Final

CONF_EV_SOC_ENTITY: Final = "ev_soc_entity"
CONF_EV_BATTERY_KWH: Final = "ev_battery_kwh"
CONF_EV_MIN_SOC: Final = "ev_min_soc"
CONF_EV_TARGET_SOC: Final = "ev_target_soc"
CONF_EV_CHARGE_LIMIT: Final = "ev_charge_limit"
CONF_EV_CHARGE_EFFICIENCY: Final = "ev_charge_efficiency"
CONF_EV_PHASES: Final = "ev_phases"
CONF_EV_MANUAL_KWH: Final = "ev_manual_kwh"
CONF_EV_MANUAL_KM: Final = "ev_manual_km"
CONF_EV_KWH_PER_100KM: Final = "ev_kwh_per_100km"
CONF_EV_DEPARTURE_WEEKDAYS: Final = "ev_departure_weekdays"

DEFAULT_EV_MIN_SOC: Final = 0.2
DEFAULT_EV_TARGET_SOC: Final = 0.8
DEFAULT_EV_CHARGE_LIMIT: Final = 1.0
DEFAULT_EV_CHARGE_EFFICIENCY: Final = 0.9
DEFAULT_EV_PHASES: Final = 1

SOURCE_SOC: Final = "soc"
SOURCE_MANUAL_KWH: Final = "manual_kwh"
SOURCE_MANUAL_KM: Final = "manual_km"
SOURCE_NONE: Final = "none"

REASON_OK: Final = "ok"
REASON_ALREADY_AT_TARGET: Final = "already_at_target"
REASON_NO_INPUT: Final = "no_input"
REASON_INVALID_SOC: Final = "invalid_soc"
REASON_INVALID_TARGET: Final = "invalid_target"
REASON_INVALID_BATTERY: Final = "invalid_battery_kwh"
REASON_INVALID_LIMIT: Final = "invalid_charge_limit"
REASON_INVALID_EFFICIENCY: Final = "invalid_efficiency"
REASON_INVALID_MANUAL_KWH: Final = "invalid_manual_kwh"
REASON_INVALID_MANUAL_KM: Final = "invalid_manual_km"
REASON_INVALID_CONSUMPTION: Final = "invalid_kwh_per_100km"
