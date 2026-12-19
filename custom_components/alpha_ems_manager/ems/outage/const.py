"""Constants for outage management.

All values here are tunable defaults and unconfirmed starting values. They
are kept apart from the shared ``const.py`` and must never reuse the existing
``CONF_EMERGENCY_*`` or ``EMERGENCY_STOP_*`` keys.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Final

# --- Option keys -----------------------------------------------------------
CONF_OUTAGE_ENABLED: Final = "outage_enabled"
CONF_OUTAGE_SHADOW_MODE: Final = "outage_shadow_mode"
CONF_OUTAGE_AUTOMATIC_CONTROL: Final = "outage_automatic_control"
CONF_OUTAGE_BALANCE_PROFILE: Final = "outage_balance_profile"
CONF_OUTAGE_DETECT_PHASE_VOLTAGES: Final = "outage_detect_phase_voltages"
CONF_OUTAGE_DETECT_INVERTER_WORK_MODE: Final = "outage_detect_inverter_work_mode"
CONF_OUTAGE_WORK_MODE_BAD_VALUES: Final = "outage_work_mode_bad_values"
CONF_OUTAGE_NUMERIC_UPS_ENABLED: Final = "outage_numeric_ups_code_enabled"
CONF_OUTAGE_VOLTAGE_THRESHOLD_V: Final = "outage_voltage_threshold_v"
CONF_OUTAGE_CONFIRM_SECONDS: Final = "outage_confirm_seconds"
CONF_OUTAGE_PHASE_LIMIT_KW: Final = "outage_phase_limit_kw"
CONF_OUTAGE_DURATION_P50_HOURS: Final = "outage_duration_p50_hours"
CONF_OUTAGE_DURATION_P90_HOURS: Final = "outage_duration_p90_hours"
CONF_OUTAGE_DURATION_MARGIN: Final = "outage_duration_margin"
CONF_OUTAGE_MIN_DWELL_MINUTES: Final = "outage_min_dwell_minutes"
CONF_OUTAGE_STEP_UP_MINUTES: Final = "outage_step_up_minutes"
CONF_OUTAGE_SOLAR_CREDIT: Final = "outage_solar_credit"
CONF_OUTAGE_PROTECTED_EXTRA: Final = "outage_protected_extra"
CONF_OUTAGE_NETWORK_ALLOW_LIST: Final = "outage_network_allow_list"
CONF_OUTAGE_VITAL_DEVICES: Final = "outage_vital_devices"
CONF_OUTAGE_STALENESS_S: Final = "outage_staleness_s"
CONF_OUTAGE_AREAS: Final = "outage_areas"
CONF_OUTAGE_DEVICES: Final = "outage_devices"
CONF_OUTAGE_ENTITIES: Final = "outage_entities"

# --- Modes -----------------------------------------------------------------
OUTAGE_MODE_NORMAL: Final = "normal"
OUTAGE_MODE_COMFORT: Final = "comfort"
OUTAGE_MODE_SAVING: Final = "saving"
OUTAGE_MODE_SURVIVAL: Final = "survival"
OUTAGE_MODE_VITAL: Final = "vital"
OUTAGE_MODES: Final = (
    OUTAGE_MODE_NORMAL,
    OUTAGE_MODE_COMFORT,
    OUTAGE_MODE_SAVING,
    OUTAGE_MODE_SURVIVAL,
    OUTAGE_MODE_VITAL,
)

# --- Sensor keys -----------------------------------------------------------
# One value serves as entity key, ``translation_key`` and unique-id suffix.
SENSOR_OUTAGE_MODE: Final = "outage_mode"
SENSOR_OUTAGE_AUTONOMY: Final = "outage_autonomy"
SENSOR_OUTAGE_SAVINGS: Final = "outage_savings"
SENSOR_OUTAGE_STATUS: Final = "outage_status"
OUTAGE_SENSOR_KEYS: Final = (
    SENSOR_OUTAGE_MODE,
    SENSOR_OUTAGE_AUTONOMY,
    SENSOR_OUTAGE_SAVINGS,
    SENSOR_OUTAGE_STATUS,
)

# Caps of the per-area and per-device status attributes (recorder size): at
# most this many entries are listed, each label at most this long. Totals stay
# exact and `truncated` tells that entries were left out.
OUTAGE_STATUS_MAX_AREAS: Final = 10
OUTAGE_STATUS_MAX_DEVICES: Final = 20
OUTAGE_STATUS_MAX_LABEL_LEN: Final = 32

# --- Priorities ------------------------------------------------------------
PRIORITY_P0: Final = "p0"
PRIORITY_P1: Final = "p1"
PRIORITY_P2: Final = "p2"
PRIORITY_P3: Final = "p3"
PRIORITY_P4: Final = "p4"
OUTAGE_PRIORITIES: Final = (
    PRIORITY_P0,
    PRIORITY_P1,
    PRIORITY_P2,
    PRIORITY_P3,
    PRIORITY_P4,
)

# --- Allowed actions (an empty set of allowed actions means "never act") ----
ACTION_LIMIT: Final = "limit"
ACTION_PAUSE: Final = "pause"
ACTION_OFF: Final = "off"
OUTAGE_ACTIONS: Final = (ACTION_LIMIT, ACTION_PAUSE, ACTION_OFF)

# --- Balance profiles ------------------------------------------------------
BALANCE_MAX_COMFORT: Final = "max_comfort"
BALANCE_INTELLIGENT: Final = "intelligent"
BALANCE_MAX_AUTONOMY: Final = "max_autonomy"
OUTAGE_BALANCE_PROFILES: Final = (
    BALANCE_MAX_COMFORT,
    BALANCE_INTELLIGENT,
    BALANCE_MAX_AUTONOMY,
)

# --- Defaults (tunable, unconfirmed starting values) -----------------------
OUTAGE_STALENESS_S: Final = 120
DEFAULTS: Final[MappingProxyType[str, Any]] = MappingProxyType(
    {
        CONF_OUTAGE_SHADOW_MODE: True,
        CONF_OUTAGE_AUTOMATIC_CONTROL: False,
        CONF_OUTAGE_BALANCE_PROFILE: BALANCE_INTELLIGENT,
        CONF_OUTAGE_VOLTAGE_THRESHOLD_V: 150.0,
        CONF_OUTAGE_CONFIRM_SECONDS: 30,
        CONF_OUTAGE_PHASE_LIMIT_KW: 3.3,
        CONF_OUTAGE_DURATION_P50_HOURS: 4.0,
        CONF_OUTAGE_DURATION_P90_HOURS: 16.0,
        CONF_OUTAGE_DURATION_MARGIN: 0.15,
        CONF_OUTAGE_MIN_DWELL_MINUTES: 20,
        CONF_OUTAGE_STEP_UP_MINUTES: 60,
        CONF_OUTAGE_SOLAR_CREDIT: 0.0,
        CONF_OUTAGE_STALENESS_S: OUTAGE_STALENESS_S,
    }
)

# --- Protected categories ---------------------------------------------------
# Always protected, never removable. The options form can only add categories
# from OUTAGE_PROTECTED_OPTIONAL on top (CONF_OUTAGE_PROTECTED_EXTRA); a stored
# extra category is never dropped again.
OUTAGE_PROTECTED_BASE: Final = ("medical", "refrigeration", "network", "security")
OUTAGE_PROTECTED_OPTIONAL: Final = ("water", "heating_safety", "garage", "pets")

# --- Assumption ranges (min, max) for the options form ---------------------
OUTAGE_ASSUMPTION_RANGES: Final[MappingProxyType[str, tuple[float, float]]] = (
    MappingProxyType(
        {
            CONF_OUTAGE_PHASE_LIMIT_KW: (0.5, 25.0),
            CONF_OUTAGE_VOLTAGE_THRESHOLD_V: (50.0, 230.0),
            CONF_OUTAGE_DURATION_P50_HOURS: (0.5, 72.0),
            CONF_OUTAGE_DURATION_P90_HOURS: (1.0, 240.0),
            CONF_OUTAGE_MIN_DWELL_MINUTES: (1.0, 240.0),
        }
    )
)

# --- Detection source defaults (tunable, unconfirmed starting values) -------
DEFAULT_DETECTION_MAX_AGE_S: Final = 120.0
#: ``ups`` is not a default: that work mode is unconfirmed until the physical
#: test. A user can still add it to the BAD list.
DEFAULT_OUTAGE_WORK_MODES: Final = ("backup", "off_grid", "eps", "ups", "ups_mode")
#: Numeric UPS work-mode code (register 0x0440, value 2): matched as BAD unless
#: the user switched it off explicitly (unset counts as on while a work-mode
#: entity is configured or discovered). Wait (0), Bypass (3) and Fault (4) never
#: match: the work mode only releases a hold, it never limits discharge.
NUMERIC_UPS_CODE: Final = "2"

# --- Physical safety limits (synthetic, unconfirmed starting values) --------
# Not household data: placeholders until confirmed against the real devices.
SAFETY_COMPRESSOR_MIN_OFF_S: Final = 300.0
SAFETY_COMPRESSOR_MIN_ON_S: Final = 180.0
SAFETY_FROST_THRESHOLD_C: Final = 3.0
SAFETY_BOILER_MAX_OFF_S: Final = 8 * 3600.0
SAFETY_FRIDGE_MAX_OFF_S: Final = 4 * 3600.0
SAFETY_FREEZER_MAX_OFF_S: Final = 2 * 3600.0

# --- Simulation scenario defaults (synthetic, never owner data) --------------
SIM_STEP_S: Final = 60.0
SIM_EXAMPLE_CAPACITY_KWH: Final = 10.0
SIM_EXAMPLE_FLOOR_FRAC: Final = 0.1
SIM_EXAMPLE_DISCHARGE_EFFICIENCY: Final = 0.95
SIM_EXAMPLE_LOADS_KW: Final[MappingProxyType[str, float]] = MappingProxyType(
    {
        OUTAGE_MODE_NORMAL: 2.0,
        OUTAGE_MODE_COMFORT: 1.2,
        OUTAGE_MODE_SAVING: 0.7,
        OUTAGE_MODE_SURVIVAL: 0.35,
        OUTAGE_MODE_VITAL: 0.15,
    }
)
# Device age at the start of a scenario: long enough to be outside any dwell.
SIM_INITIAL_SECONDS_IN_STATE: Final = 86400.0

# --- Recovery (synthetic, unconfirmed starting values) -----------------------
RECOVERY_STABLE_GRID_SECONDS: Final = 300
RECOVERY_STAGGER_SECONDS: Final = 30
MAX_RESTORE_RETRIES: Final = 3
BOILER_RESTORE_TARGET_C: Final = 60
COMPRESSOR_DEFAULT_MIN_OFF_SECONDS: Final = 300
BOILER_HYGIENE_HOLD_SECONDS: Final = 600

#: True only once a runtime caller executes the outage plan (``outage_exec``,
#: ownership bridge, network shedding). Shipped False: nothing executes the
#: plan today, so ``lp_suspended_now`` must keep the normal LP running during a
#: confirmed outage. The executor wiring issue flips this to True.
OUTAGE_EXECUTOR_WIRED: Final = False

#: Distinct shadow days the validation gate needs before automatic control may
#: be enabled. The default is 7; options may raise it but never go below the
#: fixed minimum of 3.
OUTAGE_SHADOW_DAYS_DEFAULT: Final = 7
OUTAGE_SHADOW_DAYS_MIN: Final = 3
#: Optional options key (no form field) that raises the required days.
OPT_OUTAGE_SHADOW_DAYS_REQUIRED: Final = "outage_shadow_days_required"
