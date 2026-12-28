"""Option keys, defaults and reason codes of the pure EV core.

SoC values are fractions 0..1 internally; energies are kWh; distances km.
Existing EV keys in the integration ``const.py`` are not redefined here.
"""

from __future__ import annotations

from typing import Final

CONF_EV_SOC_ENTITY: Final = "ev_soc_entity"
CONF_EV_BATTERY_KWH: Final = "ev_battery_kwh"
CONF_EV_MIN_SOC: Final = "ev_min_soc"
#: Fallback for a stale or missing SoC: plan towards this fraction of the
#: battery once the wait has passed. Unset or 0 = off (no plan, ``soc_stale``).
CONF_EV_UNKNOWN_SOC_MIN_TARGET: Final = "ev_unknown_soc_min_target"
#: Minutes after plug-in the plan waits for a fresh SoC before the fallback.
CONF_EV_UNKNOWN_SOC_WAIT_MIN: Final = "ev_unknown_soc_wait_min"
DEFAULT_EV_UNKNOWN_SOC_WAIT_MIN: Final = 30.0
CONF_EV_TARGET_SOC: Final = "ev_target_soc"
#: Optional car-integration entity with the car's own charge limit (percent).
CONF_EV_CHARGE_LIMIT_ENTITY: Final = "ev_charge_limit_entity"
#: Explicit switch: the Alpha EMS ``ev_target_soc`` wins over the car's limit.
CONF_EV_TARGET_SOC_OVERRIDE: Final = "ev_target_soc_override"
DEFAULT_EV_TARGET_SOC_OVERRIDE: Final = False
CONF_EV_CHARGE_EFFICIENCY: Final = "ev_charge_efficiency"
CONF_EV_PHASES: Final = "ev_phases"
CONF_EV_MANUAL_KWH: Final = "ev_manual_kwh"
CONF_EV_MANUAL_KM: Final = "ev_manual_km"
CONF_EV_KWH_PER_100KM: Final = "ev_kwh_per_100km"
CONF_EV_DEPARTURE_WEEKDAYS: Final = "ev_departure_weekdays"
# Stored form of the weekday departures: one optional "HH:MM:SS" string per weekday
# (Monday first). Resolution order for a day: weekday time, else the legacy
# ``ev_departure_time`` (default departure), else no departure. Nothing is migrated:
# stored entries without these keys keep working through the legacy key.
CONF_EV_DEPARTURE_MON: Final = "ev_departure_mon"
CONF_EV_DEPARTURE_TUE: Final = "ev_departure_tue"
CONF_EV_DEPARTURE_WED: Final = "ev_departure_wed"
CONF_EV_DEPARTURE_THU: Final = "ev_departure_thu"
CONF_EV_DEPARTURE_FRI: Final = "ev_departure_fri"
CONF_EV_DEPARTURE_SAT: Final = "ev_departure_sat"
CONF_EV_DEPARTURE_SUN: Final = "ev_departure_sun"
EV_DEPARTURE_DAY_KEYS: Final = (
    CONF_EV_DEPARTURE_MON,
    CONF_EV_DEPARTURE_TUE,
    CONF_EV_DEPARTURE_WED,
    CONF_EV_DEPARTURE_THU,
    CONF_EV_DEPARTURE_FRI,
    CONF_EV_DEPARTURE_SAT,
    CONF_EV_DEPARTURE_SUN,
)
# Optional charger window (local "HH:MM:SS"): the shadow plan schedules steps only
# inside it, also when it runs past midnight. Both bounds must be set to apply.
CONF_EV_WINDOW_START: Final = "ev_window_start"
CONF_EV_WINDOW_END: Final = "ev_window_end"
# Charge stop time (local "HH:MM[:SS]"): the car itself stops charging then, so the
# plan allows no step at or after it until the charger window opens (or the
# departure). The bound only applies while ``ev_charge_stop_enabled`` is on (OFF by
# default: live plans stay as before). Once on, a missing time key means the
# default and an empty value disables the bound.
CONF_EV_CHARGE_STOP_ENABLED: Final = "ev_charge_stop_enabled"
DEFAULT_EV_CHARGE_STOP_ENABLED: Final = False
CONF_EV_CHARGE_STOP_TIME: Final = "ev_charge_stop_time"
DEFAULT_EV_CHARGE_STOP_TIME: Final = "02:30"
WINDOW_SOURCE_OPTION: Final = "option"
WINDOW_SOURCE_NONE: Final = "none"
SOURCE_LEARNED_EFFICIENCY: Final = "learned_efficiency"
# Optional grid import limit in kW (consumed by later EV planning issues).
CONF_EV_GRID_IMPORT_LIMIT_KW: Final = "ev_grid_import_limit_kw"
# Entities of the car and the charger (all optional, no brand-specific code).
# The cable-connected entity is ``ev_charger_entity`` and the charge-power sensor
# is ``ev_power_entity``; both live in the integration ``const.py``.
CONF_EV_STATE_ENTITY: Final = "ev_state_entity"
CONF_EV_ENERGY_ADDED_ENTITY: Final = "ev_energy_added_entity"
CONF_EV_CHARGE_SWITCH_ENTITY: Final = "ev_charge_switch_entity"
CONF_EV_CURRENT_NUMBER_ENTITY: Final = "ev_current_number_entity"
CONF_EV_POWER_NUMBER_ENTITY: Final = "ev_power_number_entity"
CONF_EV_MODE_SELECT_ENTITY: Final = "ev_mode_select_entity"

