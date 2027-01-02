"""Config and options flows for Alpha EMS Manager.

The flow is split into a handful of small, coherent steps rather than one wall
of technical fields. Each step validates its selections against the live state
machine before moving on, so a mistyped or incompatible entity is caught while
the user is still looking at the form.

Two selection styles are used deliberately:

* **Entity selectors** for the battery, house-load, PV and grid sources. The
  AlphaESS Modbus package that provides "Current House Load" is a YAML template
  package with no config entry and no device, so there is nothing to discover;
  the user picks the entities. Nothing is auto-bound, because silently binding
  the wrong entity is far worse than asking.
* **Config-entry pickers** for Frank Quarter Prices and Solcast, which *are*
  real config-entry integrations. Referencing the entry survives entity renames,
  which a hard-coded entity id would not.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date
from itertools import pairwise
from typing import Any, ClassVar, Final

import voluptuous as vol
from homeassistant.components.diagnostics import REDACTED
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from . import _RETIRED_OPTION_KEYS_2_9
from .boiler_sources import BOILER_ROLE, ERR_ENERGY_OTHER_ROLE, validate_boiler_sources
from .const import (
    BATTERY_MAX_SOC_PERCENT,
    BATTERY_SIGN_OPTIONS,
    BOILER_SETPOINT_MAX_C,
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_AIRCO_COOL_ABOVE_C,
    CONF_AIRCO_DEVICE,
    CONF_AIRCO_DEVICES,
    CONF_AIRCO_HEAT_BELOW_C,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_AIRCO_POWER_MAX_KW,
    CONF_ALLOW_BATTERY_EXPORT,
    CONF_ALLOW_GRID_CHARGING,
    CONF_ALPHAESS_EXTENDED_ALLOWLIST,
    CONF_AUTO_DASHBOARD,
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
    CONF_BATTERY_EFFICIENCY_OVERRIDE,
    CONF_BATTERY_EXPECTED_LIFE_CYCLES,
    CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    CONF_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    CONF_BATTERY_INVESTMENT_DATE,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_INVESTMENT_REQUIRE_CONFIGURED,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_WARRANTY_CYCLES,
    CONF_BATTERY_WEAR_BASIS,
    CONF_BOILER_COMFORT_C,
    CONF_BOILER_DEVICE,
    CONF_BOILER_DRAW_LP_CONSISTENT,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_INVESTMENT_EUR,
    CONF_BOILER_KWH_DAY_OVERRIDE,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_ENTITY,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_RELEASE_ON_GATE_CLOSE,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    CONF_CALENDAR_LIFE_YEARS,
    CONF_CLIMATE_CENTRAL_ON,
    CONF_CLIMATE_EXCLUDED_ROOMS,
    CONF_CONTRACT_ID,
    CONF_CONTROL_EXECUTION_ENABLED,
    CONF_CONTROL_EXPORT_MARGIN_PERCENT,
    CONF_CONTROL_MODE,
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_DEADMAN_REVIEW_AFTER_STOP_GUARD,
    CONF_DEVICE_POWER_ENTITIES,
    CONF_DEVICE_ROLES,
    CONF_DEVICE_ROLES_CONFIRMED,
    CONF_DISPATCH_READBACK_SETTLE,
    CONF_DRY_RUN,
    CONF_DWELL_RUN_SHIFT,
    CONF_EMERGENCY_CALENDAR_ENTITY,
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_DSO,
    CONF_EMERGENCY_KNMI_API_KEY,
    CONF_EMERGENCY_LATITUDE,
    CONF_EMERGENCY_LONGITUDE,
    CONF_EMERGENCY_POSTCODE,
    CONF_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT,
    CONF_EMERGENCY_TARGET_ANNOUNCED,
    CONF_EMERGENCY_TARGET_ELEVATED,
    CONF_EMERGENCY_TARGET_NORMAL,
    CONF_EMERGENCY_TARGET_STORM,
    CONF_EMERGENCY_TARGET_WINTER,
    CONF_EMERGENCY_WINTER_END_MONTH,
    CONF_EMERGENCY_WINTER_START_MONTH,
    CONF_ENERGY_PREFILL_SOURCES,
    CONF_ENERGY_TAX_EUR_KWH,
    CONF_ENERGY_TAX_TABLE,
    CONF_ENTSOE_TOKEN,
    CONF_ESTIMATED_PRICE_CAP,
    CONF_EV_CHARGER_DEVICE,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_CONTROL_ENABLED,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_DEPARTURE_TIME,
    CONF_EV_HOLD_WHEN_IDLE_ENABLED,
    CONF_EV_KWH_DAY_OVERRIDE,
    CONF_EV_LIMIT_READBACK_ENTITY,
    CONF_EV_MAX_CURRENT_A,
    CONF_EV_PLANNING_ENABLED,
    CONF_EV_PLUG_ENTITY,
    CONF_EV_POWER_ENTITY,
    CONF_EV_POWER_MAX_W,
    CONF_EV_POWER_MIN_W,
    CONF_EV_REQUIRE_EXIT_CHECKS,
    CONF_EV_REQUIRED_ENERGY_KWH,
    CONF_EV_SHADOW_JOINT_ENABLED,
    CONF_EV_SOC_AGE_ENTITY,
    CONF_EV_SOC_MAX_AGE_MIN,
    CONF_EV_WRITE_WITHOUT_READBACK,
    CONF_EVENING_HOLD_PROBE,
    CONF_EXECUTION_CARRY_WITHIN_SOC_STEP,
    CONF_EXECUTION_HOLD_AFTER_CHARGE_STOP,
    CONF_EXECUTION_OPEN_ROW_REFRESH,
    CONF_EXECUTION_POST_STOP_PEAK_SHADOW,
    CONF_EXECUTION_SAFE_START_ORDER,
    CONF_EXECUTION_SINGLE_AUTHORITY,
    CONF_EXECUTION_STOP_ON_LIVE_HOLD,
    CONF_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE,
    CONF_EXPORT_CAMPAIGN_MIN_KWH,
    CONF_EXPORT_FLOOR_EUR_KWH,
    CONF_EXPORT_RUNNING_QUARTER_ROW,
    CONF_EXPORT_TAX_REFUND_EUR_KWH,
    CONF_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    CONF_FEED_IN_FEE_EUR_KWH,
    CONF_FINANCIAL_CAP_RESERVE_AT_SOC,
    CONF_FINANCIAL_HOLD_BETWEEN_CHARGES,
    CONF_FINANCIAL_HOLD_HYSTERESIS,
    CONF_FINANCIAL_HOLD_SLOT_PROTECTION,
    CONF_FINANCIAL_KEEP_ADJACENT_HOLD,
    CONF_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR,
    CONF_FRANK_ENTRY_ID,
    CONF_GRID_CHARGE_BUDGET_KWH,
    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    CONF_GRID_CONNECTION_A_PER_PHASE,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_GRID_MARGIN_SINGLE_COUNT,
    CONF_GRID_POWER_ALT_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_GRID_SOURCE_OVERRIDE,
    CONF_HAS_PV,
    CONF_HEAT_PUMP_INVESTMENT_EUR,
    CONF_HOLD_VALUE_CUMULATIVE,
    CONF_HOLD_VALUE_WORTHY,
    CONF_HOLIDAY_PERIOD_DAY_TYPE,
    CONF_HORIZON_EXTENDED_ENABLED,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_INVERTER_AC_MAX_KW,
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY,
    CONF_INVERTER_GUARDS_RESERVE,
    CONF_INVERTER_MODEL,
    CONF_LEARNED_BASE_SUBTRACT_AIRCO,
    CONF_LEARNING_SKIP_EXTERNAL,
    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_MARGINAL_WEAR_FLOOR,
    CONF_MAX_EXPORT_KW,
    CONF_MIN_CHARGE_NET_BENEFIT_EUR,
    CONF_MINIMUM_TRADE_GAIN_EUR,
    CONF_NAME,
    CONF_NAMED_REFUSAL_NO_OPEN_QUARTER,
    CONF_NETTING_BASELINE_DATE,
    CONF_NETTING_BASELINE_KWH,
    CONF_NETTING_PERIOD_START_DAY,
    CONF_NETTING_PERIOD_START_MONTH,
    CONF_NETTING_YTD_BALANCE_KWH,
    CONF_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
    CONF_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE,
    CONF_OTHER_ONE_TIME_CREDIT_EUR,
    CONF_OWN_PRICE_SOURCE_ORDER,
    CONF_PERMIT_AIRCO,
    CONF_PERMIT_BATTERY,
    CONF_PERMIT_BOILER,
    CONF_PERMIT_EV,
    CONF_PERMIT_PV_CURTAIL,
    CONF_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    CONF_PLAN_QUARTER_START_SOC_ANCHOR,
    CONF_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
    CONF_PLANNED_ACTION_FOLLOWS_MODEL,
    CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
    CONF_PLANNER_VARIANT_SHADOW,
    CONF_PRICE_RETENTION_DAYS,
    CONF_PROBE_HUB,
    CONF_PROBE_INTERVAL,
    CONF_PROBE_UNIT,
    CONF_PV_CHARGE_SURPLUS_ONLY,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_PV_INVESTMENT_EUR,
    CONF_PV_POWER_ALT_ENTITY,
    CONF_PV_POWER_ENTITY,
    CONF_PV_SOURCE_OVERRIDE,
    CONF_QUARTER_HANDOVER_CONTINUES,
    CONF_QUARTER_START_SAME_TICK,
    CONF_REGISTRY_REMOTE_UPDATE,
    CONF_REGRET_GAP_TOLERANT_ISSUED,
    CONF_REGRET_ISSUED_MIN_COVERAGE,
    CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE,
    CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE,
    CONF_ROOM_OVERRIDE_MINUTES,
    CONF_ROOMS,
    CONF_SCHEDULE_CHARGE_START,
    CONF_SCHEDULE_CHARGE_STOP,
    CONF_SCHEDULE_DISCHARGE_START,
    CONF_SCHEDULE_DISCHARGE_STOP,
    CONF_SCHEDULE_ENABLED,
    CONF_SELECTED_SOLCAST_SITE_IDS,
    CONF_SERIALIZE_CONTROL_WRITES,
    CONF_SOLCAST_ENTRY_ID,
    CONF_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT,
    CONF_STEERING,
    CONF_SUPPLIER_ID,
    CONF_TARIFF_RULES_FROM,
    CONF_TAX_REDUCTION_EUR_YEAR,
    CONF_TAX_REDUCTION_FROM,
    CONF_TERMINAL_DAYTYPE_SHADOW,
    CONF_TERMINAL_OUTLOOK_NET_LOAD,
    CONF_TOLERATE_ROLE_GAPS,
    CONF_USE_PV_FORECAST,
    CONF_USER_TERMS,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
    CONF_WEATHER_LOAD_ADD_BACK_FLEX,
    CONF_WEATHER_LOAD_ENABLED,
    CONF_WRITE_BUDGET_CONSTRAINT,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    CONTROL_MODE_OFF,
    CONTROL_MODE_OPTIONS,
    CONTROL_MODE_SHADOW,
    CONTROL_MODE_TRIAL,
    DEFAULT_AIRCO_CONTROL_ENABLED,
    DEFAULT_AIRCO_COOL_ABOVE_C,
    DEFAULT_AIRCO_HEAT_BELOW_C,
    DEFAULT_AIRCO_PLANNING_ENABLED,
    DEFAULT_AIRCO_POWER_MAX_KW,
    DEFAULT_ALLOW_BATTERY_EXPORT,
    DEFAULT_ALLOW_GRID_CHARGING,
    DEFAULT_ALPHAESS_EXTENDED_ALLOWLIST,
    DEFAULT_AUTO_DASHBOARD,
    DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    DEFAULT_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    DEFAULT_BATTERY_MIN_SOC_PERCENT,
    DEFAULT_BATTERY_POWER_SIGN,
    DEFAULT_BOILER_DRAW_LP_CONSISTENT,
    DEFAULT_BOILER_PLANNING_ENABLED,
    DEFAULT_BOILER_POWER_MAX_KW,
    DEFAULT_BOILER_RELEASE_ON_GATE_CLOSE,
    DEFAULT_BOILER_T_MAX_C,
    DEFAULT_BOILER_T_MIN_C,
    DEFAULT_BOILER_VOLUME_L,
    DEFAULT_CONTRACT_ID,
    DEFAULT_CONTROL_EXECUTION_ENABLED,
    DEFAULT_CONTROL_EXPORT_MARGIN_PERCENT,
    DEFAULT_DEADMAN_REVIEW_AFTER_STOP_GUARD,
    DEFAULT_DISPATCH_READBACK_SETTLE,
    DEFAULT_DRY_RUN,
    DEFAULT_DWELL_RUN_SHIFT,
    DEFAULT_EMERGENCY_DSO,
    DEFAULT_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET,
    DEFAULT_EMERGENCY_RESERVE_ENABLED,
    DEFAULT_EMERGENCY_TARGET_ANNOUNCED,
    DEFAULT_EMERGENCY_TARGET_ELEVATED,
    DEFAULT_EMERGENCY_TARGET_NORMAL,
    DEFAULT_EMERGENCY_TARGET_STORM,
    DEFAULT_EMERGENCY_TARGET_WINTER,
    DEFAULT_EMERGENCY_WINTER_END_MONTH,
    DEFAULT_EMERGENCY_WINTER_START_MONTH,
    DEFAULT_ENERGY_TAX_TABLE,
    DEFAULT_ESTIMATED_PRICE_CAP,
    DEFAULT_EV_CONTROL_ENABLED,
    DEFAULT_EV_CONTROL_STAGE,
    DEFAULT_EV_DEPARTURE_TIME,
    DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED,
    DEFAULT_EV_MAX_CURRENT_A,
    DEFAULT_EV_PLANNING_ENABLED,
    DEFAULT_EV_POWER_MAX_W,
    DEFAULT_EV_POWER_MIN_W,
    DEFAULT_EV_REQUIRE_EXIT_CHECKS,
    DEFAULT_EV_REQUIRED_ENERGY_KWH,
    DEFAULT_EV_SHADOW_JOINT_ENABLED,
    DEFAULT_EV_WRITE_WITHOUT_READBACK,
    DEFAULT_EVENING_HOLD_PROBE,
    DEFAULT_EXECUTION_CARRY_WITHIN_SOC_STEP,
    DEFAULT_EXECUTION_HOLD_AFTER_CHARGE_STOP,
    DEFAULT_EXECUTION_OPEN_ROW_REFRESH,
    DEFAULT_EXECUTION_POST_STOP_PEAK_SHADOW,
    DEFAULT_EXECUTION_SAFE_START_ORDER,
    DEFAULT_EXECUTION_SINGLE_AUTHORITY,
    DEFAULT_EXECUTION_STOP_ON_LIVE_HOLD,
    DEFAULT_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE,
    DEFAULT_EXPORT_CAMPAIGN_MIN_KWH,
    DEFAULT_EXPORT_FLOOR_EUR_KWH,
    DEFAULT_EXPORT_RUNNING_QUARTER_ROW,
    DEFAULT_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    DEFAULT_FINANCIAL_CAP_RESERVE_AT_SOC,
    DEFAULT_FINANCIAL_HOLD_BETWEEN_CHARGES,
    DEFAULT_FINANCIAL_HOLD_HYSTERESIS,
    DEFAULT_FINANCIAL_HOLD_SLOT_PROTECTION,
    DEFAULT_FINANCIAL_KEEP_ADJACENT_HOLD,
    DEFAULT_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR,
    DEFAULT_GRID_CHARGE_BUDGET_KWH,
    DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    DEFAULT_GRID_MARGIN_SINGLE_COUNT,
    DEFAULT_GRID_POWER_SIGN,
    DEFAULT_HOLD_VALUE_CUMULATIVE,
    DEFAULT_HOLD_VALUE_WORTHY,
    DEFAULT_HOLIDAY_PERIOD_DAY_TYPE,
    DEFAULT_HORIZON_EXTENDED_ENABLED,
    DEFAULT_INSTANCE_NAME,
    DEFAULT_INVERTER_AC_MAX_KW,
    DEFAULT_INVERTER_GUARDS_RESERVE,
    DEFAULT_INVERTER_MODEL,
    DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO,
    DEFAULT_LEARNING_SKIP_EXTERNAL,
    DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
    DEFAULT_MANAGED_BACKUP_RESERVE,
    DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR,
    DEFAULT_MINIMUM_TRADE_GAIN_EUR,
    DEFAULT_NAMED_REFUSAL_NO_OPEN_QUARTER,
    DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
    DEFAULT_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE,
    DEFAULT_OWN_PRICE_SOURCE_ORDER,
    DEFAULT_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    DEFAULT_PLAN_QUARTER_START_SOC_ANCHOR,
    DEFAULT_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
    DEFAULT_PLANNED_ACTION_FOLLOWS_MODEL,
    DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
    DEFAULT_PLANNER_VARIANT_SHADOW,
    DEFAULT_PRICE_RETENTION_DAYS,
    DEFAULT_PROBE_HUB,
    DEFAULT_PROBE_UNIT,
    DEFAULT_PV_CHARGE_SURPLUS_ONLY,
    DEFAULT_PV_CURTAIL_SUPPORTED,
    DEFAULT_QUARTER_HANDOVER_CONTINUES,
    DEFAULT_QUARTER_START_SAME_TICK,
    DEFAULT_REGISTRY_REMOTE_UPDATE,
    DEFAULT_REGRET_GAP_TOLERANT_ISSUED,
    DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE,
    DEFAULT_RESERVE_SLOT_REQUIRES_GRID_CHARGE,
    DEFAULT_ROOM_AWAY_C,
    DEFAULT_ROOM_COMFORT_C,
    DEFAULT_ROOM_MODE,
    DEFAULT_ROOM_OVERRIDE_MINUTES,
    DEFAULT_ROOM_STAGE,
    DEFAULT_SERIALIZE_CONTROL_WRITES,
    DEFAULT_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT,
    DEFAULT_STEERING,
    DEFAULT_SUPPLIER_ID,
    DEFAULT_TAX_REDUCTION_EUR_YEAR,
    DEFAULT_TAX_REDUCTION_FROM,
    DEFAULT_TERMINAL_DAYTYPE_SHADOW,
    DEFAULT_TERMINAL_OUTLOOK_NET_LOAD,
    DEFAULT_TOLERATE_ROLE_GAPS,
    DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX,
    DEFAULT_WEATHER_LOAD_ENABLED,
    DEFAULT_WRITE_BUDGET_CONSTRAINT,
    DEVICE_ROLES,
    DOMAIN,
    DOMAIN_FRANK,
    DOMAIN_SOLCAST,
    EMERGENCY_DSO_CHOICES,
    EV_CONTROL_STAGE_LIVE,
    EV_CONTROL_STAGE_SHADOW,
    GRID_PHASE_POWER_ENTITIES,
    GRID_SIGN_OPTIONS,
    MAX_AIRCO_POWER_MAX_KW,
    MAX_BATTERY_CAPACITY_KWH,
    MAX_BATTERY_EXPECTED_LIFE_CYCLES,
    MAX_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    MAX_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    MAX_BATTERY_INVESTMENT_EUR,
    MAX_BATTERY_POWER_KW,
    MAX_BATTERY_RESIDUAL_VALUE_PERCENT,
    MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MAX_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    MAX_BATTERY_WARRANTY_CYCLES,
    MAX_BOILER_POWER_MAX_KW,
    MAX_BOILER_TEMP_C,
    MAX_BOILER_VOLUME_L,
    MAX_CALENDAR_LIFE_YEARS,
    MAX_CONTROL_EXPORT_MARGIN_PERCENT,
    MAX_DEVICE_DEMAND_KWH_DAY,
    MAX_EV_CURRENT_A,
    MAX_EV_POWER_W,
    MAX_EV_REQUIRED_ENERGY_KWH,
    MAX_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    MAX_GRID_CHARGE_BUDGET_KWH,
    MAX_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    MAX_INVERTER_AC_MAX_KW,
    MAX_MARGINAL_WEAR_FLOOR,
    MAX_MIN_CHARGE_NET_BENEFIT_EUR,
    MAX_MINIMUM_TRADE_GAIN_EUR,
    MAX_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    MAX_PRICE_RETENTION_DAYS,
    MAX_ROOM_OVERRIDE_MINUTES,
    MIN_AIRCO_POWER_MAX_KW,
    MIN_BATTERY_CAPACITY_KWH,
    MIN_BATTERY_EXPECTED_LIFE_CYCLES,
    MIN_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    MIN_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    MIN_BATTERY_POWER_KW,
    MIN_BATTERY_RESIDUAL_VALUE_PERCENT,
    MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    MIN_BATTERY_WARRANTY_CYCLES,
    MIN_BOILER_POWER_MAX_KW,
    MIN_BOILER_TEMP_C,
    MIN_BOILER_VOLUME_L,
    MIN_CALENDAR_LIFE_YEARS,
    MIN_CONTROL_EXPORT_MARGIN_PERCENT,
    MIN_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    MIN_GRID_CHARGE_BUDGET_KWH,
    MIN_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    MIN_INVERTER_AC_MAX_KW,
    MIN_MARGINAL_WEAR_FLOOR,
    MIN_MIN_CHARGE_NET_BENEFIT_EUR,
    MIN_MINIMUM_TRADE_GAIN_EUR,
    MIN_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    PRICE_SOURCES,
    PROBE_INTERVAL_MAX,
    PROBE_INTERVAL_MIN,
    REGRET_ISSUED_MIN_COVERAGE_MAX,
    REGRET_ISSUED_MIN_COVERAGE_MIN,
    ROOM_MODES,
    ROOM_STAGES,
    SOURCE_OVERRIDE_AUTO,
    SOURCE_OVERRIDES,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
    STEERING_OPTIONS,
    WEAR_BASES,
    clamp_regret_min_coverage,
)
from .ems.assets.boiler_comfort import resolve_boiler_comfort
from .ems.ev.const import (
    CONF_EV_BATTERY_KWH,
    CONF_EV_CHARGE_EFFICIENCY,
    CONF_EV_CHARGE_LIMIT_ENTITY,
    CONF_EV_CHARGE_STOP_ENABLED,
    CONF_EV_CHARGE_STOP_TIME,
    CONF_EV_CHARGE_SWITCH_ENTITY,
    CONF_EV_CURRENT_NUMBER_ENTITY,
    CONF_EV_ENERGY_ADDED_ENTITY,
    CONF_EV_GRID_IMPORT_LIMIT_KW,
    CONF_EV_KWH_PER_100KM,
    CONF_EV_MANUAL_KM,
    CONF_EV_MANUAL_KWH,
    CONF_EV_MIN_SOC,
    CONF_EV_MODE_SELECT_ENTITY,
    CONF_EV_PHASES,
    CONF_EV_POWER_NUMBER_ENTITY,
    CONF_EV_SOC_ENTITY,
    CONF_EV_STATE_ENTITY,
    CONF_EV_TARGET_SOC,
    CONF_EV_TARGET_SOC_OVERRIDE,
    CONF_EV_UNKNOWN_SOC_MIN_TARGET,
    CONF_EV_UNKNOWN_SOC_WAIT_MIN,
    CONF_EV_WINDOW_END,
    CONF_EV_WINDOW_START,
    DEFAULT_EV_CHARGE_EFFICIENCY,
    DEFAULT_EV_CHARGE_STOP_ENABLED,
    DEFAULT_EV_CHARGE_STOP_TIME,
    DEFAULT_EV_MIN_SOC,
    DEFAULT_EV_PHASES,
    DEFAULT_EV_TARGET_SOC,
    DEFAULT_EV_TARGET_SOC_OVERRIDE,
    EV_DEPARTURE_DAY_KEYS,
)
from .ems.ev.detect import is_home_battery_counter
from .ems.execution.room_block import (
    RoomBlockState,
    excluded_room_ids,
    set_auto_included,
    set_central,
)
from .ems.execution.rooms import read_rooms, validate_room
from .ems.outage.const import (
    CONF_OUTAGE_AREAS,
    CONF_OUTAGE_AUTOMATIC_CONTROL,
    CONF_OUTAGE_BALANCE_PROFILE,
    CONF_OUTAGE_DETECT_PHASE_VOLTAGES,
    CONF_OUTAGE_DEVICES,
    CONF_OUTAGE_DURATION_P50_HOURS,
    CONF_OUTAGE_DURATION_P90_HOURS,
    CONF_OUTAGE_ENTITIES,
    CONF_OUTAGE_NUMERIC_UPS_ENABLED,
    CONF_OUTAGE_PROTECTED_EXTRA,
    CONF_OUTAGE_WORK_MODE_BAD_VALUES,
    OUTAGE_ASSUMPTION_RANGES,
    OUTAGE_BALANCE_PROFILES,
    OUTAGE_PROTECTED_BASE,
    OUTAGE_PROTECTED_OPTIONAL,
    PRIORITY_P2,
)
from .ems.outage.const import (
    DEFAULTS as OUTAGE_DEFAULTS,
)
from .ems.outage.policy_schema import (
    KIND_AREA,
    KIND_DEVICE,
    KIND_ENTITY,
    OutagePolicy,
    PolicyError,
    TargetPolicy,
    to_dict,
    validate_policy,
)
from .ems.outage.store import OutageConfigStore
from .ems.outage.validation_gate import (
    can_enable_auto_control,
    required_shadow_days,
    shadow_day_count,
)
from .ems.tariffs import parse_tax_table
from .ems.tariffs.from_options import options_from_mapping
from .ems.tariffs.netting_period import is_valid_period_start, resolve_period_start
from .ems.tariffs.registry import Profile, Registry, next_profile_after, profile_at
from .ems.tariffs.rule_status import OVERRIDE, tariff_rule_statuses
from .ems.tariffs.rules import CONFIRMED
from .ems.tariffs.terms import ProfileConfirmation, UserTerms, unconfirmed_kinds
from .ems_runner import export_campaign_min
from .ems_runtime.dashboard_sync import async_rebuild_dashboard
from .ems_runtime.device_functions import with_confirmed
from .ems_runtime.outage_failsafe import async_clear_failsafe
from .ems_runtime.outage_shadow import shadow_export_present
from .ems_runtime.registry_notice import async_load_registry, effective_rules
from .ems_runtime.tariff_auto_confirm import (
    async_record_user_confirmation,
    has_confirmation,
)
from .ems_store import OutageApprovalStore
from .energy_adapter import async_read_energy_prefs
from .option_provenance import (
    Origin,
    origin_for,
    origins_text,
    record_user_origins,
)
from .options_merge import (
    CLEAR_PREFIX,
    add_clear_fields,
    clear_field_name,
    merge_options,
)
from .room_labels import room_label
from .setup_profile import (
    CONFIDENCE_LABELS,
    ORIGIN_LABELS,
    confidence_label,
    get_profile,
    item_id,
    item_is_asked,
    required_missing_items,
    spec_for,
)
from .setup_wizard import WizardState, next_step, remaining_steps
from .solcast_source import discover as discover_solcast
from .solcast_source import read_facts
from .supplier_catalogue import (
    async_supplier_choices,
    readable_name,
    terms_for_choice,
)
from .validation import (
    is_power_sensor,
    validate_energy_entity,
    validate_percentage_entity,
    validate_power_entity,
)

_LOGGER = logging.getLogger(__name__)

# Filtered by domain only, deliberately *not* by ``device_class``.
#
# Validation accepts an entity on its ``unit_of_measurement`` (see validation.py),
# because that is what actually determines whether a reading can be interpreted.
# A ``device_class`` filter here is frontend-only -- it never rejects a submitted
# value -- so adding one would hide entities the integration happily accepts and
# make them unselectable through the UI. That is not hypothetical: the AlphaESS
# Modbus source is a YAML template package, and a template sensor with
# ``unit_of_measurement: W`` but no ``device_class`` is exactly the primary
# house-load source this integration was written for.
_POWER_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=Platform.SENSOR)
)
_ENERGY_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=Platform.SENSOR)
)
_BATTERY_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=Platform.SENSOR)
)


#: The project's first numeric selectors.
#:
#: ``BOX`` rather than ``SLIDER`` for every one of them: these are datasheet
#: figures a user reads off their hardware, not preferences to be dragged, and a
#: slider cannot express 10.1 kWh legibly. Each carries its unit, so the
#: electrical boundary in the label is reinforced by the box itself.
#:
#: The bounds duplicate the model's own validation on purpose. The selector stops
#: an implausible value being typed; ``build_limits`` stops one that arrives any
#: other way -- a hand-edited entry, or a key carried over from a future release.
#: A single guard at either layer alone would be a guard with a hole in it.
def _number_selector(
    *,
    minimum: float,
    maximum: float,
    step: float,
    unit: str,
) -> selector.NumberSelector:
    """Return a bounded numeric box carrying its unit."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=step,
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


_CAPACITY_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_CAPACITY_KWH,
    maximum=MAX_BATTERY_CAPACITY_KWH,
    step=0.1,
    unit="kWh",
)
_BATTERY_POWER_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_POWER_KW,
    maximum=MAX_BATTERY_POWER_KW,
    step=0.1,
    unit="kW",
)
_INVERTER_AC_SELECTOR = _number_selector(
    minimum=MIN_INVERTER_AC_MAX_KW,
    maximum=MAX_INVERTER_AC_MAX_KW,
    step=0.1,
    unit="kW",
)
#: Zero is deliberately allowed: it means "no EMS reserve", and the inverter's
#: own floor still protects the cells. Refusing it would be an arbitrary
#: restriction, so the one genuine rule -- that a floor below the ceiling leaves
#: something usable -- is validated instead. See ``_validate_battery``.
_MIN_SOC_SELECTOR = _number_selector(
    minimum=0.0, maximum=BATTERY_MAX_SOC_PERCENT, step=1.0, unit="%"
)
#: The floor of fifty is not cosmetic. It is what catches a user entering ``0.90``
#: where ``90`` belongs, which would otherwise model a plausible-looking battery
#: that loses ninety per cent of everything put into it.
_EFFICIENCY_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    maximum=MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    step=1.0,
    unit="%",
)

_RESERVE_OVERRIDE_SELECTOR = _number_selector(
    minimum=0.0, maximum=100.0, step=1.0, unit="%"
)

_BOILER_DEMAND_SELECTOR = _number_selector(
    minimum=0, maximum=MAX_DEVICE_DEMAND_KWH_DAY["boiler"], step=0.1, unit="kWh"
)
_EV_DEMAND_SELECTOR = _number_selector(
    minimum=0, maximum=MAX_DEVICE_DEMAND_KWH_DAY["ev"], step=0.1, unit="kWh"
)

#: Year-to-date import minus export from the energy meters (2026 only).
_NETTING_YTD_SELECTOR = _number_selector(
    minimum=0, maximum=100000, step=0.01, unit="kWh"
)