DEFAULT_EV_MIN_SOC: Final = 0.2
DEFAULT_EV_TARGET_SOC: Final = 0.8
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

# Sensor health (ems/ev/health.py). Generous default: slow cloud chargers and
# cars may report only every few minutes, so staleness must not trip too early.
DEFAULT_MAX_READING_AGE_S: Final = 1800.0
# A parked car often reports an unchanged SoC for hours: the SoC alone is
# accepted up to this age (24 h); its age is exposed as ``soc_age_min``.
DEFAULT_PARKED_SOC_MAX_AGE_S: Final = 24 * 3600.0
DEFAULT_MAX_POWER_KW: Final = 50.0
# An energy counter may drop by this fraction of its previous value (rounding,
# resolution) before it counts as a reset or glitch.
ENERGY_DROP_TOLERANCE_KWH: Final = 0.5

HEALTH_OK: Final = "ok"
HEALTH_STALE: Final = "stale"
HEALTH_IMPLAUSIBLE: Final = "implausible"
HEALTH_UNAVAILABLE: Final = "unavailable"

# Charger control modes (ems/ev/capabilities.py).
CONTROL_CURRENT: Final = "current"
CONTROL_POWER: Final = "power"
CONTROL_SWITCH_ONLY: Final = "switch_only"
CONTROL_NONE: Final = "none"

# Conflict detection (ems/ev/conflict.py): separate hysteresis times.
DEFAULT_MIN_ON_S: Final = 300.0
DEFAULT_MIN_OFF_S: Final = 120.0
CONFLICT_NONE: Final = "none"
CONFLICT_UNPLANNED_CHARGING: Final = "unplanned_charging"
CONFLICT_EXTERNAL_OVERRIDE: Final = "external_override"

# Soft-target planning (ems/planner/ev_inputs.py).
REASON_SOC_STALE: Final = "soc_stale"
#: The plan targets the minimum target because the SoC is stale or missing.
REASON_SOC_FALLBACK_MIN_TARGET: Final = "soc_fallback_min_target"
SOURCE_UNKNOWN_SOC_MIN_TARGET: Final = "unknown_soc_min_target"
REASON_SOC_IMPLAUSIBLE: Final = "soc_implausible"
REASON_SOC_UNAVAILABLE: Final = "soc_unavailable"
#: ``ev_charge_limit_entity`` is set but unreadable: ``ev_target_soc`` is used.
REASON_CAR_LIMIT_UNAVAILABLE: Final = "car_limit_unavailable"
#: Where the target SoC came from.
TARGET_SOURCE_OPTION: Final = "option"
TARGET_SOURCE_OVERRIDE: Final = "override"
TARGET_SOURCE_CAR_LIMIT: Final = "car_limit"
REASON_CAPPED_BY_IMPORT_LIMIT: Final = "capped_by_import_limit"

# Price (EUR per delivered kWh) of missing the soft target; high enough that the
# LP charges before departure at any realistic import price.
DEFAULT_EV_SHORTFALL_EUR_PER_KWH: Final = 1.0

# The deliverable-energy cap (ems/ev/limits.py) uses this share of the grid import
# limit for the charger. The household load is not subtracted, so part of the
# limit is assumed to stay available for it. A household that alone saturates
# the limit can still make the hard minimum infeasible; the runner then falls
# back to its existing fallback problem.
IMPORT_LIMIT_MARGIN: Final = 0.9

#: Cycles of measured car power the median cap of the shadow plan looks back over.
EV_POWER_SAMPLES: Final = 5

#: Why ``counter_delta_kwh_today`` is ``None`` (diagnostics only, no notification).
COUNTER_DELTA_REASON_ENERGY_ENTITY_UNSET: Final = "energy_entity_unset"
COUNTER_DELTA_REASON_NO_READING_TODAY: Final = "no_reading_today"
COUNTER_DELTA_REASONS: Final = (
    COUNTER_DELTA_REASON_ENERGY_ENTITY_UNSET,
    COUNTER_DELTA_REASON_NO_READING_TODAY,
)

#: Learned grid kWh per SoC point (shadow need only).
LEARN_MIN_SESSIONS: Final = 3
#: The median is taken over this many of the newest valid sessions.
LEARN_WINDOW: Final = 7
#: A session needs at least this many SoC points of gain.
LEARN_MIN_GAIN_PCT: Final = 10
#: Energy run and SoC window may differ this much (SoC reports every 30 min).
LEARN_WINDOW_TOLERANCE_MIN: Final = 45
#: Accepted median range, as factors of the configured model value.
LEARN_RANGE_LOW: Final = 0.5
LEARN_RANGE_HIGH: Final = 1.5

# Frozen car SoC detection (pure helper ``soc_estimate``).
SOC_SOURCE_MEASURED: Final = "measured"
SOC_SOURCE_ESTIMATED: Final = "estimated_from_session"
#: Minutes into a session before an unchanged car SoC counts as frozen.
FROZEN_MIN_AFTER_START_MIN: Final = 10.0
#: Minimum session energy (kWh) before an estimate is trusted.
MIN_SESSION_KWH: Final = 0.5
SOC_ESTIMATE_OK: Final = "ok"
SOC_ESTIMATE_NOT_FROZEN: Final = "not_frozen"
SOC_ESTIMATE_NO_SESSION: Final = "no_session"
SOC_ESTIMATE_CHANGED_IN_SESSION: Final = "soc_changed_in_session"
SOC_ESTIMATE_NO_ENERGY: Final = "no_energy"
SOC_ESTIMATE_NO_BATTERY: Final = "no_battery"