#: Start of the netting settlement period: whole month and day.
_NETTING_MONTH_SELECTOR = _number_selector(minimum=1, maximum=12, step=1, unit="")
_NETTING_DAY_SELECTOR = _number_selector(minimum=1, maximum=31, step=1, unit="")

#: The Phase-3 hardware facts that have no default, in form order.
#:
#: Nothing can derive them: a percentage sensor says nothing about how many
#: kilowatt-hours a percent is worth, and a power limit cannot be inferred from a
#: capacity without assuming a C-rate. Absent means the battery layer declines to
#: decide and names the missing field -- never a guessed value.
#: The commissioning tightener on how much grid energy one charge run may buy.
#:
#: Zero disables the tightener; it is **not** a zero cap. Stage A's own
#: ``expected_grid_to_battery_kwh`` is the hard ceiling whenever it is published,
#: and this can only ever bind earlier. Fifty kilowatt-hours is well above any
#: single run a domestic pack could take, so the upper bound is a typing guard
#: rather than a policy.
_GRID_BUDGET_SELECTOR = _number_selector(
    minimum=MIN_GRID_CHARGE_BUDGET_KWH,
    maximum=MAX_GRID_CHARGE_BUDGET_KWH,
    step=0.1,
    unit="kWh",
)

_EXPORT_MARGIN_SELECTOR = _number_selector(
    minimum=MIN_CONTROL_EXPORT_MARGIN_PERCENT,
    maximum=MAX_CONTROL_EXPORT_MARGIN_PERCENT,
    step=1,
    unit="%",
)


_SCHEDULE_TIME_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["input_datetime", "time"])
)


def _boiler_comfort_default(read: Callable[[str, Any], Any]) -> float:
    """Form default for the comfort temperature, for display only.

    The stored value when it lies inside the stored band; otherwise (absent,
    ``None`` or stale) the derived midpoint. Nothing is written until the user
    submits the form.
    """
    return resolve_boiler_comfort(
        {
            CONF_BOILER_T_MIN_C: read(CONF_BOILER_T_MIN_C, None),
            CONF_BOILER_T_MAX_C: read(CONF_BOILER_T_MAX_C, None),
            CONF_BOILER_COMFORT_C: read(CONF_BOILER_COMFORT_C, None),
        }
    ).comfort_c


def _control_schema(
    current: Callable[[str, Any], Any],
) -> vol.Schema:
    """Return the control-settings schema.

    Every field is ``Required`` with a default, because every one always has a
    usable value.

    **Three fields since beta.33, not four.** The withdrawn one was shown here as
    "Command duration" and never reached the Live Dispatch duration
    register: that register is written only by the internal dead-man, which
    alternates twenty and twenty-five because the vendor automation triggers on the
    helper changing state. A setting that cannot change what the battery does is
    worse than no setting, so it was withdrawn rather than relabelled -- and the
    dead-man is deliberately **not** offered in its place under any name. Its value
    and its re-arm cadence are safety mechanics, not preferences. A stored value
    from an earlier release stays where it is and is never read.

    **The execution enable is offered from beta.20 on.** It was withheld before
    because it had nothing behind it; since beta.24 it is the switch that decides
    whether a command reaches the inverter at all, alongside the Control Mode
    select. Two independent consents, and neither implies the other.
    """
    return vol.Schema(
        {
            vol.Required(
                CONF_CONTROL_EXPORT_MARGIN_PERCENT,
                default=current(
                    CONF_CONTROL_EXPORT_MARGIN_PERCENT,
                    DEFAULT_CONTROL_EXPORT_MARGIN_PERCENT,
                ),
            ): _EXPORT_MARGIN_SELECTOR,
            vol.Required(
                CONF_GRID_CHARGE_BUDGET_KWH,
                default=current(
                    CONF_GRID_CHARGE_BUDGET_KWH, DEFAULT_GRID_CHARGE_BUDGET_KWH
                ),
            ): _GRID_BUDGET_SELECTOR,
            vol.Required(
                CONF_CONTROL_EXECUTION_ENABLED,
                default=bool(
                    current(
                        CONF_CONTROL_EXECUTION_ENABLED,
                        DEFAULT_CONTROL_EXECUTION_ENABLED,
                    )
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_DRY_RUN,
                default=bool(current(CONF_DRY_RUN, DEFAULT_DRY_RUN)),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_AUTO_DASHBOARD,
                default=bool(current(CONF_AUTO_DASHBOARD, DEFAULT_AUTO_DASHBOARD)),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_ALPHAESS_EXTENDED_ALLOWLIST,
                default=str(
                    current(
                        CONF_ALPHAESS_EXTENDED_ALLOWLIST,
                        DEFAULT_ALPHAESS_EXTENDED_ALLOWLIST,
                    )
                    or ""
                ),
            ): selector.TextSelector(),
            vol.Required(
                CONF_STEERING,
                default=current(CONF_STEERING, DEFAULT_STEERING),
            ): _sign_selector(STEERING_OPTIONS, "steering"),
            vol.Required(
                CONF_HORIZON_EXTENDED_ENABLED,
                default=bool(
                    current(
                        CONF_HORIZON_EXTENDED_ENABLED,
                        DEFAULT_HORIZON_EXTENDED_ENABLED,
                    )
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_PV_CURTAIL_SUPPORTED,
                default=bool(
                    current(CONF_PV_CURTAIL_SUPPORTED, DEFAULT_PV_CURTAIL_SUPPORTED)
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_AIRCO_PLANNING_ENABLED,
                default=bool(
                    current(CONF_AIRCO_PLANNING_ENABLED, DEFAULT_AIRCO_PLANNING_ENABLED)
                ),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
                description={
                    "suggested_value": current(CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY)
                },
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=[Platform.SENSOR, Platform.WEATHER]
                )
            ),
            vol.Optional(
                CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
                description={
                    "suggested_value": current(CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY)
                },
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=Platform.SENSOR)
            ),
            vol.Required(
                CONF_SCHEDULE_ENABLED,
                default=bool(current(CONF_SCHEDULE_ENABLED, False)),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_SCHEDULE_CHARGE_START,
                description={"suggested_value": current(CONF_SCHEDULE_CHARGE_START)},
            ): _SCHEDULE_TIME_SELECTOR,
            vol.Optional(
                CONF_SCHEDULE_CHARGE_STOP,
                description={"suggested_value": current(CONF_SCHEDULE_CHARGE_STOP)},
            ): _SCHEDULE_TIME_SELECTOR,
            vol.Optional(
                CONF_SCHEDULE_DISCHARGE_START,
                description={"suggested_value": current(CONF_SCHEDULE_DISCHARGE_START)},
            ): _SCHEDULE_TIME_SELECTOR,
            vol.Optional(
                CONF_SCHEDULE_DISCHARGE_STOP,
                description={"suggested_value": current(CONF_SCHEDULE_DISCHARGE_STOP)},
            ): _SCHEDULE_TIME_SELECTOR,
            vol.Required(
                CONF_AIRCO_POWER_MAX_KW,
                default=current(CONF_AIRCO_POWER_MAX_KW, DEFAULT_AIRCO_POWER_MAX_KW),
            ): _number_selector(
                minimum=MIN_AIRCO_POWER_MAX_KW,
                maximum=MAX_AIRCO_POWER_MAX_KW,
                step=0.1,
                unit="kW",
            ),
            vol.Required(
                CONF_AIRCO_HEAT_BELOW_C,
                default=current(CONF_AIRCO_HEAT_BELOW_C, DEFAULT_AIRCO_HEAT_BELOW_C),
            ): _number_selector(minimum=-40.0, maximum=60.0, step=0.5, unit="°C"),
            vol.Required(
                CONF_AIRCO_COOL_ABOVE_C,
                default=current(CONF_AIRCO_COOL_ABOVE_C, DEFAULT_AIRCO_COOL_ABOVE_C),
            ): _number_selector(minimum=-40.0, maximum=60.0, step=0.5, unit="°C"),
            vol.Required(
                CONF_WEATHER_LOAD_ENABLED,
                default=bool(
                    current(CONF_WEATHER_LOAD_ENABLED, DEFAULT_WEATHER_LOAD_ENABLED)
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_WEATHER_LOAD_ADD_BACK_FLEX,
                default=bool(
                    current(
                        CONF_WEATHER_LOAD_ADD_BACK_FLEX,
                        DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX,
                    )
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_AIRCO_CONTROL_ENABLED,
                default=bool(
                    current(CONF_AIRCO_CONTROL_ENABLED, DEFAULT_AIRCO_CONTROL_ENABLED)
                ),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_AIRCO_DEVICE,
                description={"suggested_value": current(CONF_AIRCO_DEVICE, None)},
            ): selector.DeviceSelector(
                selector.DeviceSelectorConfig(
                    entity=selector.EntityFilterSelectorConfig(domain="climate")
                )
            ),
            vol.Required(
                CONF_BOILER_PLANNING_ENABLED,
                default=bool(
                    current(
                        CONF_BOILER_PLANNING_ENABLED, DEFAULT_BOILER_PLANNING_ENABLED
                    )
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_BOILER_POWER_MAX_KW,
                default=current(CONF_BOILER_POWER_MAX_KW, DEFAULT_BOILER_POWER_MAX_KW),
            ): _number_selector(
                minimum=MIN_BOILER_POWER_MAX_KW,
                maximum=MAX_BOILER_POWER_MAX_KW,
                step=0.1,
                unit="kW",
            ),
            vol.Required(
                CONF_BOILER_VOLUME_L,
                default=current(CONF_BOILER_VOLUME_L, DEFAULT_BOILER_VOLUME_L),
            ): _number_selector(
                minimum=MIN_BOILER_VOLUME_L,
                maximum=MAX_BOILER_VOLUME_L,
                step=10,
                unit="L",
            ),
            vol.Required(
                CONF_BOILER_T_MIN_C,
                default=current(CONF_BOILER_T_MIN_C, DEFAULT_BOILER_T_MIN_C),
            ): _number_selector(
                minimum=MIN_BOILER_TEMP_C, maximum=MAX_BOILER_TEMP_C, step=1, unit="°C"
            ),
            vol.Required(
                CONF_BOILER_T_MAX_C,
                default=current(CONF_BOILER_T_MAX_C, DEFAULT_BOILER_T_MAX_C),
            ): _number_selector(
                minimum=MIN_BOILER_TEMP_C, maximum=MAX_BOILER_TEMP_C, step=1, unit="°C"
            ),
            vol.Required(
                CONF_BOILER_COMFORT_C,
                default=_boiler_comfort_default(current),
            ): _number_selector(
                minimum=MIN_BOILER_TEMP_C, maximum=MAX_BOILER_TEMP_C, step=1, unit="°C"
            ),
            vol.Optional(
                CONF_BOILER_TEMPERATURE_ENTITY,
                description={
                    "suggested_value": current(CONF_BOILER_TEMPERATURE_ENTITY)
                },
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=Platform.SENSOR)
            ),
            vol.Optional(
                CONF_BOILER_ENERGY_ENTITY,
                description={"suggested_value": current(CONF_BOILER_ENERGY_ENTITY)},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=Platform.SENSOR,
                    device_class=SensorDeviceClass.ENERGY,
                )
            ),
            vol.Optional(
                CONF_BOILER_POWER_ENTITY,
                description={"suggested_value": current(CONF_BOILER_POWER_ENTITY)},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    domain=Platform.SENSOR,
                    device_class=SensorDeviceClass.POWER,
                )
            ),
            vol.Optional(
                CONF_WEATHER_ENTITY,
                description={"suggested_value": current(CONF_WEATHER_ENTITY)},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=Platform.WEATHER)
            ),
            vol.Optional(
                CONF_WEATHER_FALLBACK_ENTITY,
                description={"suggested_value": current(CONF_WEATHER_FALLBACK_ENTITY)},
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=Platform.WEATHER)
            ),
        }
    )


_AIRCO_OPTIONAL_ENTITY_KEYS = (
    CONF_AIRCO_DEVICES,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_SCHEDULE_CHARGE_START,
    CONF_SCHEDULE_CHARGE_STOP,
    CONF_SCHEDULE_DISCHARGE_START,
    CONF_SCHEDULE_DISCHARGE_STOP,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
)

#: Optional keys cleared through a ``clear_<key>`` checkbox. The airco device
#: list clears by an explicitly submitted empty list and gets no checkbox.
_AIRCO_CLEAR_CHECKBOX_KEYS = tuple(
    key for key in _AIRCO_OPTIONAL_ENTITY_KEYS if key != CONF_AIRCO_DEVICES
)


def _page_clearable(schema: vol.Schema) -> tuple[str, ...]:
    """Return the keys of ``schema`` that are cleared through a checkbox."""
    page_keys = {str(key) for key in schema.schema}
    return tuple(k for k in _AIRCO_CLEAR_CHECKBOX_KEYS if k in page_keys)


#: Optional keys of the economics page cleared through a ``clear_<key>`` checkbox.
_ECONOMICS_CLEARABLE: tuple[str, ...] = (
    CONF_MAX_EXPORT_KW,
    CONF_GRID_CONNECTION_A_PER_PHASE,
    *GRID_PHASE_POWER_ENTITIES,
    CONF_BATTERY_INVESTMENT_EUR,
    CONF_BATTERY_SUBSIDY_EUR,
    CONF_OTHER_ONE_TIME_CREDIT_EUR,
    CONF_BATTERY_INVESTMENT_DATE,
    CONF_BOILER_INVESTMENT_EUR,
    CONF_PV_INVESTMENT_EUR,
    CONF_HEAT_PUMP_INVESTMENT_EUR,
)
#: Optional keys of the supplier page cleared through a checkbox.
_SUPPLIER_CLEARABLE: tuple[str, ...] = (CONF_SUPPLIER_ID, CONF_CONTRACT_ID)
#: Statutory overrides of the advanced supplier page cleared through a checkbox
#: (empty means automatic). The export floor clears back to its default.
_SUPPLIER_ADVANCED_CLEARABLE: tuple[str, ...] = (
    CONF_ENERGY_TAX_EUR_KWH,
    CONF_EXPORT_TAX_REFUND_EUR_KWH,
    CONF_FEED_IN_FEE_EUR_KWH,
    CONF_EXPORT_FLOOR_EUR_KWH,
)


_TRADE_GAIN_SELECTOR = _number_selector(
    minimum=MIN_MINIMUM_TRADE_GAIN_EUR,
    maximum=MAX_MINIMUM_TRADE_GAIN_EUR,
    step=0.01,
    unit="EUR",
)

#: Per kilowatt-hour rather than per trade, and the unit says so. A step of one
#: cent, because a tenth of a cent per kWh is below anything a price curve can
#: justify caring about.
_KEEP_ADVANTAGE_SELECTOR = _number_selector(
    minimum=MIN_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    maximum=MAX_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    step=0.001,
    unit="EUR/kWh",
)

_GRID_CHARGE_MARGIN_SELECTOR = _number_selector(
    minimum=MIN_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    maximum=MAX_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    step=0.01,
    unit="EUR/kWh",
)

#: Per planned grid-charge run, in euros; zero switches the gate off.
_MIN_CHARGE_NET_BENEFIT_SELECTOR = _number_selector(
    minimum=MIN_MIN_CHARGE_NET_BENEFIT_EUR,
    maximum=MAX_MIN_CHARGE_NET_BENEFIT_EUR,
    step=0.01,
    unit="EUR",
)

#: CFG-004. The throughput cost, offered for the first time in beta.33.
#:
#: It was fully wired into every solve pass, the diagnostics and the settings
#: fingerprint, and reachable only by hand-editing ``.storage`` -- so its declared
#: bounds went unenforced too (CFG-005). Both are used here.
#: Optional site export limit at the meter, in kW. Empty means no limit.
_MAX_EXPORT_SELECTOR = _number_selector(minimum=0, maximum=50, step=0.1, unit="kW")
_GRID_CONNECTION_A_SELECTOR = _number_selector(minimum=1, maximum=100, step=1, unit="A")

_THROUGHPUT_COST_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    maximum=MAX_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    step=0.001,
    unit="EUR/kWh",
)

#: Per kWh stored for later; a step of a tenth of a cent so 0.02 is exact.
_BATTERY_HOLD_THRESHOLD_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    maximum=MAX_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    step=0.001,
    unit="EUR/kWh",
)

#: Per exported battery kWh; a step of a tenth of a cent so 0.01 is exact.
_BATTERY_EXPORT_MARGIN_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    maximum=MAX_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    step=0.001,
    unit="EUR/kWh",
)

_EXPORT_UNCERTAINTY_CAP_SELECTOR = _number_selector(
    minimum=MIN_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    maximum=MAX_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    step=0.001,
    unit="EUR/kWh",
)


#: What the battery cost, offered for the first time in beta.42.
#:
#: A plain euro box in each case. The upper bound is generous rather than tuned --
#: this figure decides nothing, so a wrong one costs a wrong recovery percentage and
#: not a wrong dispatch, and a tight bound would only reject a legitimate
#: whole-site installation.
#: Deliberately unbounded below: the bound is enforced by ``options_from_mapping``
#: so a negative value reaches the step and shows ``invalid_tax`` on the form.
_TARIFF_PRICE_SELECTOR = selector.NumberSelector(
    selector.NumberSelectorConfig(
        step="any",
        unit_of_measurement="EUR/kWh",
        mode=selector.NumberSelectorMode.BOX,
    )
)


_WARRANTY_CYCLES_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_WARRANTY_CYCLES,
    maximum=MAX_BATTERY_WARRANTY_CYCLES,
    step=1,
    unit="cycles",
)
_EXPECTED_LIFE_CYCLES_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_EXPECTED_LIFE_CYCLES,
    maximum=MAX_BATTERY_EXPECTED_LIFE_CYCLES,
    step=1,
    unit="cycles",
)
_WEAR_BASIS_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=list(WEAR_BASES),
        mode=selector.SelectSelectorMode.DROPDOWN,
        translation_key=CONF_BATTERY_WEAR_BASIS,
    )
)
_CALENDAR_LIFE_SELECTOR = _number_selector(
    minimum=MIN_CALENDAR_LIFE_YEARS,
    maximum=MAX_CALENDAR_LIFE_YEARS,
    step=1,
    unit="years",
)
_MARGINAL_WEAR_FLOOR_SELECTOR = _number_selector(
    minimum=MIN_MARGINAL_WEAR_FLOOR,
    maximum=MAX_MARGINAL_WEAR_FLOOR,
    step=0.05,
    unit="",
)
_RESIDUAL_VALUE_SELECTOR = _number_selector(
    minimum=MIN_BATTERY_RESIDUAL_VALUE_PERCENT,
    maximum=MAX_BATTERY_RESIDUAL_VALUE_PERCENT,
    step=1,
    unit="%",
)

_INVESTMENT_SELECTOR = _number_selector(
    minimum=0.0,
    maximum=MAX_BATTERY_INVESTMENT_EUR,
    step=1.0,
    unit="EUR",
)


def _ev_entity_field(
    key: str,
    current: Callable[[str, Any], Any],
    suggestions: dict[str, str],
    *domains: str,
) -> tuple[vol.Optional, selector.EntitySelector]:
    """Return one optional EV entity field; a detected entity is only a default."""
    return (
        vol.Optional(
            key,
            description={"suggested_value": current(key, None) or suggestions.get(key)},
        ),
        selector.EntitySelector(selector.EntitySelectorConfig(domain=list(domains))),
    )


MAX_EV_SOC_MAX_AGE_MIN: Final = 10080.0
_DEFAULT_EV_SOC_MAX_AGE_MIN: Final = 1440.0


def _ev_stage_default(value: Any) -> str:
    """The stored stage when valid, else shadow (None or stale values)."""
    if value in (EV_CONTROL_STAGE_SHADOW, EV_CONTROL_STAGE_LIVE):
        return value
    return DEFAULT_EV_CONTROL_STAGE


def _ev_soc_max_age_default(value: Any) -> float:
    """The stored SoC age limit when a number in range, else 24 h."""
    if isinstance(value, bool):
        return _DEFAULT_EV_SOC_MAX_AGE_MIN
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return _DEFAULT_EV_SOC_MAX_AGE_MIN
    if not 1.0 <= minutes <= MAX_EV_SOC_MAX_AGE_MIN:
        return _DEFAULT_EV_SOC_MAX_AGE_MIN
    return minutes


_EV_SOC_KEYS = (CONF_EV_MIN_SOC, CONF_EV_TARGET_SOC)
_EV_VEHICLE_KEYS = (
    CONF_EV_BATTERY_KWH,
    *_EV_SOC_KEYS,
    CONF_EV_TARGET_SOC_OVERRIDE,
    CONF_EV_CHARGE_EFFICIENCY,
    CONF_EV_PHASES,
    *EV_DEPARTURE_DAY_KEYS,
    CONF_EV_WINDOW_START,
    CONF_EV_WINDOW_END,
    CONF_EV_MANUAL_KWH,
    CONF_EV_MANUAL_KM,
    CONF_EV_KWH_PER_100KM,
    CONF_EV_GRID_IMPORT_LIMIT_KW,
    CONF_EV_UNKNOWN_SOC_MIN_TARGET,
    CONF_EV_UNKNOWN_SOC_WAIT_MIN,
)
_EV_PERCENT_KEYS = (
    *_EV_SOC_KEYS,
    CONF_EV_CHARGE_EFFICIENCY,
    CONF_EV_UNKNOWN_SOC_MIN_TARGET,
)
#: EV keys with a clear checkbox: the optional vehicle fields and the charger
#: power entity. The other vehicle fields always carry a form default.
_EV_CLEARABLE = (
    CONF_EV_POWER_ENTITY,
    CONF_EV_CHARGE_STOP_TIME,
    *EV_DEPARTURE_DAY_KEYS,
    CONF_EV_WINDOW_START,
    CONF_EV_WINDOW_END,
    CONF_EV_MANUAL_KWH,
    CONF_EV_MANUAL_KM,
    CONF_EV_KWH_PER_100KM,
    CONF_EV_GRID_IMPORT_LIMIT_KW,
    CONF_EV_UNKNOWN_SOC_MIN_TARGET,
    CONF_EV_UNKNOWN_SOC_WAIT_MIN,
)


def _validate_ev_vehicle(fields: dict[str, Any]) -> dict[str, str]:
    """Return the vehicle validation errors of the non-empty vehicle fields."""
    errors: dict[str, str] = {}
    if (
        CONF_EV_MIN_SOC in fields
        and CONF_EV_TARGET_SOC in fields
        and fields[CONF_EV_MIN_SOC] > fields[CONF_EV_TARGET_SOC]
    ):
        errors[CONF_EV_MIN_SOC] = "ev_min_soc_above_target"
    if fields.get(CONF_EV_MANUAL_KM) and CONF_EV_KWH_PER_100KM not in fields:
        errors[CONF_EV_KWH_PER_100KM] = "ev_consumption_required"
    return errors


def _ev_vehicle_storage(fields: dict[str, Any]) -> dict[str, Any]:
    """Return the stored form of the vehicle fields (percent -> fraction)."""
    stored: dict[str, Any] = {}
    for key, value in fields.items():
        if key in _EV_PERCENT_KEYS:
            value = value / 100
        elif key == CONF_EV_PHASES:
            value = int(value)
        stored[key] = value
    return stored


def _ev_vehicle_schema(current: Callable[[str, Any], Any]) -> vol.Schema:
    """Return the EV vehicle schema.

    SoC and efficiency are percent in the form and fractions in
    storage. Optional fields (weekday times, fallback need, import limit) carry
    only a suggested value, so leaving one empty stores nothing for it.
    """

    def pct(key: str, default: float) -> float:
        return round(float(current(key, default)) * 100, 1)

    def optional(key: str, sel: Any) -> tuple[vol.Optional, Any]:
        return vol.Optional(key, description={"suggested_value": current(key)}), sel

    percent = _number_selector(minimum=0.0, maximum=100.0, step=1, unit="%")
    return vol.Schema(
        {
            vol.Required(
                CONF_EV_BATTERY_KWH, default=current(CONF_EV_BATTERY_KWH, 60.0)
            ): _number_selector(
                minimum=1.0, maximum=MAX_EV_REQUIRED_ENERGY_KWH, step=0.5, unit="kWh"
            ),
            vol.Required(
                CONF_EV_MIN_SOC, default=pct(CONF_EV_MIN_SOC, DEFAULT_EV_MIN_SOC)
            ): percent,
            vol.Required(
                CONF_EV_TARGET_SOC,
                default=pct(CONF_EV_TARGET_SOC, DEFAULT_EV_TARGET_SOC),
            ): percent,
            vol.Required(
                CONF_EV_TARGET_SOC_OVERRIDE,
                default=bool(
                    current(CONF_EV_TARGET_SOC_OVERRIDE, DEFAULT_EV_TARGET_SOC_OVERRIDE)
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_EV_CHARGE_EFFICIENCY,
                default=pct(CONF_EV_CHARGE_EFFICIENCY, DEFAULT_EV_CHARGE_EFFICIENCY),
            ): _number_selector(minimum=50.0, maximum=100.0, step=1, unit="%"),
            vol.Required(
                CONF_EV_PHASES, default=str(current(CONF_EV_PHASES, DEFAULT_EV_PHASES))
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=["1", "3"], mode=selector.SelectSelectorMode.DROPDOWN
                )
            ),
            **dict(
                [
                    optional(key, selector.TimeSelector())
                    for key in (
                        *EV_DEPARTURE_DAY_KEYS,
                        CONF_EV_WINDOW_START,
                        CONF_EV_WINDOW_END,
                    )
                ]
                + [
                    (
                        vol.Required(
                            CONF_EV_CHARGE_STOP_ENABLED,
                            default=bool(
                                current(
                                    CONF_EV_CHARGE_STOP_ENABLED,
                                    DEFAULT_EV_CHARGE_STOP_ENABLED,
                                )
                            ),
                        ),
                        selector.BooleanSelector(),
                    ),
                    (
                        vol.Optional(
                            CONF_EV_CHARGE_STOP_TIME,
                            description={
                                "suggested_value": current(
                                    CONF_EV_CHARGE_STOP_TIME,
                                    DEFAULT_EV_CHARGE_STOP_TIME,
                                )
                            },
                        ),
                        selector.TimeSelector(),
                    ),
                ]
                + [
                    optional(
                        CONF_EV_MANUAL_KWH,
                        _number_selector(
                            minimum=0.0,
                            maximum=MAX_EV_REQUIRED_ENERGY_KWH,
                            step=0.5,
                            unit="kWh",
                        ),
                    ),
                    optional(
                        CONF_EV_MANUAL_KM,
                        _number_selector(
                            minimum=0.0, maximum=2000.0, step=1, unit="km"
                        ),
                    ),
                    optional(
                        CONF_EV_KWH_PER_100KM,
                        _number_selector(
                            minimum=5.0, maximum=60.0, step=0.5, unit="kWh/100 km"
                        ),
                    ),
                    optional(
                        CONF_EV_GRID_IMPORT_LIMIT_KW,
                        _number_selector(
                            minimum=0.0, maximum=100.0, step=0.1, unit="kW"
                        ),
                    ),
                    (
                        vol.Optional(
                            CONF_EV_UNKNOWN_SOC_MIN_TARGET,
                            description={
                                "suggested_value": (
                                    pct(CONF_EV_UNKNOWN_SOC_MIN_TARGET, 0.0)
                                    if current(CONF_EV_UNKNOWN_SOC_MIN_TARGET)
                                    is not None
                                    else None
                                )
                            },
                        ),
                        _number_selector(minimum=1.0, maximum=100.0, step=1, unit="%"),
                    ),
                    optional(
                        CONF_EV_UNKNOWN_SOC_WAIT_MIN,
                        _number_selector(
                            minimum=0.0, maximum=1440.0, step=1, unit="min"
                        ),
                    ),
                ]
            ),
        }
    )


def _ev_schema(
    current: Callable[[str, Any], Any],
    suggestions: dict[str, str] | None = None,
) -> vol.Schema:
    """Return the EV-planning schema.

    Everything has a default and planning is off, so opening and saving the page
    never starts anything by accident. The charger entity is optional.
    """
    hints = suggestions or {}
    # The energy is only a fallback for a car without a SoC sensor: with a SoC
    # entity linked the field is hidden (merge_options keeps the stored value).
    energy_field: dict[Any, Any] = {}
    if not current(CONF_EV_SOC_ENTITY, None):
        energy_field[
            vol.Optional(
                CONF_EV_REQUIRED_ENERGY_KWH,
                description={
                    "suggested_value": current(
                        CONF_EV_REQUIRED_ENERGY_KWH, DEFAULT_EV_REQUIRED_ENERGY_KWH
                    )
                },
            )
        ] = _number_selector(
            minimum=0.0, maximum=MAX_EV_REQUIRED_ENERGY_KWH, step=0.5, unit="kWh"
        )
    return vol.Schema(
        {
            vol.Required(
                CONF_EV_PLANNING_ENABLED,
                default=current(CONF_EV_PLANNING_ENABLED, DEFAULT_EV_PLANNING_ENABLED),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_EV_SHADOW_JOINT_ENABLED,
                default=current(
                    CONF_EV_SHADOW_JOINT_ENABLED, DEFAULT_EV_SHADOW_JOINT_ENABLED
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_EV_HOLD_WHEN_IDLE_ENABLED,
                default=current(
                    CONF_EV_HOLD_WHEN_IDLE_ENABLED, DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_EV_WRITE_WITHOUT_READBACK,
                default=current(
                    CONF_EV_WRITE_WITHOUT_READBACK, DEFAULT_EV_WRITE_WITHOUT_READBACK
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_EV_REQUIRE_EXIT_CHECKS,
                default=current(
                    CONF_EV_REQUIRE_EXIT_CHECKS, DEFAULT_EV_REQUIRE_EXIT_CHECKS
                ),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_EV_CHARGER_ENTITY,
                description={
                    "suggested_value": current(CONF_EV_CHARGER_ENTITY, None)
                    or hints.get(CONF_EV_CHARGER_ENTITY)
                },
            ): selector.EntitySelector(),
            vol.Optional(
                CONF_EV_LIMIT_READBACK_ENTITY,
                description={
                    "suggested_value": current(CONF_EV_LIMIT_READBACK_ENTITY, None)
                },
            ): selector.EntitySelector(),
            vol.Required(
                CONF_EV_DEPARTURE_TIME,
                default=current(CONF_EV_DEPARTURE_TIME, DEFAULT_EV_DEPARTURE_TIME),
            ): selector.TimeSelector(),
            **energy_field,
            vol.Required(
                CONF_EV_POWER_MIN_W,
                default=current(CONF_EV_POWER_MIN_W, DEFAULT_EV_POWER_MIN_W),
            ): _number_selector(minimum=0.0, maximum=MAX_EV_POWER_W, step=50, unit="W"),
            vol.Required(
                CONF_EV_POWER_MAX_W,
                default=current(CONF_EV_POWER_MAX_W, DEFAULT_EV_POWER_MAX_W),
            ): _number_selector(minimum=0.0, maximum=MAX_EV_POWER_W, step=50, unit="W"),
            vol.Required(
                CONF_EV_CONTROL_ENABLED,
                default=current(CONF_EV_CONTROL_ENABLED, DEFAULT_EV_CONTROL_ENABLED),
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_EV_CHARGER_DEVICE,
                description={"suggested_value": current(CONF_EV_CHARGER_DEVICE, None)},
            ): selector.DeviceSelector(
                selector.DeviceSelectorConfig(integration="easee")
            ),
            vol.Required(
                CONF_EV_MAX_CURRENT_A,
                default=current(CONF_EV_MAX_CURRENT_A, DEFAULT_EV_MAX_CURRENT_A),
            ): _number_selector(
                minimum=6.0, maximum=MAX_EV_CURRENT_A, step=1, unit="A"
            ),
            **dict(
                [
                    _ev_entity_field(CONF_EV_SOC_ENTITY, current, hints, "sensor"),
                    _ev_entity_field(CONF_EV_STATE_ENTITY, current, hints, "sensor"),
                    _ev_entity_field(CONF_EV_SOC_AGE_ENTITY, current, hints, "sensor"),
                    _ev_entity_field(
                        CONF_EV_CHARGE_LIMIT_ENTITY, current, hints, "number", "sensor"
                    ),
                    _ev_entity_field(
                        CONF_EV_PLUG_ENTITY, current, hints, "sensor", "binary_sensor"
                    ),
                    _ev_entity_field(
                        CONF_EV_ENERGY_ADDED_ENTITY, current, hints, "sensor"
                    ),
                    (
                        vol.Required(
                            CONF_EV_CONTROL_STAGE,
                            default=_ev_stage_default(
                                current(CONF_EV_CONTROL_STAGE, None)
                            ),
                        ),
                        selector.SelectSelector(
                            selector.SelectSelectorConfig(
                                options=[
                                    EV_CONTROL_STAGE_SHADOW,
                                    EV_CONTROL_STAGE_LIVE,
                                ],
                                mode=selector.SelectSelectorMode.DROPDOWN,
                                translation_key=CONF_EV_CONTROL_STAGE,
                            )
                        ),
                    ),
                    (
                        vol.Required(
                            CONF_EV_SOC_MAX_AGE_MIN,
                            default=_ev_soc_max_age_default(
                                current(CONF_EV_SOC_MAX_AGE_MIN, None)
                            ),
                        ),
                        _number_selector(
                            minimum=1.0,
                            maximum=MAX_EV_SOC_MAX_AGE_MIN,
                            step=1,
                            unit="min",
                        ),
                    ),
                    _ev_entity_field(
                        CONF_EV_CHARGE_SWITCH_ENTITY, current, hints, "switch"
                    ),
                    _ev_entity_field(
                        CONF_EV_CURRENT_NUMBER_ENTITY, current, hints, "number"
                    ),
                    _ev_entity_field(
                        CONF_EV_POWER_NUMBER_ENTITY, current, hints, "number"
                    ),
                    _ev_entity_field(
                        CONF_EV_MODE_SELECT_ENTITY, current, hints, "select"
                    ),
                ]
            ),
            vol.Optional(
                CONF_BOILER_DEVICE,
                description={"suggested_value": current(CONF_BOILER_DEVICE, None)},
            ): selector.DeviceSelector(
                selector.DeviceSelectorConfig(
                    entity=selector.EntityFilterSelectorConfig(domain="water_heater")
                )
            ),
        }
    )


#: Numeric economics keys and the bounds their selectors enforce. A stored value
#: outside them (or not a number) must not become a suggested/default value: the
#: frontend would send it back unchanged and the selector would refuse the save.
_ECONOMICS_BOUNDS: dict[str, tuple[float, float]] = {
    CONF_MINIMUM_TRADE_GAIN_EUR: (
        MIN_MINIMUM_TRADE_GAIN_EUR,
        MAX_MINIMUM_TRADE_GAIN_EUR,
    ),
    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH: (
        MIN_GRID_CHARGE_MARGIN_EUR_PER_KWH,
        MAX_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    ),
    CONF_MIN_CHARGE_NET_BENEFIT_EUR: (
        MIN_MIN_CHARGE_NET_BENEFIT_EUR,
        MAX_MIN_CHARGE_NET_BENEFIT_EUR,
    ),
    CONF_MAX_EXPORT_KW: (0, 50),
    CONF_GRID_CONNECTION_A_PER_PHASE: (1, 100),
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: (
        MIN_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
        MAX_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    ),
    CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH: (
        MIN_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
        MAX_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    ),
    CONF_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH: (
        MIN_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
        MAX_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    ),
    CONF_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH: (
        MIN_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
        MAX_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    ),
    CONF_BATTERY_INVESTMENT_EUR: (0.0, MAX_BATTERY_INVESTMENT_EUR),
    CONF_BATTERY_SUBSIDY_EUR: (0.0, MAX_BATTERY_INVESTMENT_EUR),
    CONF_OTHER_ONE_TIME_CREDIT_EUR: (0.0, MAX_BATTERY_INVESTMENT_EUR),
    CONF_BOILER_INVESTMENT_EUR: (0.0, MAX_BATTERY_INVESTMENT_EUR),
    CONF_PV_INVESTMENT_EUR: (0.0, MAX_BATTERY_INVESTMENT_EUR),
    CONF_HEAT_PUMP_INVESTMENT_EUR: (0.0, MAX_BATTERY_INVESTMENT_EUR),
    CONF_BATTERY_EXPECTED_LIFE_CYCLES: (
        MIN_BATTERY_EXPECTED_LIFE_CYCLES,
        MAX_BATTERY_EXPECTED_LIFE_CYCLES,
    ),
    CONF_BATTERY_WARRANTY_CYCLES: (
        MIN_BATTERY_WARRANTY_CYCLES,
        MAX_BATTERY_WARRANTY_CYCLES,
    ),
    CONF_BATTERY_RESIDUAL_VALUE_PERCENT: (
        MIN_BATTERY_RESIDUAL_VALUE_PERCENT,
        MAX_BATTERY_RESIDUAL_VALUE_PERCENT,
    ),
    CONF_CALENDAR_LIFE_YEARS: (
        MIN_CALENDAR_LIFE_YEARS,
        MAX_CALENDAR_LIFE_YEARS,
    ),
    CONF_MARGINAL_WEAR_FLOOR: (
        MIN_MARGINAL_WEAR_FLOOR,
        MAX_MARGINAL_WEAR_FLOOR,
    ),
}


def _sane_numeric(
    current: Callable[..., Any],
    bounds: dict[str, tuple[float, float]] = _ECONOMICS_BOUNDS,
) -> Callable[..., Any]:
    """Wrap ``current`` so a stale stored number never reaches the form.

    A bounded key whose stored value is not a real number (bool and str
    excluded, NaN too) or lies outside its bounds yields the caller's default
    (``None`` for a suggestion: the field shows empty). Nothing is written to
    the entry, and ``vol.UNDEFINED`` is never returned.
    """

    def sane(key: str, default: Any = None) -> Any:
        value = current(key, default)
        limits = bounds.get(key)
        if limits is None or value is None:
            return value
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not limits[0] <= value <= limits[1]
        ):
            return default
        return value

    return sane


def _economics_schema(
    current: Callable[[str, Any], Any],
    registry: Registry | None = None,
) -> vol.Schema:
    """Return the economic-settings schema.

    Five fields, all ``Required`` with a default, because all of them always have
    a usable value. Zero gain is allowed and means "take every trade the prices
    justify" -- refusing it would be a policy this integration has no business
    imposing, and the reserve keeps its lexicographic priority either way.

    **The throughput cost joins them in beta.33 (CFG-004).** It was implemented,
    solved on, published in diagnostics and included in the settings fingerprint,
    and had no field: the only way to set it was to hand-edit ``.storage``. The
    three economic terms have deliberately disjoint bases -- per run, per
    grid-caused charged kWh, per kWh of throughput -- and offering two of the three
    invited a user to express wear in the one place that does not mean it.

    The two opt-ins default to **off** and both are offered, unlike the execution
    enable. They earn their place because they change the *published* plan: a user
    who turns grid charging on sees the economic action, the value forgone and the
    per-run diagnostics move, all without a command being sent.
    """
    current = _sane_numeric(current)
    profiles = () if registry is None else registry.profiles
    return vol.Schema(
        {
            vol.Required(
                CONF_MINIMUM_TRADE_GAIN_EUR,
                default=current(
                    CONF_MINIMUM_TRADE_GAIN_EUR, DEFAULT_MINIMUM_TRADE_GAIN_EUR
                ),
            ): _TRADE_GAIN_SELECTOR,
            vol.Required(
                CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
                default=current(
                    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
                    DEFAULT_GRID_CHARGE_MARGIN_EUR_PER_KWH,
                ),
            ): _GRID_CHARGE_MARGIN_SELECTOR,
            vol.Required(
                CONF_MIN_CHARGE_NET_BENEFIT_EUR,
                default=current(
                    CONF_MIN_CHARGE_NET_BENEFIT_EUR,
                    DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR,
                ),
            ): _MIN_CHARGE_NET_BENEFIT_SELECTOR,
            vol.Optional(
                CONF_MAX_EXPORT_KW,
                description={"suggested_value": current(CONF_MAX_EXPORT_KW, None)},
            ): _MAX_EXPORT_SELECTOR,
            vol.Optional(
                CONF_GRID_CONNECTION_A_PER_PHASE,
                description={
                    "suggested_value": current(CONF_GRID_CONNECTION_A_PER_PHASE, None)
                },
            ): _GRID_CONNECTION_A_SELECTOR,
            **{
                vol.Optional(
                    key, description={"suggested_value": current(key, None)}
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=["sensor"])
                )
                for key in GRID_PHASE_POWER_ENTITIES
            },
            vol.Optional(
                CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
                description={
                    "suggested_value": current(
                        CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH, None
                    )
                },
            ): _THROUGHPUT_COST_SELECTOR,
            vol.Required(
                CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
                default=current(
                    CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
                    DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
                ),
            ): _BATTERY_EXPORT_MARGIN_SELECTOR,
            vol.Required(
                CONF_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
                default=current(
                    CONF_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
                    DEFAULT_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
                ),
            ): _BATTERY_HOLD_THRESHOLD_SELECTOR,
            vol.Required(
                CONF_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
                default=current(
                    CONF_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
                    DEFAULT_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
                ),
            ): _EXPORT_UNCERTAINTY_CAP_SELECTOR,
            vol.Required(
                CONF_ALLOW_GRID_CHARGING,
                default=current(CONF_ALLOW_GRID_CHARGING, DEFAULT_ALLOW_GRID_CHARGING),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_ALLOW_BATTERY_EXPORT,
                default=current(
                    CONF_ALLOW_BATTERY_EXPORT, DEFAULT_ALLOW_BATTERY_EXPORT
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_DWELL_RUN_SHIFT,
                default=current(CONF_DWELL_RUN_SHIFT, DEFAULT_DWELL_RUN_SHIFT),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_FINANCIAL_HOLD_BETWEEN_CHARGES,
                default=current(
                    CONF_FINANCIAL_HOLD_BETWEEN_CHARGES,
                    DEFAULT_FINANCIAL_HOLD_BETWEEN_CHARGES,
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_FINANCIAL_HOLD_SLOT_PROTECTION,
                default=current(
                    CONF_FINANCIAL_HOLD_SLOT_PROTECTION,
                    DEFAULT_FINANCIAL_HOLD_SLOT_PROTECTION,
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR,
                default=current(
                    CONF_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR,
                    DEFAULT_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR,
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_FINANCIAL_KEEP_ADJACENT_HOLD,
                default=current(
                    CONF_FINANCIAL_KEEP_ADJACENT_HOLD,
                    DEFAULT_FINANCIAL_KEEP_ADJACENT_HOLD,
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_FINANCIAL_CAP_RESERVE_AT_SOC,
                default=current(
                    CONF_FINANCIAL_CAP_RESERVE_AT_SOC,
                    DEFAULT_FINANCIAL_CAP_RESERVE_AT_SOC,
                ),
            ): selector.BooleanSelector(),
            vol.Required(
                CONF_NAMED_REFUSAL_NO_OPEN_QUARTER,
                default=current(
                    CONF_NAMED_REFUSAL_NO_OPEN_QUARTER,
                    DEFAULT_NAMED_REFUSAL_NO_OPEN_QUARTER,
                ),
            ): selector.BooleanSelector(),
            # **Optional, and that is the whole of their semantics.** These four are
            # genuinely absent on an installation that has not entered them, exactly
            # as the three hardware facts are -- so they take no default. An absent
            # investment makes the return sensor unavailable with a reason; a
            # defaulted zero would make it publish a recovery against nothing.
            #
            # None of them reaches a decision. Capital cost is not a marginal cost
            # and most of an installed battery is sunk, which is the reasoning the
            # three levers above are built on; a fourth here would let a purchase
            # price move a dispatch.
            vol.Optional(
                CONF_BATTERY_INVESTMENT_EUR,
                description={
                    "suggested_value": current(CONF_BATTERY_INVESTMENT_EUR, None)
                },
            ): _INVESTMENT_SELECTOR,
            vol.Optional(
                CONF_BATTERY_SUBSIDY_EUR,
                description={
                    "suggested_value": current(CONF_BATTERY_SUBSIDY_EUR, None)
                },
            ): _INVESTMENT_SELECTOR,
            # Wear derivation inputs. Stored only when set (empty keeps the stored
            # value); an absent key means the documented default applies.
            vol.Optional(
                CONF_BATTERY_EXPECTED_LIFE_CYCLES,
                description={
                    "suggested_value": current(CONF_BATTERY_EXPECTED_LIFE_CYCLES, None)
                },
            ): _EXPECTED_LIFE_CYCLES_SELECTOR,
            vol.Optional(
                CONF_BATTERY_WARRANTY_CYCLES,
                description={
                    "suggested_value": current(CONF_BATTERY_WARRANTY_CYCLES, None)
                },
            ): _WARRANTY_CYCLES_SELECTOR,
            vol.Optional(
                CONF_BATTERY_RESIDUAL_VALUE_PERCENT,
                description={
                    "suggested_value": current(
                        CONF_BATTERY_RESIDUAL_VALUE_PERCENT, None
                    )
                },
            ): _RESIDUAL_VALUE_SELECTOR,
            vol.Optional(
                CONF_CALENDAR_LIFE_YEARS,
                description={
                    "suggested_value": current(CONF_CALENDAR_LIFE_YEARS, None)
                },
            ): _CALENDAR_LIFE_SELECTOR,
            vol.Optional(
                CONF_MARGINAL_WEAR_FLOOR,
                description={
                    "suggested_value": current(CONF_MARGINAL_WEAR_FLOOR, None)
                },
            ): _MARGINAL_WEAR_FLOOR_SELECTOR,
            vol.Optional(
                CONF_BATTERY_WEAR_BASIS,
                description={
                    "suggested_value": _valid_wear_basis(
                        current(CONF_BATTERY_WEAR_BASIS, None)
                    )
                },
            ): _WEAR_BASIS_SELECTOR,
            vol.Optional(
                CONF_OTHER_ONE_TIME_CREDIT_EUR,
                description={
                    "suggested_value": current(CONF_OTHER_ONE_TIME_CREDIT_EUR, None)
                },
            ): _INVESTMENT_SELECTOR,
            # **A date selector, not a number.** "When" and "how much" are different
            # kinds of fact, and a date pushed through the numeric path would be a
            # figure nobody could read back -- and would silently become the
            # accounting start of a lifetime figure.
            vol.Optional(
                CONF_BATTERY_INVESTMENT_DATE,
                description={
                    "suggested_value": current(CONF_BATTERY_INVESTMENT_DATE, None)
                },
            ): selector.DateSelector(),
            # Optional invested amounts of the other devices. No default: empty
            # means unknown and nothing is stored (never 0).
            vol.Optional(
                CONF_BOILER_INVESTMENT_EUR,
                description={
                    "suggested_value": current(CONF_BOILER_INVESTMENT_EUR, None)
                },
            ): _INVESTMENT_SELECTOR,
            vol.Optional(
                CONF_PV_INVESTMENT_EUR,
                description={"suggested_value": current(CONF_PV_INVESTMENT_EUR, None)},
            ): _INVESTMENT_SELECTOR,
            vol.Optional(
                CONF_HEAT_PUMP_INVESTMENT_EUR,
                description={
                    "suggested_value": current(CONF_HEAT_PUMP_INVESTMENT_EUR, None)
                },
            ): _INVESTMENT_SELECTOR,
            # Default off: finance readers show an unset battery amount as unknown.
            vol.Optional(
                CONF_BATTERY_INVESTMENT_REQUIRE_CONFIGURED,
                default=bool(
                    current(CONF_BATTERY_INVESTMENT_REQUIRE_CONFIGURED, False)
                ),
            ): selector.BooleanSelector(),
            # Tariff options. The rules date is not a field: the rules are
            # automatic, a stored ``tariff_rules_from`` stays an override and is
            # shown read-only in the page description.
            # Empty means the statutory rate for the date; a stored value stays
            # an override. No numeric default: a cleared field vanishes from
            # user_input and async_step_economics drops the stored key.
            vol.Optional(
                CONF_ENERGY_TAX_EUR_KWH,
                description={"suggested_value": current(CONF_ENERGY_TAX_EUR_KWH, None)},
            ): _TARIFF_PRICE_SELECTOR,
            # Empty means automatic: no stored key, the default applies.
            vol.Optional(
                CONF_EXPORT_TAX_REFUND_EUR_KWH,
                description={
                    "suggested_value": current(CONF_EXPORT_TAX_REFUND_EUR_KWH, None)
                },
            ): _TARIFF_PRICE_SELECTOR,
            # No default: a number box cannot hold an empty default. A cleared
            # field vanishes from user_input; async_step_economics stores "".
            vol.Optional(
                CONF_EXPORT_FLOOR_EUR_KWH,
                description={
                    "suggested_value": current(
                        CONF_EXPORT_FLOOR_EUR_KWH, DEFAULT_EXPORT_FLOOR_EUR_KWH
                    )
                },
            ): _TARIFF_PRICE_SELECTOR,
            vol.Optional(
                CONF_FEED_IN_FEE_EUR_KWH,
                description={
                    "suggested_value": current(CONF_FEED_IN_FEE_EUR_KWH, None)
                },
            ): _TARIFF_PRICE_SELECTOR,
            vol.Optional(
                CONF_ENERGY_TAX_TABLE,
                default=current(CONF_ENERGY_TAX_TABLE, DEFAULT_ENERGY_TAX_TABLE),
            ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            # User tax reduction (text so both can stay empty; "" = off).
            vol.Optional(
                CONF_TAX_REDUCTION_EUR_YEAR,
                default=current(
                    CONF_TAX_REDUCTION_EUR_YEAR, DEFAULT_TAX_REDUCTION_EUR_YEAR
                ),
            ): selector.TextSelector(),
            vol.Optional(
                CONF_TAX_REDUCTION_FROM,
                default=current(CONF_TAX_REDUCTION_FROM, DEFAULT_TAX_REDUCTION_FROM),
            ): selector.TextSelector(),
            # Opt-in supplier selection. Optional with no default: a cleared
            # field means "no supplier" and nothing is stored.
            vol.Optional(
                CONF_SUPPLIER_ID,
                description={
                    "suggested_value": current(CONF_SUPPLIER_ID, DEFAULT_SUPPLIER_ID)
                    or None
                },
            ): _readable_choice_selector(sorted({p.supplier_id for p in profiles})),
            vol.Optional(
                CONF_CONTRACT_ID,
                description={
                    "suggested_value": current(CONF_CONTRACT_ID, DEFAULT_CONTRACT_ID)
                    or None
                },
            ): _readable_choice_selector(sorted({p.contract_id for p in profiles})),
            # Opt-in daily fetch of the public supplier registry (default off).
            vol.Required(
                CONF_REGISTRY_REMOTE_UPDATE,
                default=current(
                    CONF_REGISTRY_REMOTE_UPDATE, DEFAULT_REGISTRY_REMOTE_UPDATE
                ),
            ): selector.BooleanSelector(),
            # The own price source is always on: no switch is offered.
            vol.Required(
                CONF_OWN_PRICE_SOURCE_ORDER,
                default=list(
                    current(CONF_OWN_PRICE_SOURCE_ORDER, DEFAULT_OWN_PRICE_SOURCE_ORDER)
                ),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(PRICE_SOURCES),
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            # Optional secret; a cleared field vanishes from user_input.
            vol.Optional(
                CONF_ENTSOE_TOKEN,
                description={"suggested_value": current(CONF_ENTSOE_TOKEN, None)},
            ): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Required(
                CONF_PRICE_RETENTION_DAYS,
                default=current(
                    CONF_PRICE_RETENTION_DAYS, DEFAULT_PRICE_RETENTION_DAYS
                ),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0,
                    max=MAX_PRICE_RETENTION_DAYS,
                    step=1,
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
        }
    )


def _choice_selector(options: list[str]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, mode=selector.SelectSelectorMode.DROPDOWN
        )
    )


def _readable_choice_selector(ids: list[str]) -> selector.SelectSelector:
    """Dropdown of ids shown with a readable label; the stored value is the id."""
    options = sorted(
        (selector.SelectOptionDict(value=i, label=readable_name(i)) for i in ids),
        key=lambda o: (o["label"], o["value"]),
    )
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options, mode=selector.SelectSelectorMode.DROPDOWN
        )
    )


def _validate_supplier(
    registry: Registry, user_input: dict[str, Any], local_date: date
) -> dict[str, str]:
    """Reject a half-chosen or unknown supplier/contract pair; empty is off."""
    supplier = user_input.get(CONF_SUPPLIER_ID) or ""
    contract = user_input.get(CONF_CONTRACT_ID) or ""
    if not supplier and not contract:
        return {}
    if not supplier or not contract:
        return {"base": "supplier_incomplete"}
    if profile_at(registry, supplier, contract, local_date) is None:
        return {"base": "supplier_unknown"}
    return {}


def _override_key(kind: str) -> str:
    return f"override_{kind}"


def _confirm_key(kind: str) -> str:
    return f"confirm_{kind}"


#: Overrides where the user states the VAT basis of the typed amount.
_VAT_CHOICE_KINDS = ("purchase_markup", "fixed_monthly")


def _incl_vat_key(kind: str) -> str:
    return f"override_{kind}_incl_vat"


def _open_kinds(profile: Profile, terms: UserTerms) -> tuple[str, ...]:
    """Unconfirmed kinds with a catalogue value that the user has not settled.

    A component the user confirmed or gave an amount is no longer open. A
    missing value (no amount in the catalogue) can only be settled by an amount.
    """
    settled = set(terms.components_for(profile)) | {
        k for k, _ in terms.overrides_for(profile)
    }
    return tuple(k for k in unconfirmed_kinds(profile) if k not in settled)


def _override_selector(unit: str) -> selector.NumberSelector:
    """Number box for one supplier-terms override, showing its own unit."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            step="any",
            unit_of_measurement=unit,
            mode=selector.NumberSelectorMode.BOX,
        )
    )


def _supplier_terms_schema(
    profile: Profile, terms: UserTerms, language: str = "en"
) -> vol.Schema:
    """Confirm/correct form: one number box per component, a condition list."""
    overrides = dict(terms.overrides_for(profile))
    vat_basis = dict(terms.incl_vat_for(profile))
    fields: dict[Any, Any] = {
        vol.Required(
            "confirm_profile",
            default=terms.is_confirmed(profile),
        ): selector.BooleanSelector(),
    }
    conditions = sorted({c.condition for c in profile.components if c.condition})
    if conditions:
        fields[
            vol.Optional(
                "confirmed_conditions",
                default=[c for c in conditions if c in terms.conditions_for(profile)],
            )
        ] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=conditions, multiple=True)
        )
    text = _COMPONENT_TEXT.get(language, _COMPONENT_TEXT["en"])
    unconfirmed = set(unconfirmed_kinds(profile))
    for comp in profile.components:
        if comp.kind in unconfirmed and comp.value is not None:
            fields[
                vol.Optional(
                    _confirm_key(comp.kind),
                    default=comp.kind in terms.components_for(profile),
                )
            ] = selector.BooleanSelector()
        key = vol.Optional(
            _override_key(comp.kind),
            description={"suggested_value": overrides.get(comp.kind)},
        )
        fields[key] = _override_selector(_component_unit(comp, text))
        if comp.kind in _VAT_CHOICE_KINDS:
            fields[
                vol.Optional(
                    _incl_vat_key(comp.kind),
                    default=vat_basis.get(comp.kind, comp.incl_vat),
                )
            ] = selector.BooleanSelector()
    return add_clear_fields(
        vol.Schema(fields), [_override_key(comp.kind) for comp in profile.components]
    )


_COMPONENT_TEXT: dict[str, dict[str, Any]] = {
    "en": {
        "status": {
            "confirmed": "confirmed",
            "corrected": "corrected by you",
            "unconfirmed": "please confirm",
        },
        "kinds": {
            "purchase_markup": "Purchase markup",
            "feed_in_markup": "Feed-in markup",
            "feed_in_fee_per_kwh": "Feed-in fee per kWh",
            "feed_in_fee_fixed_month": "Fixed feed-in fee per month",
            "feed_in_bonus": "Feed-in bonus",
            "fixed_monthly": "Fixed monthly fee",
        },
        "missing": "no catalogue value",
        "incl": "incl. VAT",
        "excl": "excl. VAT",
        "month": "month",
        "of_tariff": "% of the supply tariff",
        "per_contract_year_max": "EUR per contract year (max)",
        "needs": "applies if: {condition}",
        "source": "source: {source}",
    },
    "nl": {
        "status": {
            "confirmed": "bevestigd",
            "corrected": "door jou aangepast",
            "unconfirmed": "graag bevestigen",
        },
        "kinds": {
            "purchase_markup": "Inkoopopslag",
            "feed_in_markup": "Terugleveropslag",
            "feed_in_fee_per_kwh": "Terugleverkosten per kWh",
            "feed_in_fee_fixed_month": "Vaste terugleverkosten per maand",
            "feed_in_bonus": "Terugleverbonus",
            "fixed_monthly": "Vast maandbedrag",
        },
        "missing": "geen waarde in de catalogus",
        "incl": "incl. btw",
        "excl": "excl. btw",
        "month": "maand",
        "of_tariff": "% van het leveringstarief",
        "per_contract_year_max": "EUR per contractjaar (max.)",
        "needs": "geldt als: {condition}",
        "source": "bron: {source}",
    },
}


def _component_unit(comp: Any, text: Mapping[str, Any]) -> str:
    """Unit label of a component, with the per-month suffix for fixed amounts."""
    if comp.unit == "eur_per_kwh":
        return "EUR/kWh"
    if comp.unit == "eur":
        return f"EUR/{text['month']}" if "fixed" in comp.kind else "EUR"
    if comp.unit == "fraction_of_supply_tariff":
        return text["of_tariff"]
    if comp.unit == "eur_per_contract_year_max":
        return text["per_contract_year_max"]
    return "%" if comp.unit == "fraction" else comp.unit


def _describe_components(
    profile: Profile, terms: UserTerms, language: str = "en"
) -> str:
    """List every component with unit, VAT basis and a plain-language status."""
    text = _COMPONENT_TEXT.get(language.split("-")[0], _COMPONENT_TEXT["en"])
    overrides = dict(terms.overrides_for(profile))
    lines = []
    for comp in profile.components:
        if comp.kind in overrides:
            mark = "corrected"
        else:
            mark = "confirmed" if comp.confirmed else "unconfirmed"
        label = text["kinds"].get(comp.kind, comp.kind)
        if comp.value is None:
            amount = text["missing"]
        else:
            is_pct = comp.unit in ("fraction", "fraction_of_supply_tariff")
            shown = comp.value * 100 if is_pct else comp.value
            amount = f"{shown:g} {_component_unit(comp, text)}"
            amount += f" {text['incl'] if comp.incl_vat else text['excl']}"
        parts = [text["status"][mark]]
        if comp.condition:
            parts.append(text["needs"].format(condition=comp.condition))
        if comp.source_url:
            when = f" ({comp.source_date.isoformat()})" if comp.source_date else ""
            parts.append(text["source"].format(source=f"{comp.source_url}{when}"))
        lines.append(f"- {label}: {amount} - {'; '.join(parts)}")
    return "\n".join(lines)


_CATALOGUE_TERMS_TEXT: dict[str, dict[str, Any]] = {
    "en": {
        "names": {
            "purchase_markup": "Mark-up",
            "feed_in_markup": "Feed-in compensation",
            "vat": "VAT",
            "energy_tax": "Energy tax",
        },
        "unconfirmed": "unconfirmed",
        "confirmed": "confirmed",
        "missing": "no value in the catalogue",
        "from": "from {date}",
        "until": "until {date}",
        "open": "no end date",
        "incl": "incl. VAT",
        "excl": "excl. VAT",
    },
    "nl": {
        "names": {
            "purchase_markup": "Inkoopopslag",
            "feed_in_markup": "Terugleververgoeding",
            "vat": "Btw",
            "energy_tax": "Energiebelasting",
        },
        "unconfirmed": "onbevestigd",
        "confirmed": "bevestigd",
        "missing": "geen waarde in de catalogus",
        "from": "vanaf {date}",
        "until": "tot {date}",
        "open": "geen einddatum",
        "incl": "incl. btw",
        "excl": "excl. btw",
    },
}


def _catalogue_terms_text(terms: Sequence[Any], language: str) -> str:
    """One line per catalogue term: value, VAT basis, validity and status."""
    text = _CATALOGUE_TERMS_TEXT.get(
        language.split("-")[0], _CATALOGUE_TERMS_TEXT["en"]
    )
    lines = []
    for t in terms:
        if t.value is None:
            amount = text["missing"]
        elif t.unit == "fraction":
            amount = f"{t.value * 100:g} %"
        else:
            amount = f"{t.value:g} EUR/kWh"
            if t.incl_vat is not None:
                amount += f" {text['incl'] if t.incl_vat else text['excl']}"
        start = text["from"].format(date=t.valid_from) if t.valid_from else None
        end = text["until"].format(date=t.valid_to) if t.valid_to else text["open"]
        window = ", ".join(p for p in (start, end) if p)
        status = text["unconfirmed" if t.unconfirmed else "confirmed"]
        lines.append(f"- {text['names'][t.term]}: {amount} ({window}) - {status}")
    return "\n".join(lines)


def _supplier_terms_placeholders(
    profile: Profile, terms: UserTerms, language: str
) -> dict[str, str]:
    """Every placeholder the supplier_terms step texts may use."""
    summary = _describe_components(profile, terms, language)
    return {
        "supplier": f"{profile.supplier_id} / {profile.contract_id}",
        "components": summary,
        "components_summary": summary,
        "open": ", ".join(_open_kinds(profile, terms)) or "-",
        "source": profile.source.url,
    }


def _optional_fields(
    schema: vol.Schema, current: Callable[[str, Any], Any]
) -> vol.Schema:
    """Return ``schema`` with every field Optional, the stored value suggested.

    Used for fields moved onto a page that never required them: submitting the
    page without one must leave its stored value alone.
    """
    out: dict[Any, Any] = {}
    for marker, validator in schema.schema.items():
        default = marker.default
        suggested = current(
            str(marker), None if default is vol.UNDEFINED else default()
        )
        out[vol.Optional(str(marker), description={"suggested_value": suggested})] = (
            validator
        )
    return vol.Schema(out)


def _validate_price_source_order(user_input: dict[str, Any]) -> dict[str, str]:
    """Reject an empty, unknown or duplicated own-price-source order."""
    order = user_input.get(CONF_OWN_PRICE_SOURCE_ORDER)
    if (
        not isinstance(order, (list, tuple))
        or not order
        or len(set(order)) != len(order)
        or any(item not in PRICE_SOURCES for item in order)
    ):
        return {"base": "invalid_price_source_order"}
    return {}


def _validate_tax_reduction(user_input: dict[str, Any]) -> dict[str, str]:
    """Errors for the user tax reduction; a date without an amount is ignored."""
    raw_amount = str(user_input.get(CONF_TAX_REDUCTION_EUR_YEAR) or "").strip()
    raw_date = str(user_input.get(CONF_TAX_REDUCTION_FROM) or "").strip()
    if raw_date:
        try:
            date.fromisoformat(raw_date)
        except ValueError:
            return {"base": "invalid_date"}
    if not raw_amount:
        return {}
    try:
        amount = float(raw_amount)
    except ValueError:
        return {"base": "invalid_tax_reduction"}
    if not math.isfinite(amount) or amount < 0:
        return {"base": "invalid_tax_reduction"}
    if not raw_date:
        return {"base": "tax_reduction_date_required"}
    return {}


def _validate_tariff(user_input: dict[str, Any]) -> dict[str, str]:
    """Return form errors for the tariff fields, empty when they are valid."""
    order_errors = _validate_price_source_order(user_input)
    if order_errors:
        return order_errors
    return _validate_statutory(user_input)


def _validate_statutory(user_input: dict[str, Any]) -> dict[str, str]:
    """Return form errors for the statutory fields of the advanced supplier page."""
    reduction_errors = _validate_tax_reduction(user_input)
    if reduction_errors:
        return reduction_errors
    try:
        parse_tax_table(user_input.get(CONF_ENERGY_TAX_TABLE))
    except ValueError:
        return {"base": "invalid_tax_table"}
    try:
        # The date is not part of the form, so the parser validates the numbers
        # only (an absent date means automatic rules).
        options_from_mapping(user_input)
    except ValueError:
        return {"base": "invalid_tax"}
    return {}


_RULES_STATUS_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "auto": "automatic",
        "override": "override (stored date)",
        "none": "none",
    },
    "nl": {
        "auto": "automatisch",
        "override": "overschrijving (opgeslagen datum)",
        "none": "geen",
    },
}


def _tariff_rules_placeholders(
    options: Mapping[str, Any], today: date, language: str
) -> dict[str, str]:
    """Read-only status of the statutory tariff rules for the supplier page.

    Reports the date from which the 2027 rules apply, whether it is automatic or
    a stored override, and the statutory fields that are not confirmed.
    """
    text = _RULES_STATUS_TEXT.get(language.split("-")[0], _RULES_STATUS_TEXT["en"])
    try:
        parsed = options_from_mapping(options)
    except ValueError:
        # A malformed stored value: show the raw text, keep the page usable.
        return {
            "rules_from": str(options.get(CONF_TARIFF_RULES_FROM) or "-"),
            "rules_source": text["override"],
            "rules_unconfirmed": text["none"],
        }
    reduction = str(options.get(CONF_TAX_REDUCTION_EUR_YEAR) or "").strip()
    statuses = tariff_rule_statuses(
        effective_rules(),
        today,
        energy_tax_override=parsed.energy_tax_override,
        tax_reduction_override=bool(reduction),
    )
    unconfirmed = [f.name for f in statuses if f.status not in (CONFIRMED, OVERRIDE)]
    return {
        "rules_from": parsed.rules_from.isoformat() if parsed.rules_from else "-",
        "rules_source": text["auto" if parsed.automatic_rules else "override"],
        "rules_unconfirmed": ", ".join(unconfirmed) or text["none"],
    }


BATTERY_HARDWARE_KEYS = (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_INVERTER_AC_MAX_KW,
    CONF_INVERTER_MODEL,
)


def _stored_inverter_ac_max(current: Callable[[str, Any], Any]) -> float:
    """Stored AC limit as the form default; a cleared or stale value shows 10."""
    raw = current(CONF_INVERTER_AC_MAX_KW, None)
    if not _in_range(raw, MIN_INVERTER_AC_MAX_KW, MAX_INVERTER_AC_MAX_KW):
        return DEFAULT_INVERTER_AC_MAX_KW
    return float(raw)


def _battery_planning_schema(
    current: Callable[[str, Any], Any] | None = None,
    suggestions: Mapping[str, Any] | None = None,
) -> vol.Schema:
    """Return the battery-planning fields.

    ``current`` is supplied by the options flow, and its presence is what makes
    the three hardware fields optional there. In the config flow they are
    required, because a new installation is walked through the form and can be
    complete from the start; in the options flow an installation upgrading from
    an earlier release has none of them, and forcing all three to be entered
    before a minimum state of charge could be changed would be a worse form than
    one that lets a user fill them in when they have the figures to hand.

    ``suggestions`` holds discovered values for keys that were never stored; they
    only prefill the form and are written when the user submits.
    """
    suggestions = suggestions or {}
    if current is None:
        return vol.Schema(
            {
                vol.Required(CONF_BATTERY_CAPACITY_KWH): _CAPACITY_SELECTOR,
                vol.Required(
                    CONF_BATTERY_MIN_SOC_PERCENT,
                    default=DEFAULT_BATTERY_MIN_SOC_PERCENT,
                ): _MIN_SOC_SELECTOR,
                vol.Required(CONF_BATTERY_MAX_CHARGE_KW): _BATTERY_POWER_SELECTOR,
                vol.Required(CONF_BATTERY_MAX_DISCHARGE_KW): _BATTERY_POWER_SELECTOR,
                vol.Optional(
                    CONF_INVERTER_AC_MAX_KW, default=DEFAULT_INVERTER_AC_MAX_KW
                ): _INVERTER_AC_SELECTOR,
                vol.Optional(
                    CONF_INVERTER_MODEL, default=DEFAULT_INVERTER_MODEL
                ): selector.TextSelector(),
            }
        )
    # With the emergency reserve ON the reserve sets the floor, so the manual
    # minimum is not offered. It is only left out of the form: the stored value
    # stays in the options (the save merges onto them), and switching the reserve
    # OFF shows it again. The flag is read from the stored options.
    reserve_on = bool(
        current(CONF_EMERGENCY_RESERVE_ENABLED, DEFAULT_EMERGENCY_RESERVE_ENABLED)
    )
    min_soc_field: dict[Any, Any] = (
        {}
        if reserve_on
        else {
            vol.Required(
                CONF_BATTERY_MIN_SOC_PERCENT,
                default=current(
                    CONF_BATTERY_MIN_SOC_PERCENT, DEFAULT_BATTERY_MIN_SOC_PERCENT
                ),
            ): _MIN_SOC_SELECTOR
        }
    )
    return vol.Schema(
        {
            vol.Optional(
                CONF_BATTERY_CAPACITY_KWH,
                description={
                    "suggested_value": current(
                        CONF_BATTERY_CAPACITY_KWH,
                        suggestions.get(CONF_BATTERY_CAPACITY_KWH),
                    )
                },
            ): _CAPACITY_SELECTOR,
            **min_soc_field,
            vol.Optional(
                CONF_BATTERY_MAX_CHARGE_KW,
                description={
                    "suggested_value": current(
                        CONF_BATTERY_MAX_CHARGE_KW,
                        suggestions.get(CONF_BATTERY_MAX_CHARGE_KW),
                    )
                },
            ): _BATTERY_POWER_SELECTOR,
            vol.Optional(
                CONF_BATTERY_MAX_DISCHARGE_KW,
                description={
                    "suggested_value": current(
                        CONF_BATTERY_MAX_DISCHARGE_KW,
                        suggestions.get(CONF_BATTERY_MAX_DISCHARGE_KW),
                    )
                },
            ): _BATTERY_POWER_SELECTOR,
            vol.Optional(
                CONF_INVERTER_AC_MAX_KW,
                default=_stored_inverter_ac_max(current),
            ): _INVERTER_AC_SELECTOR,
            vol.Optional(
                CONF_INVERTER_MODEL,
                description={
                    "suggested_value": current(CONF_INVERTER_MODEL, None)
                    or DEFAULT_INVERTER_MODEL
                },
            ): selector.TextSelector(),
        }
    )


_LEARNED_OVERRIDE_KEYS: tuple[str, ...] = (
    CONF_BATTERY_EFFICIENCY_OVERRIDE,
    CONF_BOILER_KWH_DAY_OVERRIDE,
    CONF_EV_KWH_DAY_OVERRIDE,
    CONF_NETTING_YTD_BALANCE_KWH,
    CONF_NETTING_BASELINE_KWH,
    CONF_NETTING_BASELINE_DATE,
    CONF_NETTING_PERIOD_START_MONTH,
    CONF_NETTING_PERIOD_START_DAY,
    CONF_GRID_POWER_ALT_ENTITY,
    CONF_PV_POWER_ALT_ENTITY,
)


def _stored_period_start(
    current: Callable[[str, Any], Any],
) -> tuple[int | None, int | None]:
    """Return the stored settlement start as form suggestions.

    A cleared (None), partial, non-numeric or stale pair (such as 31 April)
    is shown empty, so the frontend's own defaults submit without an error and
    never carry ``vol.UNDEFINED``.
    """
    month = current(CONF_NETTING_PERIOD_START_MONTH, None)
    day = current(CONF_NETTING_PERIOD_START_DAY, None)
    if not is_valid_period_start(month, day):
        return None, None
    return int(month), int(day)


def _validate_netting_period(
    submitted: Mapping[str, Any], stored: Callable[[str, Any], Any]
) -> dict[str, str]:
    """Return the error of a netting period start that is not a real date.

    Month and day are checked together (stored values fill in a field that is
    absent from the submission); a partially filled pair is unset, not an error.
    """
    month = submitted.get(CONF_NETTING_PERIOD_START_MONTH)
    day = submitted.get(CONF_NETTING_PERIOD_START_DAY)
    if month is None and day is None:
        return {}
    if month is None:
        month = stored(CONF_NETTING_PERIOD_START_MONTH, None)
    if day is None:
        day = stored(CONF_NETTING_PERIOD_START_DAY, None)
    if month is None or day is None or is_valid_period_start(month, day):
        return {}
    return {CONF_NETTING_PERIOD_START_DAY: "netting_period_invalid_date"}


def _validate_netting_baseline(
    submitted: Mapping[str, Any],
    stored: Callable[[str, Any], Any],
    today: date,
) -> dict[str, str]:
    """Return the errors of a netting baseline (kWh and date set together).

    A field absent from the submission falls back to the stored value, so only
    the resulting pair is judged. Both or neither must be set; the date must be
    a real past-or-today date on or after the start of the current period.
    """

    keys = (CONF_NETTING_BASELINE_KWH, CONF_NETTING_BASELINE_DATE)
    touched = any(k in submitted or submitted.get(f"clear_{k}") for k in keys)
    if not touched:
        return {}

    def _resolve(key: str) -> Any:
        if submitted.get(f"clear_{key}"):
            return None
        value = submitted[key] if key in submitted else stored(key, None)
        return None if value == "" else value

    kwh = _resolve(CONF_NETTING_BASELINE_KWH)
    raw_date = _resolve(CONF_NETTING_BASELINE_DATE)
    if (kwh is None) != (raw_date is None):
        return {CONF_NETTING_BASELINE_KWH: "netting_baseline_incomplete"}
    if raw_date is None or CONF_NETTING_BASELINE_DATE not in submitted:
        return {}
    try:
        baseline = date.fromisoformat(str(raw_date))
    except ValueError:
        return {CONF_NETTING_BASELINE_DATE: "netting_baseline_invalid_date"}
    if baseline > today:
        return {CONF_NETTING_BASELINE_DATE: "netting_baseline_future_date"}
    month, day, _source = resolve_period_start(
        _resolve(CONF_NETTING_PERIOD_START_MONTH),
        _resolve(CONF_NETTING_PERIOD_START_DAY),
    )
    start = date(today.year, month, day)
    if start > today:
        start = date(today.year - 1, month, day)
    if baseline < start:
        return {CONF_NETTING_BASELINE_DATE: "netting_baseline_before_period"}
    return {}


def _clamped_probe_interval(raw: Any) -> int:
    """Stored probe interval clamped into the allowed range for pre-filling."""
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return int(PROBE_INTERVAL_MAX)
    if seconds != seconds:  # NaN
        return int(PROBE_INTERVAL_MAX)
    return int(min(max(seconds, PROBE_INTERVAL_MIN), PROBE_INTERVAL_MAX))


def _learned_override_schema(current: Callable[[str, Any], Any]) -> vol.Schema:
    """Return the Advanced overrides of learned values; every field is optional.

    Empty means "use the learned value, else the default", so the page never
    asks for anything the EMS works out itself.
    """
    return vol.Schema(
        {
            vol.Optional(
                CONF_BATTERY_EFFICIENCY_OVERRIDE,
                description={
                    "suggested_value": current(CONF_BATTERY_EFFICIENCY_OVERRIDE, None)
                },
            ): _EFFICIENCY_SELECTOR,
            vol.Optional(
                CONF_BOILER_KWH_DAY_OVERRIDE,
                description={
                    "suggested_value": current(CONF_BOILER_KWH_DAY_OVERRIDE, None)
                },
            ): _BOILER_DEMAND_SELECTOR,
            vol.Optional(
                CONF_EV_KWH_DAY_OVERRIDE,
                description={
                    "suggested_value": current(CONF_EV_KWH_DAY_OVERRIDE, None)
                },
            ): _EV_DEMAND_SELECTOR,
            vol.Optional(
                CONF_NETTING_YTD_BALANCE_KWH,
                description={
                    "suggested_value": current(CONF_NETTING_YTD_BALANCE_KWH, None)
                },
            ): _NETTING_YTD_SELECTOR,
            vol.Optional(
                CONF_NETTING_BASELINE_KWH,
                description={
                    "suggested_value": current(CONF_NETTING_BASELINE_KWH, None)
                },
            ): _NETTING_YTD_SELECTOR,
            vol.Optional(
                CONF_NETTING_BASELINE_DATE,
                description={
                    "suggested_value": current(CONF_NETTING_BASELINE_DATE, None)
                },
            ): selector.DateSelector(),
            vol.Optional(
                CONF_NETTING_PERIOD_START_MONTH,
                description={"suggested_value": _stored_period_start(current)[0]},
            ): _NETTING_MONTH_SELECTOR,
            vol.Optional(
                CONF_NETTING_PERIOD_START_DAY,
                description={"suggested_value": _stored_period_start(current)[1]},
            ): _NETTING_DAY_SELECTOR,
            vol.Optional(
                CONF_GRID_POWER_ALT_ENTITY,
                description={
                    "suggested_value": current(CONF_GRID_POWER_ALT_ENTITY, None)
                },
            ): _POWER_SELECTOR,
            vol.Optional(
                CONF_GRID_SOURCE_OVERRIDE,
                default=current(CONF_GRID_SOURCE_OVERRIDE, None)
                or SOURCE_OVERRIDE_AUTO,
            ): _choice_selector(list(SOURCE_OVERRIDES)),
            vol.Optional(
                CONF_PV_POWER_ALT_ENTITY,
                description={
                    "suggested_value": current(CONF_PV_POWER_ALT_ENTITY, None)
                },
            ): _POWER_SELECTOR,
            vol.Optional(
                CONF_PV_SOURCE_OVERRIDE,
                default=current(CONF_PV_SOURCE_OVERRIDE, None) or SOURCE_OVERRIDE_AUTO,
            ): _choice_selector(list(SOURCE_OVERRIDES)),
        }
    )


def _validate_battery(user_input: dict[str, Any]) -> dict[str, str]:
    """Return errors for the battery-planning fields.

    One rule, and it is a real one rather than an arbitrary narrowing of the
    range: a minimum state of charge at or above the ceiling leaves no usable
    energy at all, so the battery could never be planned with. Expressed against
    the ceiling rather than against the literal 100 so that it keeps working
    unchanged when a later phase makes the ceiling configurable.
    """
    errors: dict[str, str] = {}
    # Absent while the emergency reserve is ON: the field is not shown then.
    minimum = user_input.get(CONF_BATTERY_MIN_SOC_PERCENT)
    if (
        isinstance(minimum, (int, float))
        and not isinstance(minimum, bool)
        and minimum >= BATTERY_MAX_SOC_PERCENT
    ):
        errors[CONF_BATTERY_MIN_SOC_PERCENT] = "min_soc_not_below_max"
    ac_max = user_input.get(CONF_INVERTER_AC_MAX_KW)
    if ac_max is not None and not _in_range(
        ac_max, MIN_INVERTER_AC_MAX_KW, MAX_INVERTER_AC_MAX_KW
    ):
        errors[CONF_INVERTER_AC_MAX_KW] = "out_of_range"
    return errors


#: Flat keys the safety step confirms; the missing step never asks them again.
CONF_GRID_CONNECTION_KW = "grid_connection_kw"
_SAFETY_KEYS = frozenset(
    {
        CONF_BATTERY_CAPACITY_KWH,
        CONF_BATTERY_MAX_CHARGE_KW,
        CONF_BATTERY_MAX_DISCHARGE_KW,
        CONF_GRID_CONNECTION_KW,
        CONF_BATTERY_MIN_SOC_PERCENT,
        CONF_BATTERY_POWER_SIGN,
        CONF_GRID_POWER_SIGN,
    }
)
#: Profile items that prefill the safety step (category, key) -> flat key.
_SAFETY_PROFILE_ITEMS = {
    ("battery", "capacity_kwh"): CONF_BATTERY_CAPACITY_KWH,
    ("grid", "connection_kw"): CONF_GRID_CONNECTION_KW,
}
_GRID_CONNECTION_MIN_KW = 0.1
_GRID_CONNECTION_MAX_KW = 100.0


def _in_range(value: Any, low: float, high: float) -> bool:
    """Return whether ``value`` is a real number within ``low``..``high``."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and low <= value <= high
    )


def _validate_safety(user_input: dict[str, Any]) -> dict[str, str]:
    """Return field errors for the safety step; empty when it may continue."""
    errors = _validate_battery(user_input)
    ranges = {
        CONF_BATTERY_CAPACITY_KWH: (MIN_BATTERY_CAPACITY_KWH, MAX_BATTERY_CAPACITY_KWH),
        CONF_BATTERY_MAX_CHARGE_KW: (MIN_BATTERY_POWER_KW, MAX_BATTERY_POWER_KW),
        CONF_BATTERY_MAX_DISCHARGE_KW: (MIN_BATTERY_POWER_KW, MAX_BATTERY_POWER_KW),
        CONF_GRID_CONNECTION_KW: (_GRID_CONNECTION_MIN_KW, _GRID_CONNECTION_MAX_KW),
    }
    for key, (low, high) in ranges.items():
        if key not in errors and not _in_range(user_input.get(key), low, high):
            errors[key] = "out_of_range"
    for key, options in (
        (CONF_BATTERY_POWER_SIGN, BATTERY_SIGN_OPTIONS),
        (CONF_GRID_POWER_SIGN, GRID_SIGN_OPTIONS),
    ):
        if user_input.get(key) not in options:
            errors[key] = "invalid_sign"
    return errors


def _stored_site_ids(raw: Any) -> list[str]:
    """Return the stored site identifiers, sorted and filtered.

    Deliberately tolerant of a hand-edited document: a null or a number among
    the entries costs that entry rather than the whole form.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    return sorted({item for item in raw if isinstance(item, str) and item})


async def _site_options(
    hass: HomeAssistant,
    *,
    entry_id: str | None,
    stored: Sequence[str],
) -> list[selector.SelectOptionDict] | None:
    """Return the selectable Solcast sites, or ``None`` if none could be read.

    ``None`` means discovery failed or the boundary is unusable, and the caller
    must then leave the stored selection completely alone. Overwriting a valid
    selection because Solcast happened to be reloading would silently change
    which roofs the plan is about.

    A stored identifier the source no longer offers is **kept in the option
    list**, labelled as missing. That is the lesson the two dropdowns above
    already carry: a ``SelectSelector`` validates its submission against its
    option list, so a stored value that has vanished rejects *every* submission
    of the form at schema validation -- leaving the user unable to change any
    unrelated setting. It is also the right behaviour on its own terms, because a
    site that disappears must stay visible rather than being silently dropped.
    """
    capability = discover_solcast(hass, entry_id)
    if not capability.usable or not capability.diagnostic_service:
        return None

    facts = await read_facts(hass)
    if facts is None or not facts.sites:
        return None

    options = [
        selector.SelectOptionDict(value=site.resource_id, label=site.name)
        for site in sorted(facts.sites, key=lambda site: site.name.lower())
    ]
    known = {site.resource_id for site in facts.sites}
    options.extend(
        selector.SelectOptionDict(
            value=site_id, label=f"{site_id} (no longer offered by Solcast)"
        )
        for site_id in sorted(set(stored) - known)
    )
    return options


def _valid_wear_basis(value: Any) -> str | None:
    """The stored wear basis for the form, None when unset or stale."""
    return value if isinstance(value, str) and value in WEAR_BASES else None


def _sign_selector(options: tuple[str, ...], key: str) -> selector.SelectSelector:
    """Return a translated dropdown for a sign convention."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(options),
            mode=selector.SelectSelectorMode.DROPDOWN,
            translation_key=key,
        )
    )


def _entry_options(hass: HomeAssistant, domain: str) -> list[selector.SelectOptionDict]:
    """Return selectable config entries of ``domain``."""
    return [
        selector.SelectOptionDict(value=entry.entry_id, label=entry.title)
        for entry in hass.config_entries.async_entries(domain)
    ]


def _valid_default(
    value: str | None, options: list[selector.SelectOptionDict]
) -> str | None:
    """Return ``value`` if it is still a selectable option, else ``None``.

    ``None`` (an empty field) is used instead of ``vol.UNDEFINED`` because the
    result goes into ``suggested_value`` and ``vol.UNDEFINED`` cannot be JSON
    serialised, which shows the frontend an empty "Error".

    A ``SelectSelector`` validates a submitted value against its option list on
    the server side, and a form default is not exempt. Pre-filling a stale
    config-entry id therefore produces a form that renders normally and then
    refuses every submission.
    """
    if value is not None and any(option["value"] == value for option in options):
        return value
    return None


#: Multi-select field of the detected step: items the user marks as wrong.
CONF_WRONG_ITEMS = "wrong_items"


_SUPPLIER_CHOICE = "supplier_choice"
_SAVINGS_COMFORT = "savings_vs_comfort"
#: At or above this slider value the optimiser steers; below it the inverter does.
_SAVINGS_STEERING_THRESHOLD = 50


def _categories_of(profile: Any, rejected: set[tuple[str, str]]) -> set[str]:
    """Return the categories with a non-rejected item; ``present: False`` is absent."""
    return {
        i.category
        for i in profile.items
        if (i.category, i.key) not in rejected
        and not (i.key == "present" and i.value is False)
    }


def _present_categories(state: WizardState) -> set[str]:
    """Categories present after the profile and the answers of the missing step."""
    present = _categories_of(state.profile, state.rejected)
    answer = state.draft.get(spec_for("ev", "present").storage_key)
    if answer is True:
        present.add("ev")
    elif answer is False:
        present.discard("ev")
    return present


def steering_for_slider(value: float) -> str:
    """Map the savings-versus-comfort slider (0..100) to the steering option."""
    if value >= _SAVINGS_STEERING_THRESHOLD:
        return STEERING_EMS_LP
    return STEERING_ALPHAESS_OWN


def _preferences_schema(
    present: set[str], current: Callable[[str, Any], Any] | None = None
) -> vol.Schema:
    """Return the preference fields for the categories that are present.

    Shared by the setup wizard and the options page. The wizard has nothing
    stored yet and takes the defaults; the options page passes ``current`` so the
    fields start at the stored values.
    """

    def stored(key: str, default: Any) -> Any:
        return default if current is None else current(key, default)

    fields: dict[Any, Any] = {}
    if "battery" in present:
        savings = (
            100 if stored(CONF_STEERING, DEFAULT_STEERING) == STEERING_EMS_LP else 0
        )
        fields[vol.Required(_SAVINGS_COMFORT, default=savings)] = _number_selector(
            minimum=0, maximum=100, step=1, unit="%"
        )
    if "heating" in present:
        for key, default in (
            (CONF_BOILER_T_MIN_C, DEFAULT_BOILER_T_MIN_C),
            (CONF_BOILER_T_MAX_C, DEFAULT_BOILER_T_MAX_C),
        ):
            fields[vol.Required(key, default=stored(key, default))] = _number_selector(
                minimum=MIN_BOILER_TEMP_C, maximum=MAX_BOILER_TEMP_C, step=1, unit="°C"
            )
        fields[
            vol.Required(
                CONF_BOILER_COMFORT_C,
                default=_boiler_comfort_default(
                    lambda key, default: stored(
                        key,
                        {
                            CONF_BOILER_T_MIN_C: DEFAULT_BOILER_T_MIN_C,
                            CONF_BOILER_T_MAX_C: DEFAULT_BOILER_T_MAX_C,
                        }.get(key, default),
                    )
                ),
            )
        ] = _number_selector(
            minimum=MIN_BOILER_TEMP_C, maximum=MAX_BOILER_TEMP_C, step=1, unit="°C"
        )
    if "ev" in present:
        fields[
            vol.Required(
                CONF_EV_DEPARTURE_TIME,
                default=stored(CONF_EV_DEPARTURE_TIME, DEFAULT_EV_DEPARTURE_TIME),
            )
        ] = selector.TimeSelector()
        fields[
            vol.Optional(
                CONF_EV_REQUIRED_ENERGY_KWH,
                description={
                    "suggested_value": stored(
                        CONF_EV_REQUIRED_ENERGY_KWH, DEFAULT_EV_REQUIRED_ENERGY_KWH
                    )
                },
            )
        ] = _number_selector(
            minimum=0.0, maximum=MAX_EV_REQUIRED_ENERGY_KWH, step=0.5, unit="kWh"
        )
    return vol.Schema(fields)


def _page_schema(
    schema: vol.Schema, keys: Iterable[str], *, exclude: bool = False
) -> vol.Schema:
    """Return ``schema`` limited to ``keys`` (or to everything but ``keys``)."""
    wanted = set(keys)
    return vol.Schema(
        {
            marker: validator
            for marker, validator in schema.schema.items()
            if (str(marker) in wanted) != exclude
        }
    )


#: The consent page: the central control mode, one permit per device and the
#: airco device list. It only writes options; the readers live elsewhere.
_PERMIT_KEYS: tuple[str, ...] = (
    CONF_PERMIT_BATTERY,
    CONF_PERMIT_EV,
    CONF_PERMIT_BOILER,
    CONF_PERMIT_AIRCO,
    CONF_PERMIT_PV_CURTAIL,
)
#: Older per-device consent flags. The permits replace them on screen, so they
#: moved to the advanced control page; the stored keys are unchanged.
_LEGACY_CONSENT_KEYS: tuple[str, ...] = (
    CONF_EV_CONTROL_ENABLED,
    CONF_AIRCO_CONTROL_ENABLED,
)


def _control_mode_schema(current: Callable[[str, Any], Any]) -> vol.Schema:
    """Return the control mode, permit and airco device list schema."""
    mode = current(CONF_CONTROL_MODE, CONTROL_MODE_OFF)
    if mode == CONTROL_MODE_SHADOW:
        mode = CONTROL_MODE_TRIAL
    if mode not in CONTROL_MODE_OPTIONS:
        mode = CONTROL_MODE_OFF
    fields: dict[Any, Any] = {
        vol.Required(CONF_CONTROL_MODE, default=mode): _sign_selector(
            CONTROL_MODE_OPTIONS, "control_mode"
        )
    }
    for key in _PERMIT_KEYS:
        fields[vol.Required(key, default=current(key, False) is True)] = (
            selector.BooleanSelector()
        )
    fields[
        vol.Required(
            CONF_EXECUTION_SINGLE_AUTHORITY,
            default=current(
                CONF_EXECUTION_SINGLE_AUTHORITY, DEFAULT_EXECUTION_SINGLE_AUTHORITY
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_STOP_ON_LIVE_HOLD,
            default=current(
                CONF_EXECUTION_STOP_ON_LIVE_HOLD, DEFAULT_EXECUTION_STOP_ON_LIVE_HOLD
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE,
            default=current(
                CONF_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE,
                DEFAULT_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_DISPATCH_READBACK_SETTLE,
            default=current(
                CONF_DISPATCH_READBACK_SETTLE,
                DEFAULT_DISPATCH_READBACK_SETTLE,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_POST_STOP_PEAK_SHADOW,
            default=current(
                CONF_EXECUTION_POST_STOP_PEAK_SHADOW,
                DEFAULT_EXECUTION_POST_STOP_PEAK_SHADOW,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_HOLD_AFTER_CHARGE_STOP,
            default=current(
                CONF_EXECUTION_HOLD_AFTER_CHARGE_STOP,
                DEFAULT_EXECUTION_HOLD_AFTER_CHARGE_STOP,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_OPEN_ROW_REFRESH,
            default=current(
                CONF_EXECUTION_OPEN_ROW_REFRESH,
                DEFAULT_EXECUTION_OPEN_ROW_REFRESH,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE,
            default=current(
                CONF_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE,
                DEFAULT_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
            default=current(
                CONF_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
                DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_CARRY_WITHIN_SOC_STEP,
            default=current(
                CONF_EXECUTION_CARRY_WITHIN_SOC_STEP,
                DEFAULT_EXECUTION_CARRY_WITHIN_SOC_STEP,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
            default=current(
                CONF_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
                DEFAULT_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT,
            default=current(
                CONF_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT,
                DEFAULT_START_COOLDOWN_AFTER_STAGE_A_HOLD_EXEMPT,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXPORT_RUNNING_QUARTER_ROW,
            default=current(
                CONF_EXPORT_RUNNING_QUARTER_ROW,
                DEFAULT_EXPORT_RUNNING_QUARTER_ROW,
            )
            is not False,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_DEADMAN_REVIEW_AFTER_STOP_GUARD,
            default=current(
                CONF_DEADMAN_REVIEW_AFTER_STOP_GUARD,
                DEFAULT_DEADMAN_REVIEW_AFTER_STOP_GUARD,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_EXECUTION_SAFE_START_ORDER,
            default=current(
                CONF_EXECUTION_SAFE_START_ORDER,
                DEFAULT_EXECUTION_SAFE_START_ORDER,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_BOILER_RELEASE_ON_GATE_CLOSE,
            default=current(
                CONF_BOILER_RELEASE_ON_GATE_CLOSE,
                DEFAULT_BOILER_RELEASE_ON_GATE_CLOSE,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_PLAN_QUARTER_START_SOC_ANCHOR,
            default=current(
                CONF_PLAN_QUARTER_START_SOC_ANCHOR,
                DEFAULT_PLAN_QUARTER_START_SOC_ANCHOR,
            )
            is True,
        )
    ] = selector.BooleanSelector()
    fields[
        vol.Required(
            CONF_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
            default=current(
                CONF_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
                DEFAULT_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
            ),
        )
    ] = _KEEP_ADVANTAGE_SELECTOR
    devices = current(CONF_AIRCO_DEVICES, None)
    fields[
        vol.Optional(
            CONF_AIRCO_DEVICES,
            description={
                "suggested_value": [d for d in devices if isinstance(d, str)]
                if isinstance(devices, (list, tuple))
                else []
            },
        )
    ] = selector.DeviceSelector(
        selector.DeviceSelectorConfig(
            multiple=True,
            entity=selector.EntityFilterSelectorConfig(domain="climate"),
        )
    )
    return vol.Schema(fields)


#: Fields that live on the preferences page (shared with the wizard step).
_PREFERENCE_KEYS: tuple[str, ...] = (
    CONF_STEERING,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_COMFORT_C,
    CONF_EV_DEPARTURE_TIME,
    CONF_EV_REQUIRED_ENERGY_KWH,
)
#: Fields of the heating, cooling and hot water page (airco, boiler, weather).
_HEATING_KEYS: tuple[str, ...] = (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_POWER_MAX_KW,
    CONF_AIRCO_HEAT_BELOW_C,
    CONF_AIRCO_COOL_ABOVE_C,
    CONF_AIRCO_CONTROL_ENABLED,
    CONF_AIRCO_DEVICE,
    CONF_WEATHER_LOAD_ENABLED,
    CONF_WEATHER_LOAD_ADD_BACK_FLEX,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_VOLUME_L,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_BOILER_DEVICE,
)
#: Write targets (the devices the EMS commands). They live only on the advanced
#: "Control targets" page; the stored keys are the ones used before.
_CONTROL_TARGET_KEYS: tuple[str, ...] = (
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_LIMIT_READBACK_ENTITY,
    CONF_EV_CHARGER_DEVICE,
    CONF_EV_CHARGE_SWITCH_ENTITY,
    CONF_EV_CURRENT_NUMBER_ENTITY,
    CONF_EV_POWER_NUMBER_ENTITY,
    CONF_EV_MODE_SELECT_ENTITY,
    CONF_BOILER_DEVICE,
    CONF_AIRCO_DEVICE,
)
#: The one basis page per thermal device: its planning inputs, no write targets
#: and no control switches.
_AIRCO_PAGE_KEYS: tuple[str, ...] = (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_POWER_MAX_KW,
    CONF_AIRCO_HEAT_BELOW_C,
    CONF_AIRCO_COOL_ABOVE_C,
    CONF_WEATHER_LOAD_ENABLED,
    CONF_WEATHER_LOAD_ADD_BACK_FLEX,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_FALLBACK_ENTITY,
)


def _boiler_row_stats(options: Mapping[str, Any], roles: Mapping[str, Any]) -> set[str]:
    """Statistic ids of the boiler row, once a boiler sensor key is set.

    Empty while neither new key is set, so the energy page keeps writing the
    boiler row for entries that never used the boiler page.
    """
    energy = options.get(CONF_BOILER_ENERGY_ENTITY)
    power = options.get(CONF_BOILER_POWER_ENTITY)
    if not (isinstance(energy, str) and energy) and not (
        isinstance(power, str) and power
    ):
        return set()
    rows = {stat for stat, role in roles.items() if role == BOILER_ROLE}
    if isinstance(energy, str) and energy:
        rows.add(energy)
    return rows


_BOILER_PAGE_KEYS: tuple[str, ...] = (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_VOLUME_L,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
)
#: Pages offered behind the single advanced menu entry.
ADVANCED_MENU_STEPS: tuple[str, ...] = (
    "control",
    "energy",
    "advanced",
    "supplier_advanced",
    "control_targets",
    "dashboard_rebuild",
    "rooms",
)
#: Boiler fields that the EV schema carries; the heating page owns them.
_BOILER_KEYS_IN_EV_SCHEMA: tuple[str, ...] = (CONF_BOILER_DEVICE,)
#: Fields of the supplier and prices page; the rest of the economic schema stays
#: on the economics page.
_SUPPLIER_PAGE_KEYS: tuple[str, ...] = (
    CONF_SUPPLIER_ID,
    CONF_CONTRACT_ID,
)
#: Technical economic fields and price-source settings of the Advanced page, in
#: form order. Same option keys and defaults as before; only the page moved.
_ADVANCED_MOVED_KEYS: tuple[str, ...] = (
    CONF_MINIMUM_TRADE_GAIN_EUR,
    CONF_GRID_CHARGE_MARGIN_EUR_PER_KWH,
    CONF_MIN_CHARGE_NET_BENEFIT_EUR,
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    CONF_BATTERY_HOLD_THRESHOLD_EUR_PER_KWH,
    CONF_EXPORT_UNCERTAINTY_CAP_EUR_PER_KWH,
    CONF_OWN_PRICE_SOURCE_ORDER,
    CONF_ENTSOE_TOKEN,
    CONF_PRICE_RETENTION_DAYS,
)
#: Statutory values and fees of the advanced supplier page, in form order. Empty
#: means automatic.
_SUPPLIER_ADVANCED_KEYS: tuple[str, ...] = (
    CONF_ENERGY_TAX_EUR_KWH,
    CONF_EXPORT_TAX_REFUND_EUR_KWH,
    CONF_EXPORT_FLOOR_EUR_KWH,
    CONF_FEED_IN_FEE_EUR_KWH,
    CONF_ENERGY_TAX_TABLE,
    CONF_TAX_REDUCTION_EUR_YEAR,
    CONF_TAX_REDUCTION_FROM,
    CONF_REGISTRY_REMOTE_UPDATE,
)


def _validate_preferences(
    present: set[str], user_input: dict[str, Any]
) -> dict[str, str]:
    if (
        "heating" in present
        and user_input[CONF_BOILER_T_MIN_C] > user_input[CONF_BOILER_T_MAX_C]
    ):
        return {"base": "boiler_t_min_above_t_max"}
    if "heating" in present and user_input[CONF_BOILER_T_MAX_C] > BOILER_SETPOINT_MAX_C:
        return {"base": "boiler_t_max_above_device_max"}
    if (
        "heating" in present
        and user_input.get(CONF_BOILER_COMFORT_C) is not None
        and resolve_boiler_comfort(
            {
                CONF_BOILER_T_MIN_C: user_input[CONF_BOILER_T_MIN_C],
                CONF_BOILER_T_MAX_C: user_input[CONF_BOILER_T_MAX_C],
                CONF_BOILER_COMFORT_C: user_input[CONF_BOILER_COMFORT_C],
            }
        ).error
    ):
        return {"base": "boiler_comfort_out_of_range"}
    return {}


def _preference_data(present: set[str], user_input: dict[str, Any]) -> dict[str, Any]:
    """Map the answers to the existing config keys; fields not shown are ignored."""
    data: dict[str, Any] = {}
    for key in _preferences_schema(present).schema:
        name = str(key)
        if name == _SAVINGS_COMFORT:
            data[CONF_STEERING] = steering_for_slider(float(user_input[name]))
        elif name in user_input:
            data[name] = user_input[name]
    return data


class AlphaEmsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Guided setup for one Alpha EMS Manager instance."""

    # v1 was the previous integration's source model. Bumping this is what lets
    # async_migrate_entry recognise and reject a legacy entry instead of loading
    # it with no usable sources.
    VERSION = CONFIG_ENTRY_VERSION
    MINOR_VERSION = CONFIG_ENTRY_MINOR_VERSION

    def __init__(self) -> None:
        """Start with an empty draft configuration."""
        self._data: dict[str, Any] = {}
        self._wizard_state: WizardState | None = None

    # -- guided wizard (skeleton) -----------------------------------------

    def _wizard(self) -> WizardState:
        """Return the wizard state, creating it on first use."""
        if self._wizard_state is None:
            profile = get_profile(self.hass)
            # The safety step is never skipped, whatever the profile holds.
            needed = {"safety", "supplier", "supplier_terms"}
            if profile.items:
                needed.add("detected")
            if required_missing_items(profile):
                needed.add("missing")
            # Which preferences apply depends on the missing-step answers, so
            # the step is decided when it is reached and skipped when empty.
            needed.add("preferences")
            self._wizard_state = WizardState(
                profile=profile, remaining=remaining_steps(needed)
            )
        return self._wizard_state

    async def _async_goto(self, current: str) -> ConfigFlowResult:
        """Forward to the step that follows ``current`` in the router."""
        target = next_step(self._wizard().remaining, current)
        return await getattr(self, f"async_step_{target}")()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the welcome and forward to the router."""
        return await self.async_step_welcome(user_input)

    async def async_step_welcome(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Welcome screen; it only forwards to the guided steps."""
        if user_input is not None:
            return await self._async_goto("welcome")
        return self.async_show_form(step_id="welcome", data_schema=vol.Schema({}))

    # Placeholders: routed to, then forward until their own issues land.
    def _detected_text(self) -> str:
        """Return the profile grouped by category with a confidence wording."""
        profile = self._wizard().profile
        words = CONFIDENCE_LABELS.get(
            self.hass.config.language, CONFIDENCE_LABELS["en"]
        )
        origins = ORIGIN_LABELS.get(self.hass.config.language, ORIGIN_LABELS["en"])
        lines = []
        for category in profile.categories():
            lines.append(f"{category}:")
            for item in profile.by_category(category):
                label = words[confidence_label(item.confidence)]
                parts = [label, origins.get(item.origin, item.origin)]
                if item_is_asked(item):
                    parts.append(origins["asked"])
                lines.append(f"- {item.key}: {item.value} ({', '.join(parts)})")
        return "\n".join(lines)

    async def async_step_detected(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """List the detected items; the user marks the wrong ones."""
        state = self._wizard()
        items = {(i.category, i.key): i for i in state.profile.items}
        if not items:
            return await self._async_goto("detected")
        # Only roles the automatic recognition is not sure about are asked; the
        # rest is accepted without a question and stays listed in the text.
        asked = {ck: i for ck, i in items.items() if item_is_asked(i)}
        if user_input is not None or not asked:
            wrong = set((user_input or {}).get(CONF_WRONG_ITEMS, []))
            state.rejected = {ck for ck in asked if item_id(*ck) in wrong}
            for ck, item in items.items():
                if ck not in state.rejected:
                    state.draft[spec_for(*ck).storage_key] = item.value
            if state.rejected and "missing" not in state.remaining:
                state.remaining = remaining_steps(set(state.remaining) | {"missing"})
            return await self._async_goto("detected")
        options = [
            selector.SelectOptionDict(
                value=item_id(*ck), label=f"{ck[0]} / {ck[1]}: {item.value}"
            )
            for ck, item in asked.items()
        ]
        schema = vol.Schema(
            {
                vol.Optional(CONF_WRONG_ITEMS, default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="detected",
            data_schema=schema,
            description_placeholders={"detected": self._detected_text()},
        )

    async def async_step_safety(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the safety limits and sign conventions; never skipped.

        Values found in the profile are only suggested. Nothing is stored until
        the user submits the step, and a limit the profile does not give has no
        default: the field stays empty and is required.
        """
        state = self._wizard()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_safety(user_input)
            if not errors:
                state.draft.update(user_input)
                return await self._async_goto("safety")
        suggested: dict[str, Any] = {}
        for ck, key in _SAFETY_PROFILE_ITEMS.items():
            if ck in state.rejected:
                continue
            item = next(
                (i for i in state.profile.items if (i.category, i.key) == ck), None
            )
            if item is not None:
                suggested[key] = item.value
        suggested.update({k: v for k, v in state.draft.items() if k in _SAFETY_KEYS})
        suggested.update(user_input or {})
        schema = vol.Schema(
            {
                vol.Required(CONF_BATTERY_CAPACITY_KWH): _CAPACITY_SELECTOR,
                vol.Required(CONF_BATTERY_MAX_CHARGE_KW): _BATTERY_POWER_SELECTOR,
                vol.Required(CONF_BATTERY_MAX_DISCHARGE_KW): _BATTERY_POWER_SELECTOR,
                vol.Required(CONF_GRID_CONNECTION_KW): _number_selector(
                    minimum=_GRID_CONNECTION_MIN_KW,
                    maximum=_GRID_CONNECTION_MAX_KW,
                    step=0.1,
                    unit="kW",
                ),
                vol.Required(
                    CONF_BATTERY_MIN_SOC_PERCENT,
                    default=DEFAULT_BATTERY_MIN_SOC_PERCENT,
                ): _MIN_SOC_SELECTOR,
                vol.Required(
                    CONF_BATTERY_POWER_SIGN, default=DEFAULT_BATTERY_POWER_SIGN
                ): _sign_selector(BATTERY_SIGN_OPTIONS, "battery_power_sign"),
                vol.Required(
                    CONF_GRID_POWER_SIGN, default=DEFAULT_GRID_POWER_SIGN
                ): _sign_selector(GRID_SIGN_OPTIONS, "grid_power_sign"),
            }
        )
        return self.async_show_form(
            step_id="safety",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def async_step_missing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask only for absent, uncertain or rejected items; skip when none."""
        state = self._wizard()
        wanted = [
            ck
            for ck in required_missing_items(state.profile, state.rejected)
            # Already confirmed in the safety step, which always runs first.
            if spec_for(*ck).storage_key not in _SAFETY_KEYS
        ]
        if not wanted:
            return await self._async_goto("missing")
        errors: dict[str, str] = {}
        fields = {item_id(*ck): spec_for(*ck) for ck in wanted}
        if user_input is not None:
            for fid, spec in fields.items():
                if spec.kind == "power_entity" and fid in user_input:
                    error = validate_power_entity(self.hass, user_input[fid])
                    if error:
                        errors[fid] = error
            if not errors:
                for fid, spec in fields.items():
                    if fid in user_input:
                        state.draft[spec.storage_key] = user_input[fid]
                return await self._async_goto("missing")
        schema_dict: dict[Any, Any] = {}
        for fid, spec in fields.items():
            if spec.kind == "boolean":
                sel: Any = selector.BooleanSelector()
            elif spec.kind == "power_entity":
                sel = _POWER_SELECTOR
            else:
                sel = _number_selector(
                    minimum=spec.minimum,
                    maximum=spec.maximum,
                    step=spec.step,
                    unit=spec.unit,
                )
            schema_dict[vol.Required(fid)] = sel
        names = ", ".join(fields)
        return self.async_show_form(
            step_id="missing",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema_dict), user_input
            ),
            errors=errors,
            description_placeholders={"missing": names},
        )

    async def async_step_supplier(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the supplier contract; leaving it empty stores nothing.

        Stores the same two keys as the supplier options page.
        """
        state = self._wizard()
        choices = await async_supplier_choices(self.hass, dt_util.now().date())
        errors: dict[str, str] = {}
        if user_input is not None:
            picked = user_input.get(_SUPPLIER_CHOICE) or ""
            by_value = {c.value: c for c in choices}
            if picked and picked not in by_value:
                errors["base"] = "supplier_unknown"
            else:
                for key in (CONF_SUPPLIER_ID, CONF_CONTRACT_ID):
                    state.draft.pop(key, None)
                if picked:
                    state.draft[CONF_SUPPLIER_ID] = by_value[picked].supplier_id
                    state.draft[CONF_CONTRACT_ID] = by_value[picked].contract_id
                return await self._async_goto("supplier")
        schema = vol.Schema(
            {
                vol.Optional(_SUPPLIER_CHOICE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=c.value, label=c.label)
                            for c in choices
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="supplier",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_supplier_terms(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show mark-up, compensation, VAT and energy tax; confirm them once.

        Skipped when no supplier was chosen. The confirmation is stored under
        the same key and shape as the supplier_terms options step.
        """
        state = self._wizard()
        supplier = state.draft.get(CONF_SUPPLIER_ID)
        contract = state.draft.get(CONF_CONTRACT_ID)
        today = dt_util.now().date()
        registry = await async_load_registry(self.hass) if supplier else None
        profile = profile_at(registry, supplier, contract, today) if registry else None
        state.draft.pop(CONF_USER_TERMS, None)
        if profile is None:
            return await self._async_goto("supplier_terms")
        if user_input is not None:
            if user_input.get("confirm_profile"):
                confirmation = ProfileConfirmation(
                    version=profile.version,
                    valid_from=profile.valid_from,
                    components=frozenset(
                        kind
                        for kind in unconfirmed_kinds(profile)
                        if user_input.get(_confirm_key(kind))
                    ),
                    conditions=frozenset(),
                )
                state.draft[CONF_USER_TERMS] = (
                    UserTerms().with_confirmation(profile, confirmation).to_dict()
                )
            return await self._async_goto("supplier_terms")
        fields: dict[Any, Any] = {
            vol.Required("confirm_profile", default=False): selector.BooleanSelector()
        }
        for comp in profile.components:
            if not comp.confirmed and comp.value is not None:
                fields[vol.Optional(_confirm_key(comp.kind), default=False)] = (
                    selector.BooleanSelector()
                )
        return self.async_show_form(
            step_id="supplier_terms",
            data_schema=vol.Schema(fields),
            description_placeholders={
                "supplier": f"{profile.supplier_id} / {profile.contract_id}",
                "terms": _catalogue_terms_text(
                    terms_for_choice(
                        registry, supplier, contract, today, effective_rules()
                    ),
                    self.hass.config.language,
                ),
            },
        )

    async def async_step_preferences(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask comfort and savings preferences, only for equipment present."""
        state = self._wizard()
        present = _present_categories(state)
        if not _preferences_schema(present).schema:
            return await self._async_goto("preferences")
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_preferences(present, user_input)
            if not errors:
                state.draft.update(_preference_data(present, user_input))
                return await self._async_goto("preferences")
        return self.async_show_form(
            step_id="preferences",
            data_schema=self.add_suggested_values_to_schema(
                _preferences_schema(present), user_input
            ),
            errors=errors,
        )

    async def async_step_summary(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the detected profile and create the entry from it."""
        if user_input is not None:
            state = self._wizard()
            # Accepted detections for sensors the wizard did not ask about; a
            # value the user entered or rejected is never replaced.
            detected = {
                key: entity
                for key, entity in state.profile.sources
                if key not in state.draft
                and not (
                    key == CONF_GRID_POWER_ENTITY
                    and ("grid", "power_entity") in state.rejected
                )
            }
            return self.async_create_entry(
                title=DEFAULT_INSTANCE_NAME,
                data={CONF_NAME: DEFAULT_INSTANCE_NAME, **detected, **state.draft},
            )
        profile = self._wizard().profile
        summary = ", ".join(profile.categories()) or "-"
        return self.async_show_form(
            step_id="summary",
            data_schema=vol.Schema({}),
            description_placeholders={"detected": summary},
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> AlphaEmsOptionsFlow:
        """Return the options flow handler."""
        return AlphaEmsOptionsFlow()


_EMERGENCY_TARGET_KEYS = (
    CONF_EMERGENCY_TARGET_NORMAL,
    CONF_EMERGENCY_TARGET_WINTER,
    CONF_EMERGENCY_TARGET_ELEVATED,
    CONF_EMERGENCY_TARGET_STORM,
    CONF_EMERGENCY_TARGET_ANNOUNCED,
)
_EMERGENCY_TARGET_DEFAULTS = (
    DEFAULT_EMERGENCY_TARGET_NORMAL,
    DEFAULT_EMERGENCY_TARGET_WINTER,
    DEFAULT_EMERGENCY_TARGET_ELEVATED,
    DEFAULT_EMERGENCY_TARGET_STORM,
    DEFAULT_EMERGENCY_TARGET_ANNOUNCED,
)
# Winter window months of the emergency step (whole numbers 1..12).
_EMERGENCY_WINTER_MONTH_DEFAULTS = {
    CONF_EMERGENCY_WINTER_START_MONTH: DEFAULT_EMERGENCY_WINTER_START_MONTH,
    CONF_EMERGENCY_WINTER_END_MONTH: DEFAULT_EMERGENCY_WINTER_END_MONTH,
}


def _valid_month(value: Any, default: int) -> int:
    """Return ``value`` as a whole month 1..12, else ``default``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value) if value == int(value) and 1 <= value <= 12 else default


# Marker the diagnostics redaction puts in place of a secret value. It is never
# a real value, so the emergency step ignores it for every stored value.
_REDACTION_MARKER = "**REDACTED**"
# Field of the emergency step that lists the values to clear; never stored.
CONF_EMERGENCY_CLEAR_FIELDS = "emergency_clear_fields"
# Optional keys: absent from the input keeps the stored value, present and
# empty clears it.
_EMERGENCY_OPTIONAL_KEYS = (
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_POSTCODE,
    CONF_EMERGENCY_KNMI_API_KEY,
    CONF_EMERGENCY_CALENDAR_ENTITY,
)


CONF_OUTAGE_PRIVATE_SIMULATION_APPROVED = "outage_private_simulation_approved"


def _outage_schema(
    selected: Mapping[str, list[str]],
    auto_control: bool = False,
    approved: bool = False,
    work_mode_bad_values: Any = None,
    numeric_ups_enabled: bool = True,
) -> vol.Schema:
    """Return the outage selection form; nothing is selected by default.

    The stored selection is only suggested, never a default, so an empty
    submit always stores an empty configuration.
    """

    def optional(key: str) -> vol.Optional:
        if selected.get(key):
            return vol.Optional(key, description={"suggested_value": selected[key]})
        return vol.Optional(key)

    def optional_text() -> vol.Optional:
        # Text and numeric codes are both stored as text; never a default.
        codes = (
            [str(v) for v in work_mode_bad_values if v is not None and str(v).strip()]
            if isinstance(work_mode_bad_values, (list, tuple))
            else []
        )
        if codes:
            return vol.Optional(
                CONF_OUTAGE_WORK_MODE_BAD_VALUES,
                description={"suggested_value": codes},
            )
        return vol.Optional(CONF_OUTAGE_WORK_MODE_BAD_VALUES)

    return vol.Schema(
        {
            optional(CONF_OUTAGE_AREAS): selector.AreaSelector(
                selector.AreaSelectorConfig(multiple=True)
            ),
            optional(CONF_OUTAGE_DEVICES): selector.DeviceSelector(
                selector.DeviceSelectorConfig(multiple=True)
            ),
            optional(CONF_OUTAGE_ENTITIES): selector.EntitySelector(
                selector.EntitySelectorConfig(multiple=True)
            ),
            vol.Optional(
                CONF_OUTAGE_AUTOMATIC_CONTROL, default=auto_control
            ): selector.BooleanSelector(),
            vol.Optional(
                CONF_OUTAGE_PRIVATE_SIMULATION_APPROVED, default=approved
            ): selector.BooleanSelector(),
            optional_text(): selector.TextSelector(
                selector.TextSelectorConfig(multiple=True)
            ),
            vol.Optional(
                CONF_OUTAGE_NUMERIC_UPS_ENABLED, default=numeric_ups_enabled
            ): selector.BooleanSelector(),
        }
    )


_OUTAGE_KINDS = (
    (CONF_OUTAGE_AREAS, KIND_AREA),
    (CONF_OUTAGE_DEVICES, KIND_DEVICE),
    (CONF_OUTAGE_ENTITIES, KIND_ENTITY),
)

_OUTAGE_ASSUMPTION_KEYS = tuple(OUTAGE_ASSUMPTION_RANGES)


def _outage_protected(stored: Any) -> list[str]:
    """Return the base categories plus every known stored extra, in order."""
    extras = stored if isinstance(stored, (list, tuple)) else ()
    known = (*OUTAGE_PROTECTED_BASE, *OUTAGE_PROTECTED_OPTIONAL)
    keep = set(OUTAGE_PROTECTED_BASE) | {e for e in extras if e in known}
    return [c for c in known if c in keep]


#: Helper form fields for the manual outage phase voltages; never stored.
_OUTAGE_PHASE_FIELDS: tuple[str, ...] = (
    "outage_phase_voltage_1",
    "outage_phase_voltage_2",
    "outage_phase_voltage_3",
)


def _stored_phase_suggestions(options: Mapping[str, Any]) -> dict[str, str]:
    """Return form field -> entity id from the stored phase-voltage mapping."""
    stored = options.get(CONF_OUTAGE_DETECT_PHASE_VOLTAGES)
    if not isinstance(stored, Mapping):
        return {}
    return {
        field: stored[f"phase_{i}"]
        for i, field in enumerate(_OUTAGE_PHASE_FIELDS, start=1)
        if isinstance(stored.get(f"phase_{i}"), str) and stored[f"phase_{i}"]
    }


def _outage_priorities_schema(
    policy: OutagePolicy,
    current: Callable[[str, Any], Any],
    phase_suggestions: Mapping[str, str] | None = None,
) -> vol.Schema:
    """Return the priorities form: balance profile, assumptions, protected."""

    def select(
        options: list[str],
        translation_key: str | None = None,
        multiple: bool = False,
    ) -> Any:
        extra = {"translation_key": translation_key} if translation_key else {}
        return selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=options,
                multiple=multiple,
                mode=selector.SelectSelectorMode.DROPDOWN,
                **extra,
            )
        )

    def number(key: str) -> Any:
        # No min/max here: an out-of-range value reaches the step, which
        # reports it as a field error instead of a generic schema failure.
        return selector.NumberSelector(
            selector.NumberSelectorConfig(
                step="any", mode=selector.NumberSelectorMode.BOX
            )
        )

    fields: dict[Any, Any] = {
        vol.Required(
            CONF_OUTAGE_BALANCE_PROFILE, default=policy.balance_profile
        ): select(
            list(OUTAGE_BALANCE_PROFILES), translation_key=CONF_OUTAGE_BALANCE_PROFILE
        ),
    }
    for key in _OUTAGE_ASSUMPTION_KEYS:
        fields[vol.Required(key, default=current(key, OUTAGE_DEFAULTS[key]))] = number(
            key
        )
    fields[
        vol.Required(
            CONF_OUTAGE_PROTECTED_EXTRA,
            default=_outage_protected(current(CONF_OUTAGE_PROTECTED_EXTRA, ())),
        )
    ] = select(
        [*OUTAGE_PROTECTED_BASE, *OUTAGE_PROTECTED_OPTIONAL],
        multiple=True,
        translation_key=CONF_OUTAGE_PROTECTED_EXTRA,
    )
    voltage = selector.EntitySelector(
        selector.EntitySelectorConfig(domain="sensor", device_class="voltage")
    )
    suggestions = phase_suggestions or {}
    for field in _OUTAGE_PHASE_FIELDS:
        if suggestions.get(field):
            fields[
                vol.Optional(field, description={"suggested_value": suggestions[field]})
            ] = voltage
        else:
            fields[vol.Optional(field)] = voltage
    return vol.Schema(fields)


def _emergency_schema(
    current: Callable[[str, Any], Any], home: tuple[float, float]
) -> vol.Schema:
    """Return the emergency-reserve form; targets are shown as percentages.

    Targets are stored as fractions (0..1), like the constants; the form shows
    and takes whole percentages, converted in the step.
    """

    def optional(key: str) -> vol.Optional:
        value = current(key, None)
        if value in (None, ""):
            return vol.Optional(key)
        return vol.Optional(key, description={"suggested_value": value})

    kw = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0, max=1000, step=0.1, mode=selector.NumberSelectorMode.BOX
        )
    )
    coordinate = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=-180, max=180, step="any", mode=selector.NumberSelectorMode.BOX
        )
    )
    fields: dict[Any, Any] = {
        vol.Required(
            CONF_EMERGENCY_RESERVE_ENABLED,
            default=current(
                CONF_EMERGENCY_RESERVE_ENABLED, DEFAULT_EMERGENCY_RESERVE_ENABLED
            ),
        ): selector.BooleanSelector(),
        optional(CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT): _RESERVE_OVERRIDE_SELECTOR,
        vol.Required(
            CONF_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET,
            default=bool(
                current(
                    CONF_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET,
                    DEFAULT_EMERGENCY_RESERVE_ALLOW_LOAD_BELOW_TARGET,
                )
            ),
        ): selector.BooleanSelector(),
        optional(CONF_EMERGENCY_CRITICAL_LOAD_KW): kw,
        vol.Required(
            CONF_EMERGENCY_LATITUDE,
            default=current(CONF_EMERGENCY_LATITUDE, home[0]),
        ): coordinate,
        vol.Required(
            CONF_EMERGENCY_LONGITUDE,
            default=current(CONF_EMERGENCY_LONGITUDE, home[1]),
        ): coordinate,
        optional(CONF_EMERGENCY_POSTCODE): selector.TextSelector(),
        vol.Required(
            CONF_EMERGENCY_DSO,
            default=current(CONF_EMERGENCY_DSO, DEFAULT_EMERGENCY_DSO),
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(EMERGENCY_DSO_CHOICES),
                mode=selector.SelectSelectorMode.DROPDOWN,
                translation_key="emergency_dso",
            )
        ),
        optional(CONF_EMERGENCY_KNMI_API_KEY): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
        optional(CONF_EMERGENCY_CALENDAR_ENTITY): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="calendar")
        ),
        vol.Optional(CONF_EMERGENCY_CLEAR_FIELDS): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[*_EMERGENCY_OPTIONAL_KEYS, *(k for k, _ in _OUTAGE_KINDS)],
                multiple=True,
                mode=selector.SelectSelectorMode.DROPDOWN,
                translation_key=CONF_EMERGENCY_CLEAR_FIELDS,
            )
        ),
    }
    percent = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=100,
            step=1,
            unit_of_measurement="%",
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    for key, default in zip(
        _EMERGENCY_TARGET_KEYS, _EMERGENCY_TARGET_DEFAULTS, strict=True
    ):
        fields[vol.Required(key, default=round(float(current(key, default)) * 100))] = (
            percent
        )
    month = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=1, max=12, step=1, mode=selector.NumberSelectorMode.BOX
        )
    )
    for key, month_default in _EMERGENCY_WINTER_MONTH_DEFAULTS.items():
        fields[
            vol.Required(
                key, default=_valid_month(current(key, month_default), month_default)
            )
        ] = month
    return vol.Schema(fields)


#: Source selections of each options page. Every flat key lives on one page only.
_GRID_SOURCE_KEYS: tuple[str, ...] = (
    CONF_HOUSE_LOAD_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_FRANK_ENTRY_ID,
)
#: Technical optional meters. They live on the Advanced page only; the stored
#: option keys are unchanged.
_ADVANCED_METER_KEYS: tuple[str, ...] = (
    CONF_DAILY_HOUSE_LOAD_ENTITY,
    CONF_GRID_IMPORT_ENERGY_ENTITY,
    CONF_GRID_EXPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_IMPORT_ENERGY_ENTITY,
    CONF_INVERTER_GRID_EXPORT_ENERGY_ENTITY,
    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
)
_SOLAR_SOURCE_KEYS: tuple[str, ...] = (
    CONF_HAS_PV,
    CONF_PV_POWER_ENTITY,
    CONF_USE_PV_FORECAST,
    CONF_SOLCAST_ENTRY_ID,
    CONF_SELECTED_SOLCAST_SITE_IDS,
)
_BATTERY_SOURCE_KEYS: tuple[str, ...] = (
    CONF_BATTERY_SOC_ENTITY,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
)

#: The options menu as a device-category skeleton: (category, profile category,
#: step ids). Menu items are step ids, so every older step id stays in its
#: category and keeps opening its own form; later issues move fields between
#: pages without touching this list. To add a page (for example the central
#: control mode page), append one tuple here at the wanted position and add its
#: ``menu_options`` label in en and nl. ``None`` means always offered.
OPTIONS_CATEGORIES: tuple[tuple[str, str | None, tuple[str, ...]], ...] = (
    ("battery", "battery", ("battery",)),
    ("grid", "grid", ("grid",)),
    ("solar", "solar", ("solar",)),
    ("ev", "ev", ("ev",)),
    ("boiler", "heating", ("boiler",)),
    ("airco", "heating", ("airco",)),
    ("climate_automation", None, ("climate_automation",)),
    ("supplier", None, ("supplier", "economics")),
    ("emergency_power", "outage", ("emergency", "outage_priorities")),
    ("control_mode", None, ("control_mode",)),
    ("preferences", None, ("preferences",)),
    ("advanced", None, ("advanced_menu",)),
)


_ALWAYS_SOURCE_PAGES = frozenset({"grid", "solar", "battery"})
#: Stored keys that show a category is in use, for the ones the profile may miss.
_STORED_EV_KEYS: tuple[str, ...] = (
    CONF_EV_POWER_ENTITY,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_SOC_ENTITY,
    CONF_EV_STATE_ENTITY,
)
_STORED_HEATING_KEYS: tuple[str, ...] = (
    CONF_AIRCO_DEVICE,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_BOILER_DEVICE,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
_STORED_OUTAGE_KEYS: tuple[str, ...] = (
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_POSTCODE,
    CONF_EMERGENCY_CALENDAR_ENTITY,
)


def _stored_categories(entry: Any) -> set[str]:
    """Return the categories whose sources are already stored in the entry."""

    def is_set(key: str) -> bool:
        value = entry.options.get(key, entry.data.get(key))
        return value not in (None, "", [], (), False)

    found: set[str] = set()
    if any(is_set(k) for k in (*_GRID_SOURCE_KEYS, *_ADVANCED_METER_KEYS)):
        found.add("grid")
    if any(is_set(k) for k in _SOLAR_SOURCE_KEYS):
        found.add("solar")
    if any(is_set(k) for k in _BATTERY_SOURCE_KEYS):
        found.add("battery")
    for category, keys in (
        ("ev", _STORED_EV_KEYS),
        ("heating", _STORED_HEATING_KEYS),
        ("outage", _STORED_OUTAGE_KEYS),
    ):
        if any(is_set(k) for k in keys):
            found.add(category)
    return found


def options_menu_steps(profile_categories: Iterable[str]) -> list[str]:
    """Return the menu step ids of the categories present in the profile."""
    present = set(profile_categories)
    return [
        step
        for _category, profile_category, steps in OPTIONS_CATEGORIES
        if profile_category is None or profile_category in present
        for step in steps
    ]


#: Optional text or entity fields of a room, cleared through ``clear_<key>``.
_ROOM_CLEARABLE: tuple[str, ...] = (
    "temperature_sensor",
    "internal_sensor",
    "presence_sensor",
    "energy_meter",
    "day_profile",
    "night_profile",
)
#: Rooms carry no per-field origin tags; the shared description slot stays empty.
_ROOM_PLACEHOLDERS: dict[str, str] = {"origins": ""}
_ROOM_TEMPERATURE_SELECTOR = _number_selector(
    minimum=10, maximum=30, step=0.5, unit="°C"
)


def _room_override_default(value: Any) -> float:
    """The stored override length when a number in range, else the default."""
    if isinstance(value, bool):
        return float(DEFAULT_ROOM_OVERRIDE_MINUTES)
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return float(DEFAULT_ROOM_OVERRIDE_MINUTES)
    if not 1.0 <= minutes <= MAX_ROOM_OVERRIDE_MINUTES:
        return float(DEFAULT_ROOM_OVERRIDE_MINUTES)
    return minutes


def _room_settings_schema(stored: Any) -> vol.Schema:
    """The rooms-wide settings: how long a manual change blocks a room."""
    return vol.Schema(
        {
            vol.Required(
                CONF_ROOM_OVERRIDE_MINUTES, default=_room_override_default(stored)
            ): _number_selector(
                minimum=1.0,
                maximum=float(MAX_ROOM_OVERRIDE_MINUTES),
                step=1,
                unit="min",
            )
        }
    )


def _room_select(key: str, options: Sequence[str]) -> selector.SelectSelector:
    """Return a dropdown whose option labels come from the translations."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=list(options),
            mode=selector.SelectSelectorMode.DROPDOWN,
            translation_key=key,
        )
    )


def _room_entity(*domains: str) -> selector.EntitySelector:
    """Return an entity picker limited to ``domains``."""
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=list(domains)))


def _stored_rooms(options: Mapping[str, Any]) -> list[Any]:
    """Return the stored ``rooms`` list (empty when absent or not a list)."""
    raw = options.get(CONF_ROOMS)
    return list(raw) if isinstance(raw, (list, tuple)) else []


def _room_ids(rooms: Sequence[Any]) -> list[str | None]:
    """Return the id the reader gives each stored entry (``None``: unusable)."""
    used: set[str] = set()
    ids: list[str | None] = []
    for raw in rooms:
        room = validate_room(raw, used)
        ids.append(room.id if room is not None else None)
    return ids


def _room_pick_schema(rooms: Sequence[Any]) -> vol.Schema:
    """Return the schema that picks one stored room."""
    choices = []
    for raw, room_id in zip(rooms, _room_ids(rooms), strict=True):
        if room_id is not None:
            label = str(raw.get("name") or raw.get("airco_entity") or room_id)
            choices.append(selector.SelectOptionDict(value=room_id, label=label))
    return vol.Schema(
        {
            vol.Required("room"): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=choices, mode=selector.SelectSelectorMode.DROPDOWN
                )
            )
        }
    )


def _room_schema(stored: Mapping[str, Any] | None, *, edit: bool) -> vol.Schema:
    """Return the room form; ``stored`` fills the suggestions of an edit.

    Optional text and entity fields only get a suggested value when the stored
    one is a non-empty string, never ``vol.UNDEFINED`` or ``None``.
    """
    stored = stored or {}
    room = validate_room(stored)

    def suggest(key: str) -> dict[str, Any] | None:
        value = stored.get(key)
        if isinstance(value, str) and value.strip():
            return {"suggested_value": value.strip()}
        return None

    comfort = room.comfort_temperature_c if room else DEFAULT_ROOM_COMFORT_C
    away = room.away_temperature_c if room else DEFAULT_ROOM_AWAY_C
    schema = vol.Schema(
        {
            vol.Required("name", description=suggest("name")): selector.TextSelector(),
            vol.Required("airco_entity", description=suggest("airco_entity")): (
                _room_entity("climate")
            ),
            vol.Optional(
                "temperature_sensor", description=suggest("temperature_sensor")
            ): _room_entity("sensor"),
            vol.Optional(
                "internal_sensor", description=suggest("internal_sensor")
            ): _room_entity("sensor"),
            vol.Optional(
                "presence_sensor", description=suggest("presence_sensor")
            ): _room_entity("binary_sensor", "sensor", "person"),
            vol.Optional(
                "energy_meter", description=suggest("energy_meter")
            ): _room_entity("sensor"),
            vol.Optional(
                "comfort_temperature_c", default=comfort
            ): _ROOM_TEMPERATURE_SELECTOR,
            vol.Optional("away_temperature_c", default=away): (
                _ROOM_TEMPERATURE_SELECTOR
            ),
            vol.Optional(
                "day_profile", description=suggest("day_profile")
            ): selector.TextSelector(),
            vol.Optional(
                "night_profile", description=suggest("night_profile")
            ): selector.TextSelector(),
            vol.Optional(
                "mode", default=room.mode if room else DEFAULT_ROOM_MODE
            ): _room_select("room_mode", ROOM_MODES),
            vol.Optional(
                "stage", default=room.stage if room else DEFAULT_ROOM_STAGE
            ): _room_select("room_stage", ROOM_STAGES),
        }
    )
    return add_clear_fields(schema, _ROOM_CLEARABLE) if edit else schema


def _room_entry(
    user_input: Mapping[str, Any], previous: Mapping[str, Any] | None, room_id: str
) -> dict[str, Any]:
    """Return the stored dict of a room: ``previous`` updated by the form.

    An absent optional field keeps its stored value; it is dropped through its
    ``clear_<key>`` checkbox or a submitted empty string.
    """
    room = dict(previous or {})
    for key in ("name", "airco_entity", "mode", "stage"):
        if isinstance(user_input.get(key), str):
            room[key] = user_input[key].strip()
    for key in ("comfort_temperature_c", "away_temperature_c"):
        if user_input.get(key) is not None:
            room[key] = float(user_input[key])
    for key in _ROOM_CLEARABLE:
        value = user_input.get(key)
        if user_input.get(clear_field_name(key)) or (
            isinstance(value, str) and not value.strip()
        ):
            room.pop(key, None)
        elif isinstance(value, str):
            room[key] = value.strip()
    room["id"] = room_id
    return room


def _new_room_id(name: str, existing: Sequence[Any]) -> str:
    """Return a unique id for a new room, derived from its name."""
    used = {i for i in _room_ids(existing) if i}
    base = validate_room({"name": name, "airco_entity": "x"}, set())
    room_id = base.id if base else "room"
    candidate, n = room_id, 2
    while candidate in used:
        candidate, n = f"{room_id}_{n}", n + 1
    return candidate


class AlphaEmsOptionsFlow(OptionsFlow):
    """Lets every selection be changed without re-adding the entry.

    Category pages behind a menu rather than one long form. The source selections,
    the battery-planning figures, the control settings and the economic settings
    are edited on different occasions and by different reasoning -- "which
    sensor", "what hardware", "how to behave", "what is worth trading" -- and
    appending eight more fields to a form that already had thirteen would have
    buried them at the bottom.

    The stored keys stay **flat**. Collapsible sections were the other candidate
    and would have delivered nested values, which the effective-configuration
    rule, the unknown-key preservation rule and the cleared-optional rule all
    read flat. A second step costs one extra click and changes no storage.
    """

    _origin_labels: dict[str, str] | None = None
    _shown_defaults: ClassVar[dict[str, Any]] = {}

    async def _async_load_origin_labels(self) -> None:
        """Read the four origin labels in the user's language (en as fallback)."""
        labels: dict[str, str] = {}
        head = "component." + DOMAIN + ".selector.value_origin.options."
        for language in ("en", self.hass.config.language):
            try:
                loaded = await async_get_translations(
                    self.hass, language, "selector", [DOMAIN]
                )
            except Exception:  # labels are display text only
                continue
            for name, value in loaded.items():
                if name.startswith(head):
                    labels[name[len(head) :]] = value
        self._origin_labels = labels

    def _origin_placeholder(self, data_schema: Any) -> str:
        """Return the compact origin text of the fields on a page."""
        options = self.config_entry.options
        learned: dict[str, Any] = {}
        efficiency = getattr(
            getattr(
                getattr(self.config_entry, "runtime_data", None),
                "learned_battery",
                None,
            ),
            "round_trip",
            None,
        )
        if isinstance(efficiency, (int, float)) and not isinstance(efficiency, bool):
            learned["battery_efficiency_override"] = efficiency
        origins: dict[str, Origin | None] = {}
        for marker in getattr(data_schema, "schema", {}):
            key = str(marker)
            origin = origin_for(key, options, self.config_entry.data, None, learned)
            description = getattr(marker, "description", None)
            if (
                origin is None
                and isinstance(description, Mapping)
                and description.get("suggested_value") not in (None, "", [])
            ):
                origin = Origin.AUTO  # discovered, not saved yet
            if origin is not None:
                origins[key] = origin
        return origins_text(origins, self._origin_labels)

    def async_show_form(self, **kwargs: Any) -> ConfigFlowResult:
        """Add the ``origins`` placeholder to every page that has fields."""
        schema = kwargs.get("data_schema")
        if schema is not None and getattr(schema, "schema", None):
            self._shown_defaults = {}
            for marker in schema.schema:
                default = getattr(marker, "default", vol.UNDEFINED)
                if default is not vol.UNDEFINED and callable(default):
                    self._shown_defaults[str(marker)] = default()
            placeholders = dict(kwargs.get("description_placeholders") or {})
            placeholders.setdefault("origins", self._origin_placeholder(schema))
            kwargs["description_placeholders"] = placeholders
        return super().async_show_form(**kwargs)

    def async_create_entry(self, **kwargs: Any) -> ConfigFlowResult:
        """Record ``user`` as the origin of every value the save changed."""
        data = kwargs.get("data")
        if isinstance(data, Mapping):
            kwargs["data"] = record_user_origins(
                self.config_entry.options, data, self._shown_defaults
            )
            self._record_confirmation_change(kwargs["data"])
        return super().async_create_entry(**kwargs)

    def _record_confirmation_change(self, data: Mapping[str, Any]) -> None:
        """Stamp ``last_applied`` when the saved options changed a confirmation.

        Runs only when the flow finishes, so a cancelled draft writes nothing.
        """
        new = data.get(CONF_USER_TERMS)
        if new == self.config_entry.options.get(CONF_USER_TERMS):
            return
        if not has_confirmation(new):
            return
        self.hass.async_create_task(
            async_record_user_confirmation(
                self.hass,
                self.config_entry.entry_id,
                data.get(CONF_SUPPLIER_ID) or "",
                data.get(CONF_CONTRACT_ID) or "",
            )
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the profile's and stored categories; the source pages always.

        Grid, solar and battery select the sources, so a failed or narrow
        discovery must never hide them.
        """
        await self._async_load_origin_labels()
        try:
            discovered = _categories_of(get_profile(self.hass), set())
        except Exception:  # discovery must not block the menu
            _LOGGER.debug("Discovery failed; offering the source pages anyway")
            discovered = set()
        categories = (
            discovered | _stored_categories(self.config_entry) | _ALWAYS_SOURCE_PAGES
        )
        return self.async_show_menu(
            step_id="init", menu_options=options_menu_steps(categories)
        )

    async def async_step_advanced_menu(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the technical pages: the one home of every advanced field."""
        return self.async_show_menu(
            step_id="advanced_menu", menu_options=list(ADVANCED_MENU_STEPS)
        )

    async def async_step_dashboard_rebuild(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Regenerate the Alpha EMS dashboard after a confirmation.

        The live dashboard is backed up first. Options are never changed.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get("confirm", False):
                return await self.async_step_advanced_menu()
            runtime = getattr(self.config_entry, "runtime_data", None)
            if runtime is None or not runtime.config.auto_dashboard:
                errors["base"] = "auto_dashboard_off"
            elif await async_rebuild_dashboard(self.hass, self.config_entry):
                return self.async_create_entry(data=dict(self.config_entry.options))
            else:
                errors["base"] = "rebuild_failed"
        return self.async_show_form(
            step_id="dashboard_rebuild",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            errors=errors,
        )

    async def async_step_control_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the control mode, the permits and the airco device list.

        Only options are written, merged into the stored ones, so a key that is
        not on this page (outage automatic control included) is never changed.
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        schema = _control_mode_schema(current)
        schema = add_clear_fields(schema, _page_clearable(schema))
        if user_input is not None:
            return self._save_merged(user_input, schema)
        return self.async_show_form(
            step_id="control_mode",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
        )

    async def async_step_climate_automation(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the central climate switch and the rooms in automatic control.

        The values are the options ``climate_central_on`` and
        ``climate_excluded_rooms``. Saving writes them, updates the running
        coordinator in place, persists the room control store and refreshes the
        switches. It never changes the control mode or a permit.
        """
        runtime = getattr(self.config_entry, "runtime_data", None)
        rooms = read_rooms(self.config_entry.options)
        state = runtime.room_block_state if runtime is not None else RoomBlockState()
        labels = {room.id: room_label(self.hass, room) for room in rooms}
        auto_default = [
            rid
            for rid in labels
            if (block := state.rooms.get(rid)) is None or block.auto_included
        ]
        schema = vol.Schema(
            {
                vol.Required("central_on", default=state.central_on): bool,
                vol.Optional("auto_rooms", default=auto_default): (
                    selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value=rid, label=label)
                                for rid, label in labels.items()
                            ],
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                ),
            }
        )
        if user_input is not None:
            chosen = set(user_input.get("auto_rooms", auto_default))
            central_on = bool(user_input["central_on"])
            new_state = set_central(state, central_on)
            for rid in labels:
                new_state = set_auto_included(new_state, rid, rid in chosen)
            if runtime is not None:
                runtime.room_block_state = new_state
                store = runtime.room_control_store
                if store is not None:
                    await store.async_save(new_state)
                runtime.async_update_listeners()
            return self.async_create_entry(
                title="",
                data={
                    **self.config_entry.options,
                    CONF_CLIMATE_CENTRAL_ON: central_on,
                    CONF_CLIMATE_EXCLUDED_ROOMS: excluded_room_ids(new_state, labels),
                },
            )
        return self.async_show_form(
            step_id="climate_automation",
            data_schema=schema,
            description_placeholders=_ROOM_PLACEHOLDERS,
        )

    async def async_step_control_targets(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the devices the EMS writes to, pre-filled from discovery.

        Stored values win; a discovered device is only suggested for a key that
        was never stored. The keys are the ones the device pages used before.
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        ev_hints = await self._ev_read_suggestions()
        schema = vol.Schema(
            {
                **_page_schema(
                    _ev_schema(current, ev_hints),
                    tuple(k for k in _CONTROL_TARGET_KEYS if k != CONF_AIRCO_DEVICE),
                ).schema,
                **_page_schema(_control_schema(current), (CONF_AIRCO_DEVICE,)).schema,
            }
        )
        schema = add_clear_fields(schema, _page_clearable(schema))
        if user_input is not None:
            return self._save_merged(user_input, schema)
        suggested = await self._control_target_suggestions()
        return self.async_show_form(
            step_id="control_targets",
            data_schema=self.add_suggested_values_to_schema(
                schema, {**suggested, **self._stored_targets()}
            ),
        )

    def _stored_targets(self) -> dict[str, Any]:
        """Return the stored write targets (a stored value beats a suggestion)."""
        entry = self.config_entry
        merged = {**entry.data, **entry.options}
        return {
            key: merged[key]
            for key in _CONTROL_TARGET_KEYS
            if merged.get(key) is not None
        }

    async def _control_target_suggestions(self) -> dict[str, str]:
        """Return discovered devices for write targets never stored; {} on failure."""
        entry = self.config_entry
        try:
            from homeassistant.helpers import entity_registry as er

            from .ems.discovery.classify import run_classifiers
            from .ems.discovery.reader import async_read_snapshot
            from .option_suggestions import (
                SUGGEST_AIRCO_ENTITY,
                SUGGEST_BOILER_ENTITY,
                suggest_thermal_sources,
            )

            profile = run_classifiers(await async_read_snapshot(self.hass))
            thermal = suggest_thermal_sources(profile)
            charger = next(
                (
                    c.power_entity
                    for c in (profile.chargers or ())
                    if getattr(c, "power_entity", None)
                ),
                None,
            )
            entities = {
                CONF_AIRCO_DEVICE: thermal.get(SUGGEST_AIRCO_ENTITY),
                CONF_BOILER_DEVICE: thermal.get(SUGGEST_BOILER_ENTITY),
                CONF_EV_CHARGER_DEVICE: charger,
            }
            registry = er.async_get(self.hass)
            found: dict[str, str] = {}
            for key, entity_id in entities.items():
                if not entity_id or key in entry.options or key in entry.data:
                    continue
                item = registry.async_get(entity_id)
                if item is not None and item.device_id:
                    found[key] = item.device_id
            return found
        except Exception:  # discovery must never break the form
            _LOGGER.warning("Control target discovery failed; offering none")
            return {}

    async def async_step_control(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the advanced control settings.

        Command consents, margins and the inverter schedule. The airco, boiler
        and weather fields moved to the heating page and the steering choice to
        the preferences page; each field is on exactly one page.
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        schema = vol.Schema(
            {
                **_page_schema(
                    _control_schema(current),
                    (*_HEATING_KEYS, *_PREFERENCE_KEYS, *_CONTROL_TARGET_KEYS),
                    exclude=True,
                ).schema,
                # The older per-device flags, hidden here now that the consent
                # page carries one permit per device.
                **_page_schema(
                    _control_schema(current), (CONF_AIRCO_CONTROL_ENABLED,)
                ).schema,
                **_page_schema(
                    _ev_schema(current, {}),
                    (CONF_EV_CONTROL_ENABLED,),
                ).schema,
            }
        )
        schema = add_clear_fields(schema, _page_clearable(schema))
        if user_input is not None:
            return self._save_merged(user_input, schema)
        return self.async_show_form(
            step_id="control",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
        )

    async def async_step_advanced(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what the EMS learned (read-only) and the overrides of it.

        The learned figures reach the form as description placeholders, never as
        fields. An emptied override is stored as an explicit ``None`` so it
        shadows the original entry data (cleared-optional rule).
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        schema = vol.Schema(
            {
                **_learned_override_schema(current).schema,
                **_optional_fields(
                    _page_schema(_economics_schema(current), _ADVANCED_MOVED_KEYS),
                    _sane_numeric(current),
                ).schema,
            }
        )
        hints = await self._grid_energy_suggestions()
        meters = vol.Schema(
            {
                vol.Optional(
                    key,
                    description={"suggested_value": current(key) or hints.get(key)},
                ): _ENERGY_SELECTOR
                for key in _ADVANCED_METER_KEYS
            }
        )
        probe = vol.Schema(
            {
                vol.Optional(
                    CONF_PROBE_HUB,
                    default=current(CONF_PROBE_HUB, DEFAULT_PROBE_HUB) or "",
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_PROBE_UNIT,
                    default=int(current(CONF_PROBE_UNIT, DEFAULT_PROBE_UNIT) or 1),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=247,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_PROBE_INTERVAL,
                    default=_clamped_probe_interval(current(CONF_PROBE_INTERVAL)),
                ): vol.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=PROBE_INTERVAL_MIN,
                            max=PROBE_INTERVAL_MAX,
                            step=1,
                            unit_of_measurement="s",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Coerce(float),
                    vol.Range(min=PROBE_INTERVAL_MIN, max=PROBE_INTERVAL_MAX),
                ),
                vol.Optional(
                    CONF_MANAGED_BACKUP_RESERVE,
                    default=bool(
                        current(
                            CONF_MANAGED_BACKUP_RESERVE,
                            DEFAULT_MANAGED_BACKUP_RESERVE,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_INVERTER_GUARDS_RESERVE,
                    default=bool(
                        current(
                            CONF_INVERTER_GUARDS_RESERVE,
                            DEFAULT_INVERTER_GUARDS_RESERVE,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_HOLD_VALUE_WORTHY,
                    default=bool(
                        current(CONF_HOLD_VALUE_WORTHY, DEFAULT_HOLD_VALUE_WORTHY)
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_HOLD_VALUE_CUMULATIVE,
                    default=bool(
                        current(
                            CONF_HOLD_VALUE_CUMULATIVE, DEFAULT_HOLD_VALUE_CUMULATIVE
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_TERMINAL_OUTLOOK_NET_LOAD,
                    default=bool(
                        current(
                            CONF_TERMINAL_OUTLOOK_NET_LOAD,
                            DEFAULT_TERMINAL_OUTLOOK_NET_LOAD,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_TERMINAL_DAYTYPE_SHADOW,
                    default=bool(
                        current(
                            CONF_TERMINAL_DAYTYPE_SHADOW,
                            DEFAULT_TERMINAL_DAYTYPE_SHADOW,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_ESTIMATED_PRICE_CAP,
                    default=bool(
                        current(
                            CONF_ESTIMATED_PRICE_CAP,
                            DEFAULT_ESTIMATED_PRICE_CAP,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_TOLERATE_ROLE_GAPS,
                    default=bool(
                        current(CONF_TOLERATE_ROLE_GAPS, DEFAULT_TOLERATE_ROLE_GAPS)
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_FINANCIAL_HOLD_HYSTERESIS,
                    default=bool(
                        current(
                            CONF_FINANCIAL_HOLD_HYSTERESIS,
                            DEFAULT_FINANCIAL_HOLD_HYSTERESIS,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_GRID_MARGIN_SINGLE_COUNT,
                    default=bool(
                        current(
                            CONF_GRID_MARGIN_SINGLE_COUNT,
                            DEFAULT_GRID_MARGIN_SINGLE_COUNT,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_PV_CHARGE_SURPLUS_ONLY,
                    default=bool(
                        current(
                            CONF_PV_CHARGE_SURPLUS_ONLY,
                            DEFAULT_PV_CHARGE_SURPLUS_ONLY,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE,
                    default=bool(
                        current(
                            CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE,
                            DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE,
                    default=bool(
                        current(
                            CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE,
                            DEFAULT_RESERVE_SLOT_REQUIRES_GRID_CHARGE,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_HOLIDAY_PERIOD_DAY_TYPE,
                    default=bool(
                        current(
                            CONF_HOLIDAY_PERIOD_DAY_TYPE,
                            DEFAULT_HOLIDAY_PERIOD_DAY_TYPE,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_EXPORT_CAMPAIGN_MIN_KWH,
                    default=export_campaign_min(
                        current(
                            CONF_EXPORT_CAMPAIGN_MIN_KWH,
                            DEFAULT_EXPORT_CAMPAIGN_MIN_KWH,
                        )
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=0,
                        max=100,
                        step=0.01,
                        unit_of_measurement="kWh",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_WRITE_BUDGET_CONSTRAINT,
                    default=bool(
                        current(
                            CONF_WRITE_BUDGET_CONSTRAINT,
                            DEFAULT_WRITE_BUDGET_CONSTRAINT,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
                    default=bool(
                        current(
                            CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
                            DEFAULT_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_QUARTER_HANDOVER_CONTINUES,
                    default=bool(
                        current(
                            CONF_QUARTER_HANDOVER_CONTINUES,
                            DEFAULT_QUARTER_HANDOVER_CONTINUES,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_PLANNED_ACTION_FOLLOWS_MODEL,
                    default=current(
                        CONF_PLANNED_ACTION_FOLLOWS_MODEL,
                        DEFAULT_PLANNED_ACTION_FOLLOWS_MODEL,
                    )
                    is True,
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_QUARTER_START_SAME_TICK,
                    default=bool(
                        current(
                            CONF_QUARTER_START_SAME_TICK,
                            DEFAULT_QUARTER_START_SAME_TICK,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_SERIALIZE_CONTROL_WRITES,
                    default=bool(
                        current(
                            CONF_SERIALIZE_CONTROL_WRITES,
                            DEFAULT_SERIALIZE_CONTROL_WRITES,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_BOILER_DRAW_LP_CONSISTENT,
                    default=bool(
                        current(
                            CONF_BOILER_DRAW_LP_CONSISTENT,
                            DEFAULT_BOILER_DRAW_LP_CONSISTENT,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_EVENING_HOLD_PROBE,
                    default=bool(
                        current(CONF_EVENING_HOLD_PROBE, DEFAULT_EVENING_HOLD_PROBE)
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_PLANNER_VARIANT_SHADOW,
                    default=bool(
                        current(
                            CONF_PLANNER_VARIANT_SHADOW, DEFAULT_PLANNER_VARIANT_SHADOW
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_REGRET_GAP_TOLERANT_ISSUED,
                    default=bool(
                        current(
                            CONF_REGRET_GAP_TOLERANT_ISSUED,
                            DEFAULT_REGRET_GAP_TOLERANT_ISSUED,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_REGRET_ISSUED_MIN_COVERAGE,
                    default=clamp_regret_min_coverage(
                        current(CONF_REGRET_ISSUED_MIN_COVERAGE)
                    ),
                ): vol.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=REGRET_ISSUED_MIN_COVERAGE_MIN,
                            max=REGRET_ISSUED_MIN_COVERAGE_MAX,
                            step=0.01,
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Coerce(float),
                    vol.Range(
                        min=REGRET_ISSUED_MIN_COVERAGE_MIN,
                        max=REGRET_ISSUED_MIN_COVERAGE_MAX,
                    ),
                ),
                vol.Optional(
                    CONF_LEARNED_BASE_SUBTRACT_AIRCO,
                    default=bool(
                        current(
                            CONF_LEARNED_BASE_SUBTRACT_AIRCO,
                            DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
                    default=bool(
                        current(
                            CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
                            DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
                        )
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_LEARNING_SKIP_EXTERNAL,
                    default=bool(
                        current(
                            CONF_LEARNING_SKIP_EXTERNAL,
                            DEFAULT_LEARNING_SKIP_EXTERNAL,
                        )
                    ),
                ): selector.BooleanSelector(),
            }
        )
        schema = vol.Schema({**schema.schema, **meters.schema, **probe.schema})
        clearable = (*_ADVANCED_METER_KEYS, *_LEARNED_OVERRIDE_KEYS)
        schema = add_clear_fields(schema, clearable)
        errors: dict[str, str] = {}
        if user_input is not None:
            if CONF_OWN_PRICE_SOURCE_ORDER in user_input:
                errors = _validate_price_source_order(user_input)
            if not errors:
                errors = _validate_netting_period(user_input, current)
            if not errors:
                errors = _validate_netting_baseline(
                    user_input, current, dt_util.now().date()
                )
            daily = user_input.get(CONF_DAILY_HOUSE_LOAD_ENTITY)
            if daily and not errors:
                error = validate_energy_entity(self.hass, daily)
                if error:
                    errors[CONF_DAILY_HOUSE_LOAD_ENTITY] = error
            if not errors:
                submitted = dict(user_input)
                if CONF_ENTSOE_TOKEN in submitted:
                    # An empty token clears it; REDACTED never overwrites it.
                    submitted[CONF_ENTSOE_TOKEN] = str(
                        submitted[CONF_ENTSOE_TOKEN] or ""
                    ).strip()
                # Absent keeps the stored value. An override or meter is
                # cleared to an explicit None (shadowing the entry data) only
                # through its clear checkbox.
                merged = self._merge_page(
                    submitted, schema, clearable, none_on_clear=clearable
                )
                if CONF_OWN_PRICE_SOURCE_ORDER in user_input:
                    merged[CONF_OWN_PRICE_SOURCE_ORDER] = list(
                        user_input[CONF_OWN_PRICE_SOURCE_ORDER]
                    )
                if CONF_PROBE_HUB in user_input:
                    merged[CONF_PROBE_HUB] = str(
                        user_input[CONF_PROBE_HUB] or ""
                    ).strip()
                if CONF_PROBE_UNIT in user_input:
                    merged[CONF_PROBE_UNIT] = int(user_input[CONF_PROBE_UNIT])
                if CONF_PROBE_INTERVAL in user_input:
                    merged[CONF_PROBE_INTERVAL] = int(user_input[CONF_PROBE_INTERVAL])
                if CONF_MANAGED_BACKUP_RESERVE in user_input:
                    merged[CONF_MANAGED_BACKUP_RESERVE] = bool(
                        user_input[CONF_MANAGED_BACKUP_RESERVE]
                    )
                if CONF_INVERTER_GUARDS_RESERVE in user_input:
                    merged[CONF_INVERTER_GUARDS_RESERVE] = bool(
                        user_input[CONF_INVERTER_GUARDS_RESERVE]
                    )
                if CONF_HOLD_VALUE_WORTHY in user_input:
                    merged[CONF_HOLD_VALUE_WORTHY] = bool(
                        user_input[CONF_HOLD_VALUE_WORTHY]
                    )
                if CONF_HOLD_VALUE_CUMULATIVE in user_input:
                    merged[CONF_HOLD_VALUE_CUMULATIVE] = bool(
                        user_input[CONF_HOLD_VALUE_CUMULATIVE]
                    )
                if CONF_TERMINAL_OUTLOOK_NET_LOAD in user_input:
                    merged[CONF_TERMINAL_OUTLOOK_NET_LOAD] = bool(
                        user_input[CONF_TERMINAL_OUTLOOK_NET_LOAD]
                    )
                if CONF_TERMINAL_DAYTYPE_SHADOW in user_input:
                    merged[CONF_TERMINAL_DAYTYPE_SHADOW] = bool(
                        user_input[CONF_TERMINAL_DAYTYPE_SHADOW]
                    )
                if CONF_ESTIMATED_PRICE_CAP in user_input:
                    merged[CONF_ESTIMATED_PRICE_CAP] = bool(
                        user_input[CONF_ESTIMATED_PRICE_CAP]
                    )
                if CONF_TOLERATE_ROLE_GAPS in user_input:
                    merged[CONF_TOLERATE_ROLE_GAPS] = bool(
                        user_input[CONF_TOLERATE_ROLE_GAPS]
                    )
                if CONF_FINANCIAL_HOLD_HYSTERESIS in user_input:
                    merged[CONF_FINANCIAL_HOLD_HYSTERESIS] = bool(
                        user_input[CONF_FINANCIAL_HOLD_HYSTERESIS]
                    )
                if CONF_GRID_MARGIN_SINGLE_COUNT in user_input:
                    merged[CONF_GRID_MARGIN_SINGLE_COUNT] = bool(
                        user_input[CONF_GRID_MARGIN_SINGLE_COUNT]
                    )
                if CONF_PV_CHARGE_SURPLUS_ONLY in user_input:
                    merged[CONF_PV_CHARGE_SURPLUS_ONLY] = bool(
                        user_input[CONF_PV_CHARGE_SURPLUS_ONLY]
                    )
                if CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE in user_input:
                    merged[CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE] = bool(
                        user_input[CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE]
                    )
                if CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE in user_input:
                    merged[CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE] = bool(
                        user_input[CONF_RESERVE_SLOT_REQUIRES_GRID_CHARGE]
                    )
                if CONF_HOLIDAY_PERIOD_DAY_TYPE in user_input:
                    merged[CONF_HOLIDAY_PERIOD_DAY_TYPE] = bool(
                        user_input[CONF_HOLIDAY_PERIOD_DAY_TYPE]
                    )
                if CONF_EXPORT_CAMPAIGN_MIN_KWH in user_input:
                    merged[CONF_EXPORT_CAMPAIGN_MIN_KWH] = export_campaign_min(
                        user_input[CONF_EXPORT_CAMPAIGN_MIN_KWH]
                    )
                if CONF_WRITE_BUDGET_CONSTRAINT in user_input:
                    merged[CONF_WRITE_BUDGET_CONSTRAINT] = bool(
                        user_input[CONF_WRITE_BUDGET_CONSTRAINT]
                    )
                if CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER in user_input:
                    merged[CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER] = bool(
                        user_input[CONF_PLANNER_CAP_ROWS_ON_ACHIEVABLE_POWER]
                    )
                if CONF_QUARTER_HANDOVER_CONTINUES in user_input:
                    merged[CONF_QUARTER_HANDOVER_CONTINUES] = bool(
                        user_input[CONF_QUARTER_HANDOVER_CONTINUES]
                    )
                if CONF_PLANNED_ACTION_FOLLOWS_MODEL in user_input:
                    merged[CONF_PLANNED_ACTION_FOLLOWS_MODEL] = bool(
                        user_input[CONF_PLANNED_ACTION_FOLLOWS_MODEL]
                    )
                if CONF_QUARTER_START_SAME_TICK in user_input:
                    merged[CONF_QUARTER_START_SAME_TICK] = bool(
                        user_input[CONF_QUARTER_START_SAME_TICK]
                    )
                if CONF_SERIALIZE_CONTROL_WRITES in user_input:
                    merged[CONF_SERIALIZE_CONTROL_WRITES] = bool(
                        user_input[CONF_SERIALIZE_CONTROL_WRITES]
                    )
                if CONF_BOILER_DRAW_LP_CONSISTENT in user_input:
                    merged[CONF_BOILER_DRAW_LP_CONSISTENT] = bool(
                        user_input[CONF_BOILER_DRAW_LP_CONSISTENT]
                    )
                if CONF_EVENING_HOLD_PROBE in user_input:
                    merged[CONF_EVENING_HOLD_PROBE] = bool(
                        user_input[CONF_EVENING_HOLD_PROBE]
                    )
                if CONF_PLANNER_VARIANT_SHADOW in user_input:
                    merged[CONF_PLANNER_VARIANT_SHADOW] = bool(
                        user_input[CONF_PLANNER_VARIANT_SHADOW]
                    )
                if CONF_REGRET_GAP_TOLERANT_ISSUED in user_input:
                    merged[CONF_REGRET_GAP_TOLERANT_ISSUED] = bool(
                        user_input[CONF_REGRET_GAP_TOLERANT_ISSUED]
                    )
                if CONF_REGRET_ISSUED_MIN_COVERAGE in user_input:
                    merged[CONF_REGRET_ISSUED_MIN_COVERAGE] = clamp_regret_min_coverage(
                        user_input[CONF_REGRET_ISSUED_MIN_COVERAGE]
                    )
                if CONF_LEARNED_BASE_SUBTRACT_AIRCO in user_input:
                    merged[CONF_LEARNED_BASE_SUBTRACT_AIRCO] = bool(
                        user_input[CONF_LEARNED_BASE_SUBTRACT_AIRCO]
                    )
                if CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS in user_input:
                    merged[CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS] = bool(
                        user_input[CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS]
                    )
                if CONF_LEARNING_SKIP_EXTERNAL in user_input:
                    merged[CONF_LEARNING_SKIP_EXTERNAL] = bool(
                        user_input[CONF_LEARNING_SKIP_EXTERNAL]
                    )
                if CONF_PRICE_RETENTION_DAYS in user_input:
                    merged[CONF_PRICE_RETENTION_DAYS] = int(
                        user_input[CONF_PRICE_RETENTION_DAYS]
                    )
                return self.async_create_entry(title="", data=merged)
        return self.async_show_form(
            step_id="advanced",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders=self._learned_placeholders(),
        )

    def _learned_placeholders(self) -> dict[str, str]:
        """Return the learned battery efficiency as display text (never input)."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        learned = getattr(coordinator, "learned_battery", None)
        round_trip = getattr(learned, "round_trip", None)
        if (
            not isinstance(round_trip, (int, float))
            or isinstance(round_trip, bool)
            or not math.isfinite(round_trip)
        ):
            return {"learned_efficiency": "not learned yet"}
        text = f"{round_trip * 100:.1f} %"
        confidence = getattr(learned, "confidence", None)
        score = (
            confidence.get("round_trip") if isinstance(confidence, Mapping) else None
        )
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            text += f" (confidence {score:.0%})"
        return {"learned_efficiency": text}

    async def async_step_heating(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Open the boiler page (the old shared heating step id)."""
        return await self.async_step_boiler(user_input)

    async def async_step_boiler(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the boiler page: planning inputs and temperatures."""
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        schema = vol.Schema(
            {
                **_page_schema(_control_schema(current), _BOILER_PAGE_KEYS).schema,
                **_preferences_schema({"heating"}, current).schema,
            }
        )
        schema = add_clear_fields(schema, _page_clearable(schema))
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_preferences({"heating"}, user_input)
            if not errors:
                merged = self._merge_saved_page(user_input, schema)
                for code in validate_boiler_sources(merged, self.hass):
                    errors.setdefault(
                        CONF_BOILER_ENERGY_ENTITY
                        if code == ERR_ENERGY_OTHER_ROLE
                        else CONF_BOILER_POWER_ENTITY,
                        code,
                    )
            if not errors:
                return self.async_create_entry(title="", data=merged)
        return self.async_show_form(
            step_id="boiler",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_airco(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the airco page: planning inputs and weather."""
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        schema = _page_schema(_control_schema(current), _AIRCO_PAGE_KEYS)
        schema = add_clear_fields(schema, _page_clearable(schema))
        errors: dict[str, str] = {}
        if user_input is not None:
            heat = user_input.get(CONF_AIRCO_HEAT_BELOW_C, DEFAULT_AIRCO_HEAT_BELOW_C)
            cool = user_input.get(CONF_AIRCO_COOL_ABOVE_C, DEFAULT_AIRCO_COOL_ABOVE_C)
            if cool < heat:
                errors[CONF_AIRCO_COOL_ABOVE_C] = "airco_cool_below_heat"
            else:
                return self._save_merged(user_input, schema)
        return self.async_show_form(
            step_id="airco",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    def _save_rooms(self, rooms: list[Any]) -> ConfigFlowResult:
        """Save the whole ``rooms`` list; every other option stays as stored."""
        return self.async_create_entry(
            title="", data={**self.config_entry.options, CONF_ROOMS: rooms}
        )

    async def async_step_rooms(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer add, edit and remove for the climate rooms."""
        return self.async_show_menu(
            step_id="rooms",
            menu_options=[
                "room_add",
                "room_edit",
                "room_remove",
                "room_settings",
            ],
        )

    async def async_step_room_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Rooms-wide settings: how long a manual change blocks a room."""
        entry = self.config_entry
        schema = _room_settings_schema(entry.options.get(CONF_ROOM_OVERRIDE_MINUTES))
        if user_input is not None:
            minutes = _room_override_default(user_input.get(CONF_ROOM_OVERRIDE_MINUTES))
            return self.async_create_entry(
                title="",
                data={**entry.options, CONF_ROOM_OVERRIDE_MINUTES: minutes},
            )
        return self.async_show_form(
            step_id="room_settings",
            description_placeholders=_ROOM_PLACEHOLDERS,
            data_schema=schema,
        )

    async def async_step_room_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add one room; its stage defaults to shadow."""
        schema = _room_schema(None, edit=False)
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input.get("name", "")).strip()
            if not name:
                errors["name"] = "room_name_required"
            else:
                rooms = _stored_rooms(self.config_entry.options)
                room_id = _new_room_id(name, rooms)
                return self._save_rooms(
                    [*rooms, _room_entry(user_input, None, room_id)]
                )
        return self.async_show_form(
            step_id="room_add",
            description_placeholders=_ROOM_PLACEHOLDERS,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_room_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the room to edit."""
        rooms = _stored_rooms(self.config_entry.options)
        ids = _room_ids(rooms)
        if not any(ids):
            return await self.async_step_rooms()
        if user_input is not None and user_input.get("room") in ids:
            self._room_pick = user_input["room"]
            return await self.async_step_room_edit_details()
        return self.async_show_form(
            step_id="room_edit",
            data_schema=_room_pick_schema(rooms),
            description_placeholders=_ROOM_PLACEHOLDERS,
        )

    async def async_step_room_edit_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the picked room; the other rooms stay as stored."""
        rooms = _stored_rooms(self.config_entry.options)
        ids = _room_ids(rooms)
        pick = getattr(self, "_room_pick", None)
        if pick is None or pick not in ids:
            return await self.async_step_room_edit()
        index = ids.index(pick)
        stored = rooms[index]
        schema = _room_schema(stored, edit=True)
        errors: dict[str, str] = {}
        if user_input is not None:
            if not str(user_input.get("name", "")).strip():
                errors["name"] = "room_name_required"
            else:
                updated = list(rooms)
                updated[index] = _room_entry(user_input, stored, pick)
                return self._save_rooms(updated)
        return self.async_show_form(
            step_id="room_edit_details",
            description_placeholders=_ROOM_PLACEHOLDERS,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_room_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove one room; removing the last one leaves an empty list."""
        rooms = _stored_rooms(self.config_entry.options)
        ids = _room_ids(rooms)
        if not any(ids):
            return await self.async_step_rooms()
        if user_input is not None and user_input.get("room") in ids:
            index = ids.index(user_input["room"])
            return self._save_rooms(rooms[:index] + rooms[index + 1 :])
        return self.async_show_form(
            step_id="room_remove",
            data_schema=_room_pick_schema(rooms),
            description_placeholders=_ROOM_PLACEHOLDERS,
        )

    async def async_step_preferences(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the preferences; the same schema helper as the wizard step."""
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        # Only the savings-versus-comfort choice (steering) lives here, offered
        # to everyone; the device fields are on the EV and boiler pages.
        present = {"battery"}
        schema = _preferences_schema(present, current)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_preferences(present, user_input)
            if not errors:
                return self.async_create_entry(
                    title="",
                    data={**entry.options, **_preference_data(present, user_input)},
                )
        return self.async_show_form(
            step_id="preferences",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    def _merge_page(
        self,
        user_input: Mapping[str, Any],
        schema: vol.Schema,
        clearable: tuple[str, ...] = (),
        none_on_clear: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Return the stored options updated with one submitted page.

        Absent keeps the stored value; a key is cleared only through its
        ``clear_<key>`` checkbox (or an explicit empty string).
        """
        page_keys = {
            k
            for k in (*(str(key) for key in schema.schema), *user_input)
            if not k.startswith(CLEAR_PREFIX)
        }
        return merge_options(
            self.config_entry.options,
            user_input,
            page_keys=page_keys,
            clearable=clearable,
            none_on_clear=none_on_clear,
        )

    def _save_merged(
        self, user_input: dict[str, Any], schema: vol.Schema
    ) -> ConfigFlowResult:
        """Merge a page into the options and save them."""
        return self.async_create_entry(
            title="", data=self._merge_saved_page(user_input, schema)
        )

    def _merge_saved_page(
        self, user_input: dict[str, Any], schema: vol.Schema
    ) -> dict[str, Any]:
        """Merge a page into the options; absent keeps the stored value.

        An optional entity is cleared only through its ``clear_<key>`` checkbox
        and the airco device list only by a submitted empty list.
        """
        clearable = _page_clearable(schema)
        # A list holding the redaction marker is ignored like a bare marker.
        user_input = {
            k: v
            for k, v in user_input.items()
            if not (isinstance(v, list) and _REDACTION_MARKER in v)
        }
        page_keys = {
            k
            for k in (
                *(str(key) for key in schema.schema),
                *user_input,
            )
            if not k.startswith(CLEAR_PREFIX)
        }
        merged = merge_options(
            self.config_entry.options,
            user_input,
            page_keys=page_keys,
            clearable=clearable,
        )
        return merged

    def _is_usable_power(self, entity_id: str) -> bool:
        """Return whether ``entity_id`` is a real power sensor, not a kWh counter."""
        return validate_power_entity(self.hass, entity_id) is None and is_power_sensor(
            self.hass, entity_id
        )

    async def async_step_emergency(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the emergency-power page: reserve and outage.

        One page holds the emergency reserve settings (including the reserve
        override) and the outage selection. Off by default. Targets are stored
        as fractions; an optional key absent from the input keeps its stored
        value, a present empty one or one listed in the clear field is
        dropped. The outage selection lives in the outage store, not in the
        entry options.
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        store = OutageConfigStore(self.hass, entry.entry_id)
        policy = await store.async_load()
        approval_store = OutageApprovalStore(self.hass, entry.entry_id)
        approval = await approval_store.async_load()
        approved = approval.get("simulation_approved") is True
        failsafe_latched = approval.get("shadow_forced") is True
        selected: dict[str, list[str]] = {key: [] for key, _ in _OUTAGE_KINDS}
        for target in policy.targets:
            for key, kind in _OUTAGE_KINDS:
                if target.kind == kind:
                    selected[key].append(target.target_id)

        # Shown in the step description and the gate error: how far the shadow
        # period is and how long it has to be.
        days_recorded = shadow_day_count(approval)
        days_required = required_shadow_days(entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            # The redaction marker is ignored: as if the key were absent.
            user_input = {
                k: v
                for k, v in user_input.items()
                if v != _REDACTION_MARKER
                and not (isinstance(v, list) and _REDACTION_MARKER in v)
            }
            clear_fields = set(user_input.pop(CONF_EMERGENCY_CLEAR_FIELDS, None) or [])
            postcode = str(user_input.get(CONF_EMERGENCY_POSTCODE) or "").strip()
            if postcode and not (
                len(postcode) == 4 and postcode.isascii() and postcode.isdigit()
            ):
                errors[CONF_EMERGENCY_POSTCODE] = "invalid_postcode"
            targets = [user_input[key] for key in _EMERGENCY_TARGET_KEYS]
            if any(not 0 <= value <= 100 for value in targets) or any(
                later < earlier for earlier, later in pairwise(targets)
            ):
                errors[CONF_EMERGENCY_TARGET_NORMAL] = "invalid_emergency_targets"

            existing = {(t.kind, t.target_id): t for t in policy.targets}
            outage_targets: list[TargetPolicy] = []
            for key, kind in _OUTAGE_KINDS:
                if key in clear_fields:
                    wanted: list[str] = []
                elif key in user_input:
                    wanted = list(user_input[key] or [])
                else:
                    wanted = selected[key]
                for target_id in dict.fromkeys(wanted):
                    outage_targets.append(
                        existing.get((kind, target_id))
                        or TargetPolicy(target_id, kind, PRIORITY_P2)
                    )
            want_approved = bool(
                user_input.get(CONF_OUTAGE_PRIVATE_SIMULATION_APPROVED, False)
            )
            want_auto = bool(user_input.get(CONF_OUTAGE_AUTOMATIC_CONTROL, False))
            if want_auto and not can_enable_auto_control(
                shadow_export_present=shadow_export_present(
                    getattr(
                        getattr(entry, "runtime_data", None),
                        "outage_shadow",
                        None,
                    )
                ),
                simulation_approved=want_approved,
                shadow_days=days_recorded,
                required_days=days_required,
            ):
                errors[CONF_OUTAGE_AUTOMATIC_CONTROL] = "auto_control_gate_closed"
            try:
                new_policy = validate_policy(
                    to_dict(OutagePolicy(tuple(outage_targets), policy.balance_profile))
                )
            except PolicyError:
                errors["base"] = "invalid_outage_selection"
            if not errors:
                await store.async_save(new_policy)
                if want_approved != approved:
                    await approval_store.async_save(
                        {
                            "simulation_approved": want_approved,
                            "approved_at": (
                                dt_util.utcnow().isoformat() if want_approved else None
                            ),
                        }
                    )
                if failsafe_latched and want_auto and want_approved:
                    # The owner re-enable path (the gate above passed): the only
                    # place that clears the failsafe latch.
                    await async_clear_failsafe(self.hass, approval_store)
                    approval = {**approval, "shadow_forced": False}
                runtime = getattr(entry, "runtime_data", None)
                if runtime is not None and hasattr(runtime, "outage_approval"):
                    runtime.outage_approval = {
                        **(runtime.outage_approval or {}),
                        "shadow_forced": approval.get("shadow_forced") is True,
                        "simulation_approved": want_approved,
                        "approved_at": None,
                    }
                # Outage-page keys are not options; the reserve override is
                # an option that may be cleared by leaving it empty.
                outage_keys = {key for key, _ in _OUTAGE_KINDS} | {
                    CONF_OUTAGE_AUTOMATIC_CONTROL,
                    CONF_OUTAGE_PRIVATE_SIMULATION_APPROVED,
                }
                data = {
                    k: v
                    for k, v in entry.options.items()
                    if k not in _RETIRED_OPTION_KEYS_2_9
                }
                data.update(
                    {k: v for k, v in user_input.items() if k not in outage_keys}
                )
                if CONF_OUTAGE_WORK_MODE_BAD_VALUES in user_input:
                    data[CONF_OUTAGE_WORK_MODE_BAD_VALUES] = [
                        str(v).strip()
                        for v in user_input[CONF_OUTAGE_WORK_MODE_BAD_VALUES] or []
                        if str(v).strip()
                    ]
                else:
                    # An empty multi-select is left out of the submit: cleared.
                    data.pop(CONF_OUTAGE_WORK_MODE_BAD_VALUES, None)
                if CONF_EMERGENCY_POSTCODE in user_input:
                    if postcode:
                        data[CONF_EMERGENCY_POSTCODE] = postcode
                    else:
                        data.pop(CONF_EMERGENCY_POSTCODE, None)
                for key in _EMERGENCY_TARGET_KEYS:
                    data[key] = float(user_input[key]) / 100
                for key in _EMERGENCY_WINTER_MONTH_DEFAULTS:
                    if key in user_input:
                        data[key] = int(user_input[key])
                for key in _EMERGENCY_OPTIONAL_KEYS:
                    if key in clear_fields or data.get(key) in (None, ""):
                        data.pop(key, None)
                if (
                    CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT not in user_input
                    and CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT in data
                ):
                    data[CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT] = None
                if want_auto or CONF_OUTAGE_AUTOMATIC_CONTROL in data:
                    data[CONF_OUTAGE_AUTOMATIC_CONTROL] = want_auto
                return self.async_create_entry(title="", data=data)

        home = (self.hass.config.latitude, self.hass.config.longitude)
        schema = vol.Schema(
            {
                **_emergency_schema(current, home).schema,
                **_outage_schema(
                    selected,
                    bool(entry.options.get(CONF_OUTAGE_AUTOMATIC_CONTROL, False)),
                    approved,
                    entry.options.get(CONF_OUTAGE_WORK_MODE_BAD_VALUES),
                    entry.options.get(CONF_OUTAGE_NUMERIC_UPS_ENABLED) is not False,
                ).schema,
            }
        )
        return self.async_show_form(
            step_id="emergency",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={
                "shadow_days": str(days_recorded),
                "required_days": str(days_required),
            },
        )

    async def async_step_outage_priorities(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set the balance profile and the outage assumptions.

        Per-target priority and actions are not edited here; assumptions are
        range-checked, and the
        protected list is the union of the base categories, the stored extras
        and the submitted ones, so it can grow but never shrink.
        """
        entry = self.config_entry
        store = OutageConfigStore(self.hass, entry.entry_id)
        policy = await store.async_load()

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, default)

        errors: dict[str, str] = {}
        if user_input is not None:
            new_policy: OutagePolicy | None = None
            targets = list(policy.targets)
            if not errors:
                try:
                    new_policy = validate_policy(
                        to_dict(
                            OutagePolicy(
                                tuple(targets),
                                user_input.get(
                                    CONF_OUTAGE_BALANCE_PROFILE,
                                    policy.balance_profile,
                                ),
                            )
                        )
                    )
                except PolicyError:
                    errors["base"] = "invalid_outage_policy"
            values: dict[str, float] = {}
            for key, (low, high) in OUTAGE_ASSUMPTION_RANGES.items():
                try:
                    value = float(user_input.get(key, OUTAGE_DEFAULTS[key]))
                except (TypeError, ValueError):
                    value = float("nan")
                if not low <= value <= high:
                    errors[key] = "invalid_outage_assumption"
                values[key] = value
            if values[CONF_OUTAGE_DURATION_P90_HOURS] < values.get(
                CONF_OUTAGE_DURATION_P50_HOURS, 0.0
            ):
                errors[CONF_OUTAGE_DURATION_P90_HOURS] = "invalid_outage_assumption"
            phases = [
                str(user_input.get(field) or "").strip()
                for field in _OUTAGE_PHASE_FIELDS
            ]
            chosen = [p for p in phases if p]
            if chosen and (
                len(chosen) != len(phases) or len(set(chosen)) != len(chosen)
            ):
                errors["base"] = "phase_voltages_incomplete"
            if not errors and new_policy is not None:
                await store.async_save(new_policy)
                data = dict(entry.options)
                data.update(values)
                if chosen:
                    data[CONF_OUTAGE_DETECT_PHASE_VOLTAGES] = {
                        f"phase_{i}": p for i, p in enumerate(phases, start=1)
                    }
                else:
                    data.pop(CONF_OUTAGE_DETECT_PHASE_VOLTAGES, None)
                protected = set(user_input.get(CONF_OUTAGE_PROTECTED_EXTRA) or ())
                protected |= set(
                    _outage_protected(current(CONF_OUTAGE_PROTECTED_EXTRA))
                )
                data[CONF_OUTAGE_PROTECTED_EXTRA] = [
                    c for c in OUTAGE_PROTECTED_OPTIONAL if c in protected
                ]
                return self.async_create_entry(title="", data=data)

        return self.async_show_form(
            step_id="outage_priorities",
            data_schema=self.add_suggested_values_to_schema(
                _outage_priorities_schema(
                    policy,
                    current,
                    (
                        _stored_phase_suggestions(entry.options)
                        if user_input is None
                        else {
                            f: user_input[f]
                            for f in _OUTAGE_PHASE_FIELDS
                            if user_input.get(f)
                        }
                    ),
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_energy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Classify the energy-dashboard devices and optionally prefill sources.

        Reads the dashboard through the adapter. Only ``device_roles``, the
        prefill flag and (when the flag is on) *empty* source keys are written;
        every other option survives, and stored roles for statistic ids that are
        no longer on the dashboard are kept.
        """
        entry = self.config_entry
        proposal = await async_read_energy_prefs(self.hass)
        devices = tuple(proposal.devices) if proposal is not None else ()
        stored = entry.options.get(CONF_DEVICE_ROLES)
        stored = dict(stored) if isinstance(stored, dict) else {}

        if user_input is not None:
            if proposal is None:
                return self.async_create_entry(title="", data=dict(entry.options))
            roles = dict(stored)
            stored_power = entry.options.get(CONF_DEVICE_POWER_ENTITIES)
            device_power = dict(stored_power) if isinstance(stored_power, dict) else {}
            changed: list[str] = []
            boiler_rows = _boiler_row_stats(entry.options, stored)
            for index, device in enumerate(devices):
                if device.stat_consumption in boiler_rows:
                    # The boiler page owns this row; nothing is written here.
                    continue
                role = user_input.get(f"device_{index}")
                if role in DEVICE_ROLES:
                    # The form showed the stored role (``base`` by default).
                    shown = stored.get(device.stat_consumption, "base")
                    if shown not in DEVICE_ROLES:
                        shown = "ignore"
                    if role != shown:
                        changed.append(device.stat_consumption)
                    roles[device.stat_consumption] = role
                if device.stat_rate and self._is_usable_power(device.stat_rate):
                    device_power[device.stat_consumption] = device.stat_rate
            prefill = bool(user_input.get(CONF_ENERGY_PREFILL_SOURCES, False))
            data = {
                **entry.options,
                CONF_DEVICE_ROLES: roles,
                CONF_DEVICE_POWER_ENTITIES: device_power,
                CONF_ENERGY_PREFILL_SOURCES: prefill,
            }
            if changed:
                # Seeded from the upgrade rule when the marker key is absent.
                data[CONF_DEVICE_ROLES_CONFIRMED] = with_confirmed(
                    entry.options, changed
                )
            if prefill:
                battery = proposal.battery_discharge or proposal.battery_charge
                found = {
                    CONF_GRID_POWER_ENTITY: proposal.grid_import,
                    CONF_PV_POWER_ENTITY: proposal.pv,
                    CONF_BATTERY_POWER_ENTITY: battery,
                }
                for key, flow in found.items():
                    if flow is None or not flow.power:
                        continue
                    if not self._is_usable_power(flow.power):
                        continue
                    if not entry.options.get(key) and not entry.data.get(key):
                        data[key] = flow.power
            return self.async_create_entry(title="", data=data)

        snapshot = await self._energy_snapshot() if devices else None
        fields: dict[Any, Any] = {
            vol.Optional(
                CONF_ENERGY_PREFILL_SOURCES,
                default=bool(entry.options.get(CONF_ENERGY_PREFILL_SOURCES, False)),
            ): selector.BooleanSelector()
        }
        for index, device in enumerate(devices):
            role = stored.get(device.stat_consumption, "base")
            if role not in DEVICE_ROLES:
                role = "ignore"
            fields[vol.Optional(f"device_{index}", default=role)] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(DEVICE_ROLES),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                        translation_key="device_role",
                    )
                )
            )
        listing = "\n".join(
            self._energy_device_line(position, device, snapshot)
            for position, device in enumerate(devices, start=1)
        )
        return self.async_show_form(
            step_id="energy",
            data_schema=vol.Schema(fields),
            description_placeholders={"devices": listing or "-"},
        )

    async def _energy_snapshot(self) -> Any:
        """Read the discovery snapshot; any failure counts as an empty one."""
        from .ems.discovery.reader import async_read_snapshot
        from .ems.discovery.snapshot import RegistrySnapshot

        try:
            return await async_read_snapshot(self.hass)
        except Exception:  # the form must still render
            return RegistrySnapshot()

    def _energy_device_line(self, position: int, device: Any, snapshot: Any) -> str:
        """Return ``<n>. <name> (<area>)``; the number is the list position."""
        from .ems.discovery.display import resolve_display

        stat_id = device.stat_consumption
        state = self.hass.states.get(stat_id)
        friendly = state.name if state is not None else None
        info = resolve_display(
            snapshot, stat_id, device.name, {stat_id: friendly} if friendly else None
        )
        name = info.name
        if info.source == "fallback" and friendly and friendly.strip():
            # The entity is not in the snapshot: use the state's friendly name.
            name = friendly.strip()
        area = f" ({info.area_name})" if info.area_name else ""
        return f"{position}. {name}{area}"

    async def async_step_ev(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the one EV page: planning, charger limits, vehicle.

        Merges like its siblings, so unknown keys survive. The charger write
        targets are on the advanced control targets page and the old per-device
        consent flag on the advanced control page. Vehicle fields keep their
        storage rules: percent in the form, fractions stored, and an emptied
        optional field is removed. Nothing is stored until this page is saved.
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_EV_POWER_MIN_W] > user_input[CONF_EV_POWER_MAX_W]:
                errors[CONF_EV_POWER_MIN_W] = "ev_power_min_above_max"
            errors.update(self._validate(user_input, (CONF_EV_POWER_ENTITY,), current))
            vehicle = {
                k: v
                for k, v in user_input.items()
                if k in _EV_VEHICLE_KEYS and v not in (None, "")
            }
            checked = dict(vehicle)
            if (
                CONF_EV_KWH_PER_100KM not in checked
                and CONF_EV_KWH_PER_100KM not in user_input
                and not user_input.get(clear_field_name(CONF_EV_KWH_PER_100KM))
                and entry.options.get(CONF_EV_KWH_PER_100KM)
            ):
                # An absent field keeps its stored value, so it still counts.
                checked[CONF_EV_KWH_PER_100KM] = entry.options[CONF_EV_KWH_PER_100KM]
            errors.update(_validate_ev_vehicle(checked))
            energy_entity = (
                user_input[CONF_EV_ENERGY_ADDED_ENTITY]
                if CONF_EV_ENERGY_ADDED_ENTITY in user_input
                else entry.options.get(CONF_EV_ENERGY_ADDED_ENTITY)
            )
            if energy_entity and isinstance(energy_entity, str):
                energy_state = self.hass.states.get(energy_entity)
                energy_attrs = getattr(energy_state, "attributes", None) or {}
                if is_home_battery_counter(
                    energy_entity, energy_attrs.get("friendly_name"), energy_attrs
                ):
                    errors[CONF_EV_ENERGY_ADDED_ENTITY] = "ev_energy_is_battery_counter"
            if not errors:
                submitted = {
                    k: v
                    for k, v in user_input.items()
                    if k not in _EV_VEHICLE_KEYS and v is not None
                }
                submitted.update(_ev_vehicle_storage(vehicle))
                # An emptied optional vehicle field ("") is an explicit clear.
                submitted.update(
                    {
                        k: ""
                        for k in _EV_VEHICLE_KEYS
                        if user_input.get(k) == "" and k not in vehicle
                    }
                )
                submitted.update(
                    {k: v for k, v in user_input.items() if k.startswith(CLEAR_PREFIX)}
                )
                # Absent keeps the stored value; only the clear checkbox clears.
                # The charger power entity is cleared to an explicit None so it
                # shadows the original entry data; vehicle fields are removed.
                merged = merge_options(
                    entry.options,
                    submitted,
                    page_keys=[
                        *(k for k in submitted if not k.startswith(CLEAR_PREFIX)),
                        *_EV_CLEARABLE,
                    ],
                    clearable=_EV_CLEARABLE,
                    none_on_clear=(CONF_EV_POWER_ENTITY, CONF_EV_CHARGE_STOP_TIME),
                )
                return self.async_create_entry(title="", data=merged)

        # Discovery first; the legacy token match only fills what it left empty.
        ev_hints = await self._ev_read_suggestions()
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_EV_POWER_ENTITY,
                    description={
                        "suggested_value": current(
                            CONF_EV_POWER_ENTITY, ev_hints.get(CONF_EV_POWER_ENTITY)
                        )
                    },
                ): _POWER_SELECTOR,
                **_page_schema(
                    _ev_schema(current, ev_hints),
                    (
                        *_BOILER_KEYS_IN_EV_SCHEMA,
                        *_CONTROL_TARGET_KEYS,
                        *_LEGACY_CONSENT_KEYS,
                    ),
                    exclude=True,
                ).schema,
                **_ev_vehicle_schema(current).schema,
            }
        )
        schema = add_clear_fields(schema, _EV_CLEARABLE)
        return self.async_show_form(
            step_id="ev",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_ev_vehicle(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Open the EV page (the old vehicle step id)."""
        return await self.async_step_ev(user_input)

    async def async_step_economics(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the trading and battery economics.

        The supplier, tariff and price-source fields are on the supplier page.
        Merges from the existing options, so editing it never disturbs another
        page.
        """
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        schema = _page_schema(
            _economics_schema(current),
            (
                *_SUPPLIER_PAGE_KEYS,
                *_SUPPLIER_ADVANCED_KEYS,
                *_ADVANCED_MOVED_KEYS,
            ),
            exclude=True,
        )
        schema = add_clear_fields(schema, _ECONOMICS_CLEARABLE)
        if user_input is not None:
            data = self._merge_page(user_input, schema, _ECONOMICS_CLEARABLE)
            return self.async_create_entry(title="", data=data)
        return self.async_show_form(
            step_id="economics",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
        )

    async def async_step_supplier(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the supplier, tariff and price-source settings."""
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        registry = await async_load_registry(self.hass)
        today = dt_util.now().date()
        schema = _page_schema(_economics_schema(current, registry), _SUPPLIER_PAGE_KEYS)
        schema = add_clear_fields(schema, _SUPPLIER_CLEARABLE)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_supplier(registry, user_input, today)
            if not errors:
                data = self._merge_page(user_input, schema, _SUPPLIER_CLEARABLE)
                if user_input.get(clear_field_name(CONF_SUPPLIER_ID)) is True:
                    # Explicit clear of the supplier: its dependent keys go too.
                    data.pop(CONF_CONTRACT_ID, None)
                    data.pop(CONF_USER_TERMS, None)
                if user_input.get(CONF_SUPPLIER_ID):
                    self._pending_options = data
                    return await self.async_step_supplier_terms()
                return self.async_create_entry(title="", data=data)

        return self.async_show_form(
            step_id="supplier",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_supplier_advanced(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the statutory values and fees; empty means automatic."""
        entry = self.config_entry

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        today = dt_util.now().date()
        schema = _page_schema(_economics_schema(current), _SUPPLIER_ADVANCED_KEYS)
        schema = add_clear_fields(schema, _SUPPLIER_ADVANCED_CLEARABLE)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_statutory(user_input)
            if not errors:
                data = self._merge_page(
                    user_input, schema, _SUPPLIER_ADVANCED_CLEARABLE
                )
                if user_input.get(clear_field_name(CONF_EXPORT_FLOOR_EUR_KWH)) is True:
                    # An empty floor is the default (off), stored explicitly.
                    data[CONF_EXPORT_FLOOR_EUR_KWH] = DEFAULT_EXPORT_FLOOR_EUR_KWH
                # Not a form field: keep a stored override, never wipe it.
                data[CONF_TARIFF_RULES_FROM] = str(
                    data.get(CONF_TARIFF_RULES_FROM) or ""
                ).strip()
                for key in (CONF_TAX_REDUCTION_EUR_YEAR, CONF_TAX_REDUCTION_FROM):
                    data[key] = str(data.get(key) or "").strip()
                return self.async_create_entry(title="", data=data)

        return self.async_show_form(
            step_id="supplier_advanced",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders=_tariff_rules_placeholders(
                entry.options, today, self.hass.config.language
            ),
        )

    async def async_step_supplier_terms(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm or correct the components of the chosen supplier profile.

        Reached only from the supplier page when a supplier is selected. The
        result is stored as a ``UserTerms`` dict in the options; nothing is
        applied to prices here. When the supplier has an upcoming profile, the
        flow continues with ``supplier_terms_next`` instead of saving.
        """
        return await self._supplier_terms_form("supplier_terms", user_input)

    async def async_step_supplier_terms_next(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm or correct the next upcoming profile of the chosen supplier.

        Stored in the same ``user_terms``, keyed by that profile's version and
        ``valid_from``, so the current profile's data stays untouched. Skipped
        (the options are saved) when no upcoming profile exists.
        """
        return await self._supplier_terms_form("supplier_terms_next", user_input)

    async def _supplier_terms_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        data = dict(getattr(self, "_pending_options", None) or {})
        if not data.get(CONF_SUPPLIER_ID):
            return await self.async_step_supplier()
        registry = await async_load_registry(self.hass)
        today = dt_util.now().date()
        is_next = step_id == "supplier_terms_next"
        find = next_profile_after if is_next else profile_at
        profile = find(registry, data[CONF_SUPPLIER_ID], data[CONF_CONTRACT_ID], today)
        if profile is None:
            if is_next:
                return self.async_create_entry(title="", data=data)
            return await self.async_step_supplier()
        try:
            terms = UserTerms.from_dict(
                data.get(CONF_USER_TERMS) or {},
                registry=registry,
                supplier_id=data[CONF_SUPPLIER_ID],
                contract_id=data[CONF_CONTRACT_ID],
                today=today,
            )
        except ValueError:
            terms = UserTerms()
        if user_input is not None:
            # Keep-on-absent: an override missing from the input keeps its
            # stored value (and VAT flag); only ``clear_override_<kind>`` removes
            # one. REDACTED never overwrites.
            stored = dict(terms.overrides_for(profile))
            stored_vat = dict(terms.incl_vat_for(profile))
            merged = dict(stored)
            merged_vat = dict(stored_vat)
            submitted_vat = {
                kind: bool(user_input[_incl_vat_key(kind)])
                for kind in _VAT_CHOICE_KINDS
                if user_input.get(_incl_vat_key(kind)) is not None
            }
            for comp in profile.components:
                raw = user_input.get(_override_key(comp.kind))
                if user_input.get(clear_field_name(_override_key(comp.kind))) is True:
                    merged.pop(comp.kind, None)
                    merged_vat.pop(comp.kind, None)
                elif raw is not None and raw != REDACTED:
                    merged[comp.kind] = float(raw)
                    if comp.kind in submitted_vat:
                        merged_vat[comp.kind] = submitted_vat[comp.kind]
                elif comp.kind in merged and comp.kind in submitted_vat:
                    merged_vat[comp.kind] = submitted_vat[comp.kind]
            overrides = tuple(sorted(merged.items()))
            vat_basis = tuple(sorted(merged_vat.items()))
            # The confirmation is stored against this profile only (version and
            # valid_from); other profiles keep theirs. An absent confirm field
            # keeps the stored state; only an explicit untick removes it.
            terms = terms.with_overrides(profile, overrides, vat_basis)
            confirm = user_input.get("confirm_profile")
            if confirm is None:
                pass
            elif confirm:
                stored_components = terms.components_for(profile)
                stored_conditions = terms.conditions_for(profile)
                conditions = user_input.get("confirmed_conditions")
                terms = terms.confirm_profile(
                    profile,
                    (
                        kind
                        for kind in unconfirmed_kinds(profile)
                        if user_input.get(_confirm_key(kind), kind in stored_components)
                    ),
                    stored_conditions if conditions is None else conditions,
                )
            else:
                terms = terms.with_confirmation(profile, None)
            data[CONF_USER_TERMS] = terms.to_dict()
            if not is_next and next_profile_after(
                registry, data[CONF_SUPPLIER_ID], data[CONF_CONTRACT_ID], today
            ):
                self._pending_options = data
                return await self.async_step_supplier_terms_next()
            return self.async_create_entry(title="", data=data)
        return self.async_show_form(
            step_id=step_id,
            data_schema=_supplier_terms_schema(
                profile, terms, self.hass.config.language
            ),
            description_placeholders=_supplier_terms_placeholders(
                profile, terms, self.hass.config.language
            ),
        )

    async def async_step_battery(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the battery sources and the battery-planning figures.

        Saving here must never disturb anything else. The merge starts from the
        existing options for that reason, and the three hardware fields are
        cleared to an explicit ``None`` when the user empties them -- deleting the
        key would not clear them, because the effective configuration falls back
        to the original entry data.
        """
        return await self._sources_page(
            "battery",
            _BATTERY_SOURCE_KEYS,
            user_input,
            extra_schema=_battery_planning_schema,
            suggestions={
                **await self._source_suggestions(),
                **await self._battery_suggestions(),
            },
            extra_validate=_validate_battery,
            extra_cleared=BATTERY_HARDWARE_KEYS,
            sign_hint=await self._sign_hint(CONF_BATTERY_POWER_SIGN, user_input),
        )

    async def _sign_hint(self, key: str, user_input: dict[str, Any] | None) -> str:
        """Return the translated sign suggestion for ``key``; "" when there is none.

        Text only: nothing is written and the form default stays as it is. Every
        failure (no recorder, no history, a recorder error, a timeout) is "no
        suggestion", so the page renders unchanged.
        """
        if user_input is not None:
            return ""
        entry = self.config_entry
        try:
            from .ems.discovery.classify import run_classifiers
            from .ems.discovery.reader import async_read_snapshot
            from .option_suggestions import (
                async_read_history,
                sign_history_entities,
                suggest_signs,
            )

            options, data = entry.options, entry.data
            history = await async_read_history(
                self.hass, sign_history_entities(options, data)
            )
            if not history:
                return ""
            profile = run_classifiers(await async_read_snapshot(self.hass))
            picked = [
                s
                for s in suggest_signs(profile, options, data, history)
                if s.key == key
            ]
            if not picked:
                return ""
            texts: dict[str, str] = {}
            for language in ("en", self.hass.config.language):
                loaded = await async_get_translations(
                    self.hass, language, "exceptions", [DOMAIN]
                )
                head = f"component.{DOMAIN}.exceptions."
                for name, value in loaded.items():
                    if name.startswith(head + "sign_") and name.endswith(".message"):
                        texts[name[len(head) : -len(".message")]] = value
            suggestion = picked[0]
            base = key.removesuffix("_power_sign")
            basis = texts[f"sign_basis_{suggestion.basis}"]
            return texts[f"sign_hint_{base}_{suggestion.value}"].format(basis=basis)
        except Exception:  # a suggestion must never break the form
            _LOGGER.debug("Sign suggestion failed; offering none", exc_info=True)
            return ""

    async def _battery_suggestions(self) -> dict[str, Any]:
        """Return discovered battery figures for keys never stored; {} on failure."""
        entry = self.config_entry
        try:
            from .ems.discovery.classify import run_classifiers
            from .ems.discovery.reader import async_read_snapshot
            from .option_suggestions import suggest_battery_options

            profile = run_classifiers(await async_read_snapshot(self.hass))
            return suggest_battery_options(profile, entry.options, entry.data)
        except Exception:  # discovery must never break the form
            _LOGGER.warning("Battery discovery failed; offering no suggestions")
            return {}

    async def _source_suggestions(self) -> dict[str, Any]:
        """Return discovered source sensors for keys never stored; {} on failure."""
        entry = self.config_entry
        try:
            from .ems.discovery.classify import run_classifiers
            from .ems.discovery.reader import async_read_snapshot
            from .option_suggestions import suggest_source_options

            profile = run_classifiers(await async_read_snapshot(self.hass))
            return suggest_source_options(profile, entry.options, entry.data)
        except Exception:  # discovery must never break the form
            _LOGGER.warning("Source discovery failed; offering no suggestions")
            return {}

    async def _ev_read_suggestions(self) -> dict[str, Any]:
        """Return discovered EV read sources; {} on failure.

        SoC, plug, charger power from discovery; car charge limit, plug state,
        SoC age and session energy from the name matcher. Form defaults only.
        """
        entry = self.config_entry
        try:
            from .ems.discovery.classify import run_classifiers
            from .ems.discovery.reader import async_read_snapshot, build_own_context
            from .option_suggestions import (
                suggest_ev_fallback_options,
                suggest_ev_read_options,
            )

            profile = run_classifiers(await async_read_snapshot(self.hass))
            found = suggest_ev_read_options(profile, entry.options, entry.data)
            fallback = suggest_ev_fallback_options(
                profile,
                self.hass.states.async_all(),
                build_own_context(self.hass),
                entry.options,
                entry.data,
                found,
            )
            return {**fallback, **found}
        except Exception:  # discovery must never break the form
            _LOGGER.warning("EV discovery failed; offering no suggestions")
            return {}

    async def _grid_energy_suggestions(self) -> dict[str, Any]:
        """Return discovered export meter and daily total for keys never stored."""
        entry = self.config_entry
        try:
            from .ems.discovery.classify import run_classifiers
            from .ems.discovery.reader import async_read_snapshot
            from .option_suggestions import suggest_grid_energy_options

            profile = run_classifiers(await async_read_snapshot(self.hass))
            return suggest_grid_energy_options(profile, entry.options, entry.data)
        except Exception:  # discovery must never break the form
            _LOGGER.warning("Grid discovery failed; offering no suggestions")
            return {}

    async def async_step_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the grid and meter selections."""
        return await self._sources_page(
            "grid",
            _GRID_SOURCE_KEYS,
            user_input,
            suggestions={
                **await self._source_suggestions(),
                **await self._grid_energy_suggestions(),
            },
            sign_hint=await self._sign_hint(CONF_GRID_POWER_SIGN, user_input),
        )

    async def async_step_solar(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and validate the solar selections and the PV forecast."""
        return await self._sources_page(
            "solar",
            _SOLAR_SOURCE_KEYS,
            user_input,
            suggestions=await self._source_suggestions(),
        )

    async def _sources_page(
        self,
        step_id: str,
        keys: tuple[str, ...],
        user_input: dict[str, Any] | None,
        *,
        extra_schema: Callable[..., vol.Schema] | None = None,
        suggestions: Mapping[str, Any] | None = None,
        extra_validate: Callable[[dict[str, Any]], dict[str, str]] | None = None,
        extra_cleared: tuple[str, ...] = (),
        sign_hint: str = "",
    ) -> ConfigFlowResult:
        """Show one category page made of the source selections in ``keys``."""
        entry = self.config_entry
        errors: dict[str, str] = {}
        hints = suggestions or {}

        def current(key: str, default: Any = None) -> Any:
            return entry.options.get(key, entry.data.get(key, default))

        from .option_suggestions import suggest_sole_entry

        frank_options = _entry_options(self.hass, DOMAIN_FRANK)

        # Optional keys of this page that have a clear checkbox. Frank is only
        # offered (and so only clearable) when a Frank entry exists; a stale id
        # with no Frank entry installed is left as stored.
        page_optional = (
            CONF_DAILY_HOUSE_LOAD_ENTITY,
            CONF_GRID_IMPORT_ENERGY_ENTITY,
            CONF_GRID_EXPORT_ENERGY_ENTITY,
            CONF_PV_POWER_ENTITY,
            CONF_SOLCAST_ENTRY_ID,
            *extra_cleared,
            *((CONF_FRANK_ENTRY_ID,) if frank_options else ()),
        )
        clearable = tuple(k for k in page_optional if k in (*keys, *extra_cleared))

        if user_input is not None:
            errors = self._validate(user_input, keys, current)
            if extra_validate is not None:
                errors = {**errors, **extra_validate(user_input)}
            if not errors:
                # Start from the existing options so a key that is not part of
                # this form -- now or after a future release adds one -- is
                # never dropped by an unrelated edit. An absent optional field
                # keeps its stored value (the frontend omits an emptied
                # field); it is cleared only by its clear checkbox. A cleared
                # entity key is recorded as an explicit None that shadows
                # entry.data, which would otherwise bring the original
                # selection back. REDACTED never overwrites.
                merged = merge_options(
                    entry.options,
                    user_input,
                    page_keys=[
                        *(k for k in user_input if not k.startswith(CLEAR_PREFIX)),
                        *clearable,
                    ],
                    clearable=clearable,
                    none_on_clear=clearable,
                    flag_only=(CONF_FRANK_ENTRY_ID,),
                )
                return self.async_create_entry(title="", data=merged)

        solcast_options = _entry_options(self.hass, DOMAIN_SOLCAST)

        # Frank Quarter Prices is an optional fallback price source. Its dropdown
        # is built from the config entries that exist right now and is offered
        # only when there is one. It is a suggestion, not a default, so clearing
        # the field really clears it. A stored id that is no longer a valid
        # choice (Frank removed, or removed and re-added) is not suggested, so the form
        # never rejects its own submission; with no Frank entry at all the field
        # is simply absent and the rest of the form stays editable.
        frank_field: dict[Any, Any] = {}
        if frank_options:
            frank_field[
                vol.Optional(
                    CONF_FRANK_ENTRY_ID,
                    description={
                        "suggested_value": _valid_default(
                            current(CONF_FRANK_ENTRY_ID)
                            or suggest_sole_entry(
                                CONF_FRANK_ENTRY_ID,
                                frank_options,
                                entry.options,
                                entry.data,
                            ),
                            frank_options,
                        )
                    },
                )
            ] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=frank_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_HOUSE_LOAD_ENTITY,
                    description={
                        "suggested_value": current(CONF_HOUSE_LOAD_ENTITY)
                        or hints.get(CONF_HOUSE_LOAD_ENTITY)
                    },
                ): _POWER_SELECTOR,
                vol.Optional(
                    CONF_DAILY_HOUSE_LOAD_ENTITY,
                    description={
                        "suggested_value": current(CONF_DAILY_HOUSE_LOAD_ENTITY)
                        or hints.get(CONF_DAILY_HOUSE_LOAD_ENTITY)
                    },
                ): _ENERGY_SELECTOR,
                vol.Optional(
                    CONF_EV_POWER_ENTITY,
                    description={"suggested_value": current(CONF_EV_POWER_ENTITY)},
                ): _POWER_SELECTOR,
                vol.Required(
                    CONF_BATTERY_SOC_ENTITY,
                    description={
                        "suggested_value": current(CONF_BATTERY_SOC_ENTITY)
                        or hints.get(CONF_BATTERY_SOC_ENTITY)
                    },
                ): _BATTERY_SELECTOR,
                vol.Required(
                    CONF_BATTERY_POWER_ENTITY,
                    description={
                        "suggested_value": current(CONF_BATTERY_POWER_ENTITY)
                        or hints.get(CONF_BATTERY_POWER_ENTITY)
                    },
                ): _POWER_SELECTOR,
                vol.Required(
                    CONF_BATTERY_POWER_SIGN,
                    default=current(
                        CONF_BATTERY_POWER_SIGN, DEFAULT_BATTERY_POWER_SIGN
                    ),
                ): _sign_selector(BATTERY_SIGN_OPTIONS, "battery_power_sign"),
                vol.Required(
                    CONF_HAS_PV, default=bool(current(CONF_HAS_PV, False))
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_PV_POWER_ENTITY,
                    description={
                        "suggested_value": current(CONF_PV_POWER_ENTITY)
                        or hints.get(CONF_PV_POWER_ENTITY)
                    },
                ): _POWER_SELECTOR,
                vol.Required(
                    CONF_GRID_POWER_ENTITY,
                    description={
                        "suggested_value": current(CONF_GRID_POWER_ENTITY)
                        or hints.get(CONF_GRID_POWER_ENTITY)
                    },
                ): _POWER_SELECTOR,
                vol.Required(
                    CONF_GRID_POWER_SIGN,
                    default=current(CONF_GRID_POWER_SIGN, DEFAULT_GRID_POWER_SIGN),
                ): _sign_selector(GRID_SIGN_OPTIONS, "grid_power_sign"),
                vol.Optional(
                    CONF_GRID_IMPORT_ENERGY_ENTITY,
                    description={
                        "suggested_value": current(CONF_GRID_IMPORT_ENERGY_ENTITY)
                    },
                ): _ENERGY_SELECTOR,
                vol.Optional(
                    CONF_GRID_EXPORT_ENERGY_ENTITY,
                    description={
                        "suggested_value": current(CONF_GRID_EXPORT_ENERGY_ENTITY)
                        or hints.get(CONF_GRID_EXPORT_ENERGY_ENTITY)
                    },
                ): _ENERGY_SELECTOR,
                vol.Optional(
                    CONF_BATTERY_CHARGE_ENERGY_ENTITY,
                    description={
                        "suggested_value": current(CONF_BATTERY_CHARGE_ENERGY_ENTITY)
                    },
                ): _ENERGY_SELECTOR,
                vol.Optional(
                    CONF_BATTERY_DISCHARGE_ENERGY_ENTITY,
                    description={
                        "suggested_value": current(CONF_BATTERY_DISCHARGE_ENERGY_ENTITY)
                    },
                ): _ENERGY_SELECTOR,
                **frank_field,
                vol.Required(
                    CONF_USE_PV_FORECAST,
                    default=bool(current(CONF_USE_PV_FORECAST, False)),
                ): selector.BooleanSelector(),
                # Same treatment as the Frank dropdown above, and for the same
                # reason. A SelectSelector validates its submission against the
                # option list, so a stored id that no longer appears -- Solcast
                # removed, or removed and re-added under a new entry id --
                # rejected *every* submission of this form at schema validation,
                # before ``_validate`` could turn it into a field error. The user
                # could not change any unrelated setting until they happened to
                # clear this one by hand.
                vol.Optional(
                    CONF_SOLCAST_ENTRY_ID,
                    description={
                        "suggested_value": _valid_default(
                            current(CONF_SOLCAST_ENTRY_ID)
                            or suggest_sole_entry(
                                CONF_SOLCAST_ENTRY_ID,
                                solcast_options,
                                entry.options,
                                entry.data,
                            ),
                            solcast_options,
                        )
                    },
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=solcast_options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )

        schema = vol.Schema(
            {
                marker: validator
                for marker, validator in schema.schema.items()
                if str(marker) in keys
            }
        )
        if extra_schema is not None:
            schema = schema.extend(extra_schema(current, suggestions).schema)

        # Which rooftop sites belong to this installation. Offered only when the
        # boundary is usable and sites could actually be read, so the form never
        # presents an empty multi-select -- submitting one would wipe a valid
        # selection, and a form that can destroy data by being saved unchanged is
        # worse than a form that omits the field.
        #
        # The question is membership and nothing else. The user is never asked
        # which site is AC- or DC-coupled, or which one feeds the hybrid: that is
        # not reliably knowable to them, and a guessed topology recorded as fact
        # would be worse than the declared unknown Phase 5 stores instead.
        stored_sites = _stored_site_ids(current(CONF_SELECTED_SOLCAST_SITE_IDS))
        site_options = None
        if (
            CONF_SELECTED_SOLCAST_SITE_IDS in keys
            and current(CONF_USE_PV_FORECAST, False)
            and current(CONF_SOLCAST_ENTRY_ID)
        ):
            site_options = await _site_options(
                self.hass,
                entry_id=current(CONF_SOLCAST_ENTRY_ID),
                stored=stored_sites,
            )
        if site_options is not None and CONF_SELECTED_SOLCAST_SITE_IDS in keys:
            offered = {option["value"] for option in site_options}
            schema = schema.extend(
                {
                    vol.Optional(
                        CONF_SELECTED_SOLCAST_SITE_IDS,
                        description={
                            "suggested_value": [
                                site_id
                                for site_id in stored_sites
                                if site_id in offered
                            ]
                            # No stored answer yet means every discovered site,
                            # which is the same default the coordinator persists
                            # on first discovery. Shown rather than assumed, so
                            # the user sees what they are agreeing to.
                            or sorted(offered)
                        },
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=site_options,
                            mode=selector.SelectSelectorMode.LIST,
                            multiple=True,
                        )
                    )
                }
            )

        schema = add_clear_fields(schema, clearable)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders=(
                {"sign_hint": sign_hint} if step_id in ("grid", "battery") else None
            ),
        )

    def _validate(
        self,
        user_input: dict[str, Any],
        keys: tuple[str, ...],
        current: Callable[[str, Any], Any],
    ) -> dict[str, str]:
        """Return per-field error keys for the fields of one page."""
        errors: dict[str, str] = {}

        def effective(key: str) -> Any:
            """Return what ``key`` will hold after the save.

            An absent field keeps its stored value; only an empty string or the
            clear checkbox empties it.
            """
            if key in user_input:
                return user_input[key] or None
            if user_input.get(clear_field_name(key)):
                return None
            return current(key)

        checks = (
            (CONF_HOUSE_LOAD_ENTITY, validate_power_entity, True),
            (CONF_BATTERY_SOC_ENTITY, validate_percentage_entity, True),
            (CONF_BATTERY_POWER_ENTITY, validate_power_entity, True),
            (CONF_GRID_POWER_ENTITY, validate_power_entity, True),
            (CONF_DAILY_HOUSE_LOAD_ENTITY, validate_energy_entity, False),
            (CONF_EV_POWER_ENTITY, validate_power_entity, False),
            (CONF_PV_POWER_ENTITY, validate_power_entity, False),
        )
        for key, validator, required in checks:
            if key not in keys:
                continue
            value = user_input.get(key)
            if not value:
                if required:
                    errors[key] = "entity_not_found"
                continue
            error = validator(self.hass, value)
            if error:
                errors[key] = error

        # A system declared to have PV must say where its production is read.
        if (
            CONF_HAS_PV in keys
            and user_input.get(CONF_HAS_PV)
            and not effective(CONF_PV_POWER_ENTITY)
        ):
            errors[CONF_PV_POWER_ENTITY] = "pv_entity_required"

        # The flexible load is subtracted from measured house load, so pointing
        # both at one entity makes ``baseline = max(m - m, 0)`` -- exactly zero
        # for every interval of every day. Nothing downstream can detect that:
        # the intervals are valid, the days are complete, they count as learned,
        # and the forecast is a confident 0 kWh. It has to be refused here. The
        # house-load entity lives on the grid page, so the stored value is read
        # when only one of the two is on this page.
        if CONF_EV_POWER_ENTITY in keys or CONF_HOUSE_LOAD_ENTITY in keys:
            ev_entity = (
                effective(CONF_EV_POWER_ENTITY)
                if CONF_EV_POWER_ENTITY in keys
                else current(CONF_EV_POWER_ENTITY)
            )
            house = user_input.get(CONF_HOUSE_LOAD_ENTITY) or (
                None
                if CONF_HOUSE_LOAD_ENTITY in keys
                else current(CONF_HOUSE_LOAD_ENTITY)
            )
            if ev_entity and ev_entity == house:
                errors[
                    CONF_EV_POWER_ENTITY
                    if CONF_EV_POWER_ENTITY in keys
                    else CONF_HOUSE_LOAD_ENTITY
                ] = "ev_entity_same_as_house_load"

        # Likewise, forecasting without a Solcast entry cannot work.
        if (
            CONF_USE_PV_FORECAST in keys
            and user_input.get(CONF_USE_PV_FORECAST)
            and not effective(CONF_SOLCAST_ENTRY_ID)
        ):
            errors[CONF_SOLCAST_ENTRY_ID] = "solcast_entry_required"

        return errors
