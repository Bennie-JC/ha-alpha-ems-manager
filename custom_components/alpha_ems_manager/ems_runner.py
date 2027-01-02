"""Shadow runner: plans with the LP next to the legacy plan and never sends.

Read-only by design. It reads the coordinator through the bridge, solves in an
executor job and keeps the last outcome and timings for diagnostics. It has no
import of, and no path to, the dispatch, adapter or control modules.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import math
import statistics
from collections import deque
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from types import SimpleNamespace
from typing import Any, Final

import numpy as np
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .airco_write import (
    AircoWriteState,
    async_write_airco_setpoint,
    observed_setpoint,
    snapshot_airco_units,
)
from .alphaess_device import (
    SENSOR_BATTERY_TOTAL_CHARGE,
    SENSOR_BATTERY_TOTAL_DISCHARGE,
)
from .backup_reserve import reserve_holds_soc
from .boiler_write import (
    VERIFY_TOLERANCE_C,
    WRITE,
    BoilerWriteState,
    async_write_boiler_setpoint,
    boiler_write_decision,
    read_setpoint_c,
    resolve_boiler_entity,
)
from .const import (
    AIRCO_LEARNED_A_MAX,
    AIRCO_LEARNED_A_MIN,
    AIRCO_OUTDOOR_RANGE_C,
    BATTERY_IDLE_QUARTER_NOISE_KWH,
    BOILER_ABOVE_BAND_MIN_CONFIDENCE,
    BOILER_AMBIENT_C,
    BOILER_DAILY_DRAW_KWH_TH,
    BOILER_DRAW_MIN_DAY_COVERAGE,
    BOILER_DRAW_TH_CAP_KWH,
    BOILER_DRAW_TH_FLOOR_KWH,
    BOILER_EFFICIENT_BAND_C,
    BOILER_ELEMENT_EFFICIENCY,
    BOILER_HEAT_KWH_EL_PER_K_MAX,
    BOILER_HEAT_KWH_EL_PER_K_MIN,
    BOILER_HEATUP_BANDS_KEY,
    BOILER_LEGIONELLA_EXTRA_KWH,
    BOILER_LEGIONELLA_LEARNED_KEY,
    BOILER_LEGIONELLA_LEARNED_MAX_KWH,
    BOILER_LEGIONELLA_LEARNED_MIN_KWH,
    BOILER_LEGIONELLA_MIN_C,
    BOILER_LOSS_PER_STEP,
    BOILER_LOSS_PER_STEP_MAX,
    BOILER_LOSS_PER_STEP_MIN,
    BOILER_POWER_LEVELS_KEY,
    BOILER_READBACK_GRACE_S,
    BOILER_SETPOINT_MAX_C,
    BOILER_TEMP_RANGE_C,
    BOILER_THERMAL_KEY,
    CHARGE_CAMPAIGN_HYSTERESIS_KWH,
    CONF_AIRCO_COOL_ABOVE_C,
    CONF_AIRCO_HEAT_BELOW_C,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_AIRCO_POWER_MAX_KW,
    CONF_BOILER_DEVICE,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_RELEASE_ON_GATE_CLOSE,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_LIMIT_READBACK_ENTITY,
    CONF_EV_MAX_CURRENT_A,
    CONF_EV_REQUIRE_EXIT_CHECKS,
    CONF_EV_SOC_MAX_AGE_MIN,
    CONF_EV_WRITE_WITHOUT_READBACK,
    CONF_GRID_CONNECTION_A_PER_PHASE,
    CONF_HORIZON_EXTENDED_ENABLED,
    CONF_PERMIT_BOILER,
    CONF_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_ROOM_OVERRIDE_MINUTES,
    CONF_ROOMS,
    CONF_STEERING,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_LOAD_ADD_BACK_FLEX,
    CONF_WEATHER_LOAD_ENABLED,
    DEFAULT_AIRCO_COOL_ABOVE_C,
    DEFAULT_AIRCO_HEAT_BELOW_C,
    DEFAULT_AIRCO_POWER_MAX_KW,
    DEFAULT_ALLOW_GRID_CHARGING,
    DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
    DEFAULT_BOILER_DRAW_LP_CONSISTENT,
    DEFAULT_BOILER_POWER_MAX_KW,
    DEFAULT_BOILER_T_MAX_C,
    DEFAULT_BOILER_T_MIN_C,
    DEFAULT_BOILER_VOLUME_L,
    DEFAULT_EV_CONTROL_STAGE,
    DEFAULT_EV_MAX_CURRENT_A,
    DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR,
    DEFAULT_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
    DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX,
    DEFAULT_WEATHER_LOAD_ENABLED,
    ECONOMIC_REASON_RESERVE_RECOVERY,
    EMS_MAX_PRICE_AGE_MINUTES,
    EMS_MAX_PV_FORECAST_AGE_MINUTES,
    EXECUTION_INTENT_NET_EXPORT,
    HOLD_NOT_EXECUTABLE,
    MAX_BOILER_POWER_MAX_KW,
    MAX_BOILER_TEMP_C,
    MAX_BOILER_VOLUME_L,
    MAX_SAMPLE_GAP_SECONDS,
    MIN_BOILER_POWER_MAX_KW,
    MIN_BOILER_TEMP_C,
    MIN_BOILER_VOLUME_L,
    MIN_CHARGE_CAMPAIGN_KWH,
    MIN_DAYS_FOR_DAY_TYPE,
    MIN_QUARTER_COVERAGE,
    NG_FALLBACK_REASON_OPTIONS,
    PLAN_CYCLE_MINUTES,
    QUARTER_MINUTES,
    RESERVE_REASONS,
    RESTART_GATE_PURCHASE_WINDOW_QUARTERS,
    ROOM_STAGE_OFF,
    ROOM_STAGE_SHADOW,
    PurchaseClass,
    canonical_reserve_reason,
)
from .discharge_cutoff_read import read_discharge_cutoff_percent
from .easee_status import (
    EASEE_STATUS_AWAITING_AUTHORIZATION,
    STATUS_CHARGING,
    read_easee_status,
)
from .easee_write import (
    EV_LIMIT_TOLERANCE_A,
    EV_TAKEOVER_CONFIRM_S,
    FAILED,
    INVALID,
    SESSION_ADOPTED,
    SESSION_LEFT_RUNNING,
    SESSION_NONE,
    SKIPPED,
    TIMEOUT,
    UNCHANGED,
    WRITTEN,
    EvWriteState,
    WriteResult,
    async_write_ev_limit,
    record_shadow_readback,
)
from .ems.assets.airco import AircoLoad
from .ems.assets.boiler_buffer import (
    WATER_KWH_PER_L_K,
    BoilerBufferLoad,
    step_temperature,
)
from .ems.assets.boiler_comfort import derive_comfort_c, resolve_boiler_comfort
from .ems.assets.boiler_legionella import (
    LegionellaTracker,
    next_cycle_due,
    window_dates,
    window_planned_by_ems,
)
from .ems.assets.ev import EvCharger
from .ems.emergency_reserve.recovery_status import recovery_status
from .ems.emergency_reserve.risk import RiskConfig
from .ems.emergency_reserve.runtime import (
    EmergencyReserveRuntime,
    physical_floor_percent,
)
from .ems.emergency_reserve.shortfall import reserve_shortfall_kwh
from .ems.ev import const as ev_c
from .ems.ev.capabilities import choose_control
from .ems.ev.conflict import detect_conflict
from .ems.ev.connection import DISAGREEMENT_FLAG_S, SourceAgreement, connection_verdict
from .ems.ev.const import (
    CONTROL_NONE,
    DEFAULT_MAX_READING_AGE_S,
    DEFAULT_PARKED_SOC_MAX_AGE_S,
    EV_POWER_SAMPLES,
    HEALTH_OK,
    HEALTH_STALE,
    REASON_ALREADY_AT_TARGET,
)
from .ems.ev.exit_checks import build_shadow_exit_checks
from .ems.ev.expectation import session_expectation
from .ems.ev.health import assess_reading
from .ems.ev.learn import learned_kwh_per_pct
from .ems.ev.limits import max_deliverable_kwh
from .ems.ev.outage_rule import REASON_OUTAGE, ev_allowed_by_outage
from .ems.ev.plan_compare import (
    START_PLAN_KEY,
    plan_snapshot_from_side,
    session_actual_cost,
    start_plan_from_side,
    start_plan_kwh,
)
from .ems.ev.plan_view import (
    NEED_SOURCE_ENERGY_OPTION,
    EvPlanView,
    build_view,
    decision_reason,
    expected_cost_eur,
    target_mismatch,
)
from .ems.ev.running import RunningEnergy
from .ems.ev.soc_estimate import estimate_frozen_soc
from .ems.ev.switch_over import write_gate_blocker
from .ems.execution.airco import (
    BASE_SETPOINT_MAX_C,
    BASE_SETPOINT_MIN_C,
    AircoIntent,
    airco_intent,
)
from .ems.execution.airco_devices import read_airco_devices
from .ems.execution.boiler import BoilerIntent, boiler_intent
from .ems.execution.capability import ActuatorCapability
from .ems.execution.decision import (
    QuarterDecision,
    attach_decisions,
    mark_recovery_rows,
)
from .ems.execution.ev import EvIntent, ev_intent
from .ems.execution.ev_executor import (
    EV_PLAN_RESTORE_NEED_TOLERANCE_KWH,
    EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT,
    REPLAN_DEVIATION,
    REPLAN_NEED_KWH,
    REPLAN_NONE,
    executor_decision,
    planned_kwh_since,
    price_signature,
    replan_reason,
)
from .ems.execution.ev_executor import (
    prices_changed as _prices_changed,
)
from .ems.execution.executability import PlanLimits
from .ems.execution.export_limit_shadow import (
    ExportLimitShadowTally,
    export_limit_decision,
)
from .ems.execution.ownership import Decision, OwnershipState, decide
from .ems.execution.purchase_class import (
    PurchaseMarket,
    classify_purchase,
    recovery_verdict,
)
from .ems.execution.room_block import RoomBlockState, block_reason
from .ems.execution.room_observer import (
    RoomObservation,
    RoomWritten,
    apply_verdict,
    detect_manual_change,
    observation_from_state,
    override_duration,
)
from .ems.execution.rooms import Room, read_rooms, room_band, validate_room
from .ems.execution.steerability import NonSteerableStats, count_non_steerable
from .ems.execution.steering import Steering, parse_steering
from .ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_EXPORT,
    ACTION_HOLD,
    ACTION_SELF_CONSUME,
    RowSpec,
    is_plain_hold,
    plan_to_quarter_rows,
    rows_for_intent,
    simultaneous_battery_reason,
    step_has_no_battery_command,
    suppress_charge_rows_near_full,
)
from .ems.forecast.backtest import base_error_spread, build_days
from .ems.forecast.boiler_draw_profile import (
    BoilerDrawProfile,
    apply_band_correction,
    build_draw_profile,
)
from .ems.forecast.boiler_draw_profile import (
    day_type_of as draw_day_type_of,
)
from .ems.forecast.boiler_error_feedback import (
    compute_correction as boiler_error_correction,
)
from .ems.forecast.boiler_temp_filter import BoilerTempFilter
from .ems.forecast.boiler_thermal import apply_heat_correction, band_cop
from .ems.forecast.challenger import read_gate
from .ems.forecast.device_demand_resolve import (
    SOURCE_LEARNED,
    SOURCE_OVERRIDE,
    resolve_device_demand,
)
from .ems.forecast.device_roles import resolve_device_roles
from .ems.forecast.error_trend import apply_bias_factor, apply_intraday_factors
from .ems.forecast.estimated_cap import (
    cap_estimated_prices,
    estimated_cap_shadow,
)
from .ems.forecast.holidays import is_dutch_public_holiday
from .ems.forecast.load import BiasCorrectedLoadForecaster
from .ems.forecast.load_components import (
    BOILER_OK,
    FALLBACK_NO_HEATING,
    FALLBACK_NO_HISTORY,
    FALLBACK_NO_TEMPERATURE,
    FALLBACK_NONE,
    HEATING_BALANCE_C,
    HEATING_OK,
    boiler_profile,
    compose_load,
    heating_energy_kwh,
    learn_heating_pattern,
)
from .ems.forecast.load_promotion import promotion_status
from .ems.forecast.multiday import extend_days, extend_load_days
from .ems.forecast.power_learn import charge_band_starts
from .ems.forecast.price import PriceForecaster
from .ems.forecast.run_profile import learn_run_profile
from .ems.forecast.signature_features import daily_rows
from .ems.forecast.signature_roles import VARIANT_AIRCO_BASE, select_load_models
from .ems.forecast.thermal import DEFAULT_COP_HEATING, CopParams, cop_heating
from .ems.forecast.types import ForecastSeries
from .ems.forecast.weather_fallback import select_weather
from .ems.forecast.weather_load import SLOTS_PER_DAY
from .ems.forecast.weather_obs import ObsBuffer
from .ems.forecast.weather_sigma import sigma_k
from .ems.insight import shadow_joint as sj
from .ems.insight.achievable_power import CHARGE_POWER_MARGIN_FRACTION
from .ems.insight.advice import floor_inputs, update_advice
from .ems.insight.battery_flow_allocation import (
    REASON_CATCHUP_WINDOW,
    REASON_COUNTER_PENDING,
    REASON_COUNTER_UNAVAILABLE,
    REASON_NOT_FED,
    REASON_SOC_UNVERIFIED,
    REASON_UNKNOWN_FLOW,
    SOURCE_COUNTER_DELTA,
    build_allocation_record,
    is_reason_only,
)
from .ems.insight.battery_flow_meter import (
    OVER_LIMIT_LOW_COVERAGE,
    OVER_LIMIT_NO_LIMITS,
    OVER_LIMIT_NO_RAW_METER,
    BatteryFlowMeter,
    no_meter_measurement,
    resolve_quarter_measurement,
)
from .ems.insight.capacity_trend import CapacityTrendState
from .ems.insight.counter_fill import fill_quarter
from .ems.insight.day_history import EXTERNAL_INSTALLATION
from .ems.insight.decision_row import append_hold, replace_hold
from .ems.insight.decision_text import (
    HELD_OVERRIDE_ACTIONS,
    append_note,
    explain_decision,
    explain_held_at_reserve,
    multiday_tradeoff_net_eur,
    step_costs,
    with_hold_display,
)
from .ems.insight.ev_metrics import (
    ACTUAL_NO_EV_SPEC,
    ACTUAL_RECOGNITION_NOT_OK,
    EvStep,
    EvWeek,
    actual_session_charge_basis,
    ev_quarter_shadow_row,
    ev_session_shadow_row,
    merge_steps,
    newest_session_power_profile,
    price_plan_kw,
    shadow_side_plan,
    weekly_ev_metrics,
)
from .ems.insight.evening_hold_probe import probe as probe_evening_hold
from .ems.insight.evidence_sections import (
    SECTION_BATTERY_ALLOCATION,
    SECTION_EXECUTION,
    SECTION_PLANS,
    SECTION_QUARTER_HISTORY,
    execution_entry,
    history_entry,
    merge_allocation_quarter,
    merge_quarter,
    missing_history_rows,
    no_plan_history_entry,
    plan_entry,
    quarter_key,
)
from .ems.insight.explain import Action, holding_benefit_explanation
from .ems.insight.hold_settlement import (
    HoldDecision,
    HoldSettlement,
    dischargeable_cap_kwh,
    encode_settlement,
    settle_hold,
    with_early_end,
    with_leak,
    with_missed_hold,
)
from .ems.insight.plan_execution import (
    ACTION_NATIVE,
    REASON_WINDOW_UNRESOLVED,
    STEERING_LP,
    STEERING_OWN_MODE,
    STEERING_RECOVERY_GATE,
    PlanExecutionTrace,
    UnplannedQuarter,
    WindowLeak,
    admitted_target_for_quarter,
)
from .ems.insight.plan_inputs import build_plan_input_record, estimated_for
from .ems.insight.recovery_label import (
    RecoveryContext,
    RecoveryStep,
    classify_recovery,
)
from .ems.insight.reserve_raise import evidence as reserve_raise_evidence
from .ems.insight.shadow_log import (
    COMPONENT_BOILER,
    COMPONENT_CLIMATE,
    COMPONENT_EV,
    COMPONENT_EV_QUARTER,
    quarter_minutes,
)
from .ems.insight.shadow_log import build_row as build_shadow_row
from .ems.insight.snapshot import build_snapshot
from .ems.insight.start_advice import StartAdvice, best_start_window
from .ems.insight.surplus_routing import route_surplus
from .ems.insight.trading_gain import trading_gain_vs_self_consumption_eur
from .ems.insight.variant_shadow import VariantContext, roll_up, run_variants
from .ems.optimizer.flap_watch import (
    CHARGE_TOL_KWH,
    KeepLimits,
    apply_keep_charging,
    detect_flaps,
    merge_flaps,
)
from .ems.optimizer.hold_rounding import round_to_hold
from .ems.optimizer.hold_value import hold_value_eur
from .ems.optimizer.model import (
    StepFlowBounds,
    build_and_solve,
    recovery_shortfall_kwh,
)
from .ems.optimizer.natural import natural_quarter
from .ems.optimizer.params import season_margin_factor
from .ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
    to_plan,
)
from .ems.optimizer.season import resolve_season
from .ems.optimizer.terminal import daytype_shadow_prices
from .ems.outage import const as outage_const
from .ems.outage.const import CONF_OUTAGE_AUTOMATIC_CONTROL
from .ems.outage.lp_suspend import lp_suspended
from .ems.outage.state import OutageState
from .ems.outage.validation_gate import (
    effective_auto_control,
    required_shadow_days,
    shadow_day_count,
)
from .ems.planner.committed import (
    CommittedInputs,
    SequencedSample,
    committed_steps,
    dedupe_samples,
)
from .ems.planner.compare import (
    summary_from_plan,
    window_summary,
)
from .ems.planner.ev_inputs import (
    DEFAULT_MIN_CURRENT_A,
    KEY_POWER_MAX_W,
    KEY_POWER_MIN_W,
    REASON_AWAITING_AUTHORIZATION,
    REASON_NOT_CONNECTED,
    EvState,
    _soc_fraction,
    charge_stop_time,
    charger_power_kw,
    ev_spec_from_state,
    import_limit_kw,
    soc_reason_of,
    soc_source_of,
    stop_shortfall_kwh,
)
from .ems.planner.fallback import (
    RECOVERY_CYCLES,
    FallbackChain,
    FallbackReason,
    choose,
)
from .ems.planner.loop import (
    EV_DEVIATION,
    PRICE_SET,
    SEASON,
    PlannerLoop,
    PlannerOutcome,
)
from .ems.planner.restart_marker import (
    PLAN_SLOT,
    FirstActionGate,
    plan_snapshot_valid,
)
from .ems.planner.timing import STATUS_ERROR, STATUS_OK, STATUS_TIMEOUT, SolveTimings
from .ems.planner.write_budget import refine
from .ems.reserve_model.recovery_mode import resolve_recovery_mode
from .ems.status.steering_blockers import BLOCKER_MODE_TRIAL
from .ems.tariffs.all_in import AllInPriceService
from .ems.tariffs.assessment import (
    MIN_CONFIRMED_STEPS,
    TariffAssessment,
    assess_tariffs,
    assess_tariffs_by_step,
    confirmed_prefix_steps,
)
from .ems.tariffs.from_options import (
    TariffOptions,
    config_rule_statuses,
    options_from_config,  # noqa: F401  (re-exported for callers and tests)
    priced_intervals,
    priced_intervals_checked,
)
from .ems.tariffs.gate import TariffGateState, build_tariff_gate
from .ems.tariffs.model import TariffRules
from .ems.tariffs.netting_headroom import (
    NettingBaseline,
    NettingHeadroom,
    netting_period_bounds,
    resolve_netting_headroom,
)
from .ems.tariffs.netting_period import resolve_period_start
from .ems.tariffs.rules import DUTCH_RULES, netting_active_at
from .ems.tariffs.year_totals import (
    StatPoint,
    YearTotals,
    resolve_year_totals,
)
from .ems_bridge import (
    MAX_STEPS,
    MAX_STEPS_EXTENDED,
    MIN_STEPS,
    NO_PRICES,
    OK,
    STEP_H,
    WEAR_APPLY_RAISE,
    AircoInputs,
    BoilerInputs,
    BridgeSnapshot,
    JointProblemBuilder,
    LaterOutlook,
    airco_load_name,
    baseline_battery_spec,
    build_problem_inputs,
    capacity_raise_for,
    curtail_decision,
    effective_grid_import_limit_kw,
    efficiency_evidence_fields,
    entry_options,
    ev_phase_indices,
    evidence_days_for,
    holding_benefit_report,
    phase_limit_from_amps,
    resolve_coordinator_efficiency,
    resolved_wear_dc,
    shadow_joint_problem,
    shadow_pv_only_problem,
    solve_joint,
    solve_joint_gated,
    usage_ratio_for,
)
from .ems_evidence_store import SECTION_PLAN_INPUTS
from .ems_history import (
    FixedSeriesForecaster,
    add_back_flexible,
    base_quarter_kwh,
    corrected_pv_series,
    flex_roles,
    history_from_days,
    learned_load_series,
    load_basis,
    profiled_role_means,
    remember_issued,
)
from .ems_ledger_store import NettingYtd
from .ems_plan_view import (
    LpPlanView,
    advice_action,
    build_plan_view,
    planned_grid_flows,
)
from .ev_adapter import (
    READBACK_UNAVAILABLE,
    EvAdapterState,
    async_write_ev,
    ev_capabilities,
    ev_permission,
    ev_phase_count,
    ev_readback_status,
    ev_write_allowed,
)
from .ev_energy_entity import usable_ev_energy_entity
from .forecast import blend_slot
from .net_return import (
    _STEP,
    LEDGER_DAYS,  # noqa: F401  (re-exported for callers and tests)
    SEALED_DAYS_KEPT,  # noqa: F401  (re-exported for callers and tests)
    NetReturnAccumulator,
    SealedDay,  # noqa: F401  (re-exported for callers and tests)
    _finite,
    _quarter_floor,
)
from .reload_reason import quarter_overlaps_restart
from .shadow_evidence import (
    VERDICT_NOT_RECOGNISED,
    VERDICT_SKIPPED_GATE_OPEN,
    ShadowEvidence,
    floor_kwh,
    judge_shadow_plan,
)
from .shadow_value import shadow_value_estimate
from .storage import day_type_of, index_for_start_utc, interval_start_utc
from .storage_reader import learned_days
from .weather_select import learned_sigma_table, select_inputs
from .year_stats import async_read_year_points

_LOGGER = logging.getLogger(__name__)

#: Consecutive skipped or failed plan rounds from which the log line is an ERROR.
SKIP_ERROR_ROUNDS = 3
#: Solver statuses that count as a failed round (closed set; ok and idle never do).
_FAILURE_STATUSES = frozenset({"timeout", "infeasible", "error", "no_solver"})

#: Delay of the one retry refresh after a skipped plan round (inputs not ready).
SKIP_RETRY_SECONDS = 30

_airco_unreadable_logged = False
_airco_no_indoor_logged = False
_boiler_invalid_logged = False
_boiler_no_signal_logged = False

#: Local date of the last tariff-fields warning (one per day).
_tariff_fields_warned_on: date | None = None


def _warn_tariff_fields(cfg: Any, now: datetime, tz: tzinfo) -> None:
    """Log one warning per local day naming missing or announced tariff fields."""
    global _tariff_fields_warned_on
    today = now.astimezone(tz).date()
    if _tariff_fields_warned_on == today:
        return
    from .ems_runtime.registry_notice import effective_rules

    open_fields = [
        f"{f.name} ({f.status})"
        for f in config_rule_statuses(cfg, today, effective_rules())
        if f.status in ("missing", "announced")
    ]
    if not open_fields:
        return
    _tariff_fields_warned_on = today
    _LOGGER.warning(
        "Statutory tariff fields not yet confirmed on %s: %s. Imports keep the "
        "supplier-finished price where a value is missing and are flagged "
        "unconfirmed",
        today.isoformat(),
        ", ".join(open_fields),
    )


def _temperature(
    coordinator: Any,
    entity_id: Any,
    *,
    bounds: tuple[float, float] = AIRCO_OUTDOOR_RANGE_C,
) -> float | None:
    """A finite temperature from a local ``sensor`` or ``weather`` entity."""
    if not isinstance(entity_id, str) or not entity_id:
        return None
    try:
        state = coordinator.hass.states.get(entity_id)
        if state is None:
            return None
        raw = state.state
        if entity_id.startswith("weather."):
            raw = (state.attributes or {}).get("temperature")
        value = float(raw)
    except (AttributeError, TypeError, ValueError):
        return None
    lo, hi = bounds
    return value if math.isfinite(value) and lo <= value <= hi else None


def _boiler_number(value: Any, lo: float, hi: float) -> float | None:
    """A finite float in ``[lo, hi]``; ``bool`` and non-numbers are rejected."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and lo <= number <= hi else None


BOILER_STATE_OFF = "off"
BOILER_STATE_INVALID_OPTIONS = "invalid_options"
BOILER_STATE_NO_SIGNAL = "no_temperature_signal"
BOILER_STATE_ACTIVE = "active"
BOILER_STATE_LEGIONELLA_UNREACHABLE = "legionella_unreachable"
#: Fixed reachability window (one day of quarters), independent of the horizon.
BOILER_LEGIONELLA_CHECK_STEPS = 96
#: Fallback tracker for coordinators without one; the coordinator's own is fed
#: by ``ems_runtime.legionella.feed_legionella``, planners only read.
_legionella_tracker = LegionellaTracker()


def _tracker(coordinator: Any) -> LegionellaTracker:
    """The coordinator's tracker, else the module fallback."""
    return getattr(coordinator, "legionella_tracker", None) or _legionella_tracker


def _legionella_due_steps(
    last_cycle: datetime | None, now: datetime, horizon_steps: int
) -> range:
    """Horizon steps that fall on the local due day; empty when unknown/outside."""
    due = next_cycle_due(last_cycle)
    if due is None or horizon_steps <= 0:
        return range(0)
    day = dt_util.as_local(due).date()
    hits = [
        i
        for i in range(horizon_steps)
        if dt_util.as_local(now + timedelta(hours=STEP_H * i)).date() == day
    ]
    return range(hits[0], hits[-1] + 1) if hits else range(0)


def boiler_legionella_due_in_horizon(
    coordinator: Any, options: Mapping[str, Any], now: datetime | None = None
) -> bool:
    """True when boiler planning is active and the horizon holds the due day."""
    now = now or dt_util.utcnow()
    inputs = _boiler_build(coordinator, options, MAX_STEPS, now)[1]
    if inputs is None:
        return False
    return (
        len(_legionella_due_steps(_tracker(coordinator).last_cycle, now, MAX_STEPS)) > 0
    )


def _measured_boiler_day_kwh(coordinator: Any, now: datetime) -> list[float]:
    """Electric kWh of each complete boiler-role day before today, oldest first.

    A day counts only with a full-coverage boiler series; the legionella run
    days are left out (their extra energy is planned separately). Never raises.
    """
    tz = dt_util.DEFAULT_TIME_ZONE
    try:
        skip = window_dates(getattr(_tracker(coordinator), "windows", None), tz)
        out: list[float] = []
        for record in learned_days(coordinator, before=now.astimezone(tz).date()):
            series = (getattr(record, "role_kwh", None) or {}).get("boiler")
            count = int(getattr(record, "interval_count", 0) or 0)
            if not series or count <= 0 or getattr(record, "day", None) in skip:
                continue
            values = [
                float(v)
                for v in series[:count]
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
            ]
            if len(values) >= BOILER_DRAW_MIN_DAY_COVERAGE * count:
                out.append(sum(values) * count / len(values))
        return out
    except Exception:
        _LOGGER.debug("Boiler measured days failed", exc_info=True)
        return []


@dataclass(frozen=True)
class BoilerDrawDetail:
    """Thermal draw with its basis and the electric figure it came from."""

    draw_th: float
    source: str
    days: int
    #: Measured/learned electric kWh per day, ``None`` for the ``default`` source.
    kwh_el: float | None
    #: ``lp_consistent`` or ``reference_cop``.
    conversion: str
    #: Thermal kWh per electric kWh used for the conversion.
    factor: float
    #: Standing loss of the tank (kWh thermal per day) taken off the draw.
    loss_th_day: float = 0.0


def _boiler_lp_thermal_factor(coordinator: Any, volume: float) -> float | None:
    """Thermal kWh per electric kWh the LP uses, ``None`` without a learned rate.

    Same formula as ``ems/assets/boiler_buffer.py``: ``volume * WATER_KWH_PER_L_K
    / heat_kwh_el_per_k``.
    """
    rate = _learned_boiler_thermal(coordinator)[0]
    if rate is None or rate <= 0 or volume <= 0:
        return None
    return (volume * WATER_KWH_PER_L_K) / rate


def _boiler_draw_detail(
    coordinator: Any,
    t_min: float,
    t_max: float,
    volume: float,
    now: datetime | None = None,
) -> BoilerDrawDetail:
    """Thermal draw per day with its basis (see ``_boiler_draw_estimate``)."""
    learned = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = learned.get("device_demand") if isinstance(learned, dict) else None
    boiler = entry.get("boiler") if isinstance(entry, dict) else None
    boiler = boiler if isinstance(boiler, dict) else {}
    config = getattr(coordinator, "config", None)
    resolved = resolve_device_demand(
        "boiler",
        getattr(config, "boiler_kwh_day_override", None),
        boiler.get("kwh_per_day"),
        boiler.get("confidence"),
    )
    kwh_el, source, days = resolved.value, resolved.source, 0
    t_amb = boiler_ambient_c(coordinator)
    cop_ref = cop_heating(t_amb, DEFAULT_COP_HEATING)
    if source not in (SOURCE_OVERRIDE, SOURCE_LEARNED):
        measured = _measured_boiler_day_kwh(coordinator, now or dt_util.utcnow())
        if not measured:
            return BoilerDrawDetail(
                BOILER_DAILY_DRAW_KWH_TH, "default", 0, None, "reference_cop", cop_ref
            )
        kwh_el, source, days = statistics.median(measured), "median", len(measured)
    factor, conversion = cop_ref, "reference_cop"
    if getattr(config, "boiler_draw_lp_consistent", DEFAULT_BOILER_DRAW_LP_CONSISTENT):
        lp_factor = _boiler_lp_thermal_factor(coordinator, volume)
        if lp_factor is not None:
            factor, conversion = lp_factor, "lp_consistent"
    t_ref = (t_min + t_max) / 2
    loss_th_day = (
        BOILER_LOSS_PER_STEP * (t_ref - t_amb) * volume * WATER_KWH_PER_L_K * 96
    )
    draw = max(
        BOILER_DRAW_TH_FLOOR_KWH,
        min(BOILER_DRAW_TH_CAP_KWH, kwh_el * factor - loss_th_day),
    )
    return BoilerDrawDetail(draw, source, days, kwh_el, conversion, factor, loss_th_day)


def _boiler_draw_estimate(
    coordinator: Any,
    t_min: float,
    t_max: float,
    volume: float,
    now: datetime | None = None,
) -> tuple[float, str, int]:
    """Thermal draw per day with its basis: ``(kWh_th, source, days_used)``.

    Source ``override`` or ``learned`` (a confident demand), else ``median``
    (median of the complete boiler-role days, any count above zero, so also
    below 7 days), else ``default`` (the fixed constant, no day available).
    The electric kWh per day is turned into thermal energy, minus the standing
    loss of the tank at the mean setpoint, and clamped to the floor and cap.
    With option ``boiler_draw_lp_consistent`` (default on) and a learned heat
    rate the factor is the LP's own thermal kWh per electric kWh, so the LP
    spends ``(draw + loss) / factor`` = the measured electric kWh again; else
    the reference heating COP is used. A clamp by floor or cap breaks that
    equality. The floor keeps the tank from running cold; ``t_min`` stays a
    hard constraint in the LP.
    """
    detail = _boiler_draw_detail(coordinator, t_min, t_max, volume, now)
    return detail.draw_th, detail.source, detail.days


def _boiler_daily_draw_th(
    coordinator: Any,
    t_min: float,
    t_max: float,
    volume: float,
    now: datetime | None = None,
) -> float:
    """Thermal draw per day (see ``_boiler_draw_estimate``)."""
    return _boiler_draw_estimate(coordinator, t_min, t_max, volume, now)[0]


def _learned_heat_pump_kw(coordinator: Any) -> float | None:
    """Learned heat-pump level (kW) of the boiler, ``None`` when unknown."""
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = extra.get(BOILER_POWER_LEVELS_KEY) if isinstance(extra, dict) else None
    value = entry.get("heat_pump_kw") if isinstance(entry, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def learned_legionella_kwh(coordinator: Any) -> float | None:
    """Learned electric energy (kWh) of a legionella cycle, ``None`` when unknown."""
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = (
        extra.get(BOILER_LEGIONELLA_LEARNED_KEY) if isinstance(extra, dict) else None
    )
    value = entry.get("kwh") if isinstance(entry, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return min(
        max(float(value), BOILER_LEGIONELLA_LEARNED_MIN_KWH),
        BOILER_LEGIONELLA_LEARNED_MAX_KWH,
    )


def legionella_extra_kwh(coordinator: Any) -> float:
    """Planned electric legionella energy: learned when known, else the default."""
    learned = learned_legionella_kwh(coordinator)
    return BOILER_LEGIONELLA_EXTRA_KWH if learned is None else learned


def _learned_element_peak_kw(coordinator: Any) -> float | None:
    """Measured element peak (kW) of the boiler, ``None`` when unknown."""
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = extra.get(BOILER_POWER_LEVELS_KEY) if isinstance(extra, dict) else None
    value = entry.get("element_peak_kw") if isinstance(entry, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def _note_peak_cap_dropped(coordinator: Any, dropped: bool) -> None:
    """Remember for the plan report that the measured-peak cap was dropped."""
    with contextlib.suppress(AttributeError):
        coordinator._boiler_peak_cap_dropped = dropped


def effective_boiler_power(
    power: float, peak: float | None, hp_kw: float | None
) -> float:
    """``min(power, peak)`` when the peak is above the heat-pump level, else ``power``.

    A peak at or below the learned heat-pump level means the element was never
    seen and is ignored; no peak or a peak at or above ``power`` keeps ``power``.
    """
    if peak is None or peak >= power:
        return power
    if hp_kw is not None and peak <= hp_kw:
        return power
    return peak


def boiler_effective_power_kw(coordinator: Any, power: float) -> float:
    """``min(configured maximum, measured element peak)`` for planning.

    The measured peak counts only when it is above the learned heat-pump level
    (a peak at heat-pump level means the element was never seen). The option
    itself is never changed.
    """
    return effective_boiler_power(
        power,
        _learned_element_peak_kw(coordinator),
        _learned_heat_pump_kw(coordinator),
    )


def _learned_boiler_thermal(coordinator: Any) -> tuple[float | None, float | None]:
    """Learned ``(heat_kwh_el_per_k, loss_per_step)``, each ``None`` when unknown.

    A stored value is clamped to its physical bounds again here, so a hand-edited
    or older state cannot push the model outside them.
    """
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = extra.get(BOILER_THERMAL_KEY) if isinstance(extra, dict) else None
    entry = entry if isinstance(entry, dict) else {}

    def pick(key: str, lo: float, hi: float) -> float | None:
        value = entry.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return min(hi, max(lo, float(value))) if math.isfinite(value) else None

    return (
        pick(
            "heat_kwh_el_per_k",
            BOILER_HEAT_KWH_EL_PER_K_MIN,
            BOILER_HEAT_KWH_EL_PER_K_MAX,
        ),
        pick("loss_per_step", BOILER_LOSS_PER_STEP_MIN, BOILER_LOSS_PER_STEP_MAX),
    )


def _boiler_comfort_target(
    options: Mapping[str, Any], t_min: float, t_max: float
) -> float | None:
    """Explicit comfort target for the LP, or ``None`` for the plain band.

    The derived default (midpoint of min and max), an invalid value or a
    comfort outside the planned band gives ``None``: the plan is then exactly
    the pre-comfort plan.
    """
    resolved = resolve_boiler_comfort(options)
    if resolved.error is not None:
        return None
    comfort = resolved.comfort_c
    if abs(comfort - derive_comfort_c(resolved.min_c, resolved.max_c)) < 1e-9:
        return None
    if not t_min <= comfort <= t_max:
        return None
    return comfort


def boiler_ambient_c(coordinator: Any) -> float:
    """Ambient temperature around the tank (degrees C), the one source for the runner.

    A sensed or configured ``coordinator.boiler_ambient_c`` wins when it is a
    finite number within [-30, 45]; anything else (missing, bool, NaN, out of
    range) falls back to ``BOILER_AMBIENT_C``.
    """
    value = getattr(coordinator, "boiler_ambient_c", None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return BOILER_AMBIENT_C
    if not math.isfinite(value) or not -30.0 <= value <= 45.0:
        return BOILER_AMBIENT_C
    return float(value)


def _band_cop_by_step(
    coordinator: Any,
    volume: float,
    t_min: float,
    t_max: float,
    t_amb: float,
    horizon_steps: int,
) -> tuple[float, ...] | None:
    """Effective COP per step from the learned band heat-up data, else ``None``.

    The band of the planning reference water temperature (midpoint of the band)
    is used: ``high`` at or above ``BOILER_EFFICIENT_BAND_C``, else ``low``.
    Needs a confident value for that band; without it the plan keeps the
    ambient COP (``None``). The COP is simulated-research based, so
    ``band_cop`` keeps conservative bounds.
    """
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = extra.get(BOILER_HEATUP_BANDS_KEY) if isinstance(extra, dict) else None
    if not isinstance(entry, dict):
        return None
    name = "high" if (t_min + t_max) / 2 >= BOILER_EFFICIENT_BAND_C else "low"
    band = entry.get(name)
    if not isinstance(band, dict):
        return None
    value, conf = _num(band.get("heat_kwh_el_per_k")), _num(band.get("confidence"))
    if value is None or value <= 0 or conf is None:
        return None
    if conf < BOILER_ABOVE_BAND_MIN_CONFIDENCE:
        return None
    cop = band_cop(value, volume, cop_heating(t_amb, DEFAULT_COP_HEATING))
    return (cop,) * horizon_steps


def _learned_above_band_factor(coordinator: Any) -> float | None:
    """Learned extra electricity share per K above the band, else ``None``.

    ``high / low - 1`` of the learned band heat-up values, clamped to [0, 1];
    ``None`` unless both values exist with enough confidence.
    """
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    entry = extra.get(BOILER_HEATUP_BANDS_KEY) if isinstance(extra, dict) else None
    if not isinstance(entry, dict):
        return None
    values = []
    for name in ("low", "high"):
        band = entry.get(name)
        if not isinstance(band, dict):
            return None
        value, conf = _num(band.get("heat_kwh_el_per_k")), _num(band.get("confidence"))
        if value is None or value <= 0 or conf is None:
            return None
        if conf < BOILER_ABOVE_BAND_MIN_CONFIDENCE:
            return None
        values.append(value)
    return min(1.0, max(0.0, values[1] / values[0] - 1))


_last_draw_summary: dict[str, Any] = {}
#: One sample date per day type (a Monday and a Saturday) for typed profiles.
_DAY_TYPE_SAMPLES = {
    "workday": date(2000, 1, 3),
    "weekend": date(2000, 1, 1),
}
#: Local days of boiler energy decomposition kept in memory.
BOILER_DECOMPOSITION_DAYS = 8


def _local_slot(now: datetime) -> int:
    local = now.astimezone(dt_util.DEFAULT_TIME_ZONE)
    return local.hour * 4 + local.minute // 15


def _boiler_draw_profile(
    coordinator: Any, daily_draw: float, now: datetime
) -> tuple[BoilerDrawProfile, dict[str, BoilerDrawProfile]]:
    """Learned per-quarter draw, flat on any failure; records a summary.

    Returns the profile of the day ``now`` falls on and a profile per day type
    (workday, weekend), so a horizon that crosses midnight picks the type per
    step. Each typed profile falls back to the pooled one on thin history.
    """
    tz = dt_util.DEFAULT_TIME_ZONE
    today = now.astimezone(tz).date()
    try:
        days = list(learned_days(coordinator, before=today))
        skip = window_dates(getattr(_tracker(coordinator), "windows", None), tz)
        by_type = {
            kind: build_draw_profile(days, daily_draw, skip, plan_day=sample)
            for kind, sample in _DAY_TYPE_SAMPLES.items()
        }
        profile = by_type[draw_day_type_of(today)]
    except Exception:
        _LOGGER.debug("Boiler draw profile failed", exc_info=True)
        profile = build_draw_profile((), daily_draw)
        by_type = dict.fromkeys(_DAY_TYPE_SAMPLES, profile)
    _last_draw_summary.clear()
    _last_draw_summary.update(
        source=profile.source,
        days_used=profile.days_used,
        day_type=profile.day_type,
        daily_draw_kwh_th=round(sum(profile.draw), 3),
        peak_quarter_kwh_th=round(max(profile.draw), 4),
    )
    return profile, by_type


def _boiler_step_draw(
    by_type: Mapping[str, BoilerDrawProfile], now: datetime, steps: int
) -> list[float]:
    """Draw per quarter step, the day type taken from each step's local date."""
    tz = dt_util.DEFAULT_TIME_ZONE
    start = now.astimezone(tz)
    slot0 = _local_slot(now)
    out: list[float] = []
    for i in range(steps):
        kind = draw_day_type_of((start + timedelta(minutes=15 * i)).date())
        draw = by_type[kind].draw
        out.append(draw[(slot0 + i) % len(draw)])
    return out


#: Mode: shadow. The plan-error correction is computed and reported in the
#: boiler plan diagnostics, but the planner keeps the uncorrected draw profile
#: and heat-up rate until this is switched on.
BOILER_ERROR_FEEDBACK_APPLY = False


def _boiler_error_feedback(
    coordinator: Any,
    by_type: dict[str, BoilerDrawProfile],
    learned_heat: float | None,
) -> tuple[dict[str, BoilerDrawProfile], float | None]:
    """Draw profiles and heat-up rate after the damped plan-error correction.

    The correction comes from the stored plan-error days (zero with too few
    samples) and is recorded in the draw summary. Shadow mode returns the
    inputs unchanged. The day type stays per step: each typed profile gets the
    correction of its own type. Never raises.
    """
    try:
        store = getattr(coordinator, "boiler_plan_error_store", None)
        corr = boiler_error_correction(getattr(store, "days", None))
    except Exception:
        _LOGGER.debug("Boiler error feedback failed", exc_info=True)
        return by_type, learned_heat
    apply = BOILER_ERROR_FEEDBACK_APPLY is True
    _last_draw_summary["error_feedback"] = corr.summary() | {
        "mode": "applied" if apply else "shadow",
        "applied": apply,
    }
    if not apply:
        return by_type, learned_heat
    fixed = {
        kind: apply_band_correction(profile, corr.draw.get(kind, ()))
        for kind, profile in by_type.items()
    }
    return fixed, apply_heat_correction(learned_heat, corr.heat)


def boiler_draw_profile_summary() -> dict[str, Any]:
    """Copy of the last draw profile summary (source learned or flat)."""
    return dict(_last_draw_summary) if _last_draw_summary else {"source": None}


#: Plan steps (2 h) with the upper band released while a legionella run is open.
BOILER_LEGIONELLA_RELEASE_STEPS = 8


def _boiler_build(
    coordinator: Any,
    options: Mapping[str, Any],
    horizon_steps: int,
    now: datetime | None = None,
    note: bool = True,
) -> tuple[str, BoilerInputs | None]:
    """Planning state and, only when ``active``, the buffer inputs. Never raises.

    ``note`` False (the state probe) leaves the plan report's cap marker alone.
    """
    global _boiler_invalid_logged, _boiler_no_signal_logged
    if options.get(CONF_BOILER_PLANNING_ENABLED, False) is not True:
        return BOILER_STATE_OFF, None
    power = _boiler_number(
        options.get(CONF_BOILER_POWER_MAX_KW, DEFAULT_BOILER_POWER_MAX_KW),
        MIN_BOILER_POWER_MAX_KW,
        MAX_BOILER_POWER_MAX_KW,
    )
    volume = _boiler_number(
        options.get(CONF_BOILER_VOLUME_L, DEFAULT_BOILER_VOLUME_L),
        MIN_BOILER_VOLUME_L,
        MAX_BOILER_VOLUME_L,
    )
    t_min = _boiler_number(
        options.get(CONF_BOILER_T_MIN_C, DEFAULT_BOILER_T_MIN_C),
        MIN_BOILER_TEMP_C,
        MAX_BOILER_TEMP_C,
    )
    t_max = _boiler_number(
        options.get(CONF_BOILER_T_MAX_C, DEFAULT_BOILER_T_MAX_C),
        MIN_BOILER_TEMP_C,
        MAX_BOILER_TEMP_C,
    )
    if t_max is not None:
        # A stored value above the device maximum (e.g. the old default 65)
        # is planned with the device maximum; the stored option is untouched.
        t_max = min(t_max, BOILER_SETPOINT_MAX_C)
    if (
        power is None
        or volume is None
        or t_min is None
        or t_max is None
        or t_min > t_max
    ):
        if not _boiler_invalid_logged:
            _boiler_invalid_logged = True
            _LOGGER.info("Boiler planning is on but its options are invalid")
        return BOILER_STATE_INVALID_OPTIONS, None
    boiler_entity = options.get(CONF_BOILER_TEMPERATURE_ENTITY)
    start = _temperature(coordinator, boiler_entity, bounds=BOILER_TEMP_RANGE_C)
    if start is not None and isinstance(
        getattr(coordinator, "boiler_temp_filter", None), BoilerTempFilter
    ):
        # The coordinator's single filter drops a lone false reading.
        start = _boiler_number(
            coordinator.filtered_boiler_temp_c(boiler_entity),
            *BOILER_TEMP_RANGE_C,
        )
    if start is None:
        if not _boiler_no_signal_logged:
            _boiler_no_signal_logged = True
            _LOGGER.info("Boiler planning is on but no temperature reading exists")
        return BOILER_STATE_NO_SIGNAL, None
    if now is None:
        now = dt_util.utcnow()
    # Per-step thermal draw: the daily draw plus the run's extra energy on the
    # due day. The reachability check sees the same draw as the LP.
    detail = _boiler_draw_detail(coordinator, t_min, t_max, volume, now)
    daily_draw = detail.draw_th
    _profile, profiles_by_type = _boiler_draw_profile(coordinator, daily_draw, now)
    _last_draw_summary.update(
        basis=detail.source,
        basis_days=detail.days,
        learned_draw_kwh_el=(
            None if detail.kwh_el is None else round(detail.kwh_el, 3)
        ),
        conversion=detail.conversion,
        conversion_factor=detail.factor,
        conversion_loss_th_day=detail.loss_th_day,
    )
    learned_heat, learned_loss = _learned_boiler_thermal(coordinator)
    profiles_by_type, learned_heat = _boiler_error_feedback(
        coordinator, profiles_by_type, learned_heat
    )
    full = _boiler_step_draw(
        profiles_by_type, now, horizon_steps + BOILER_LEGIONELLA_CHECK_STEPS
    )
    draw = full[:horizon_steps]
    due_steps = _legionella_due_steps(
        _tracker(coordinator).last_cycle, now, horizon_steps
    )
    loss_per_step = BOILER_LOSS_PER_STEP if learned_loss is None else learned_loss
    t_amb = boiler_ambient_c(coordinator)
    cop_steps = _band_cop_by_step(
        coordinator, volume, t_min, t_max, t_amb, horizon_steps
    )

    # The boiler runs its own legionella cycle: the EMS plans no heat-up to 60 C
    # and no element steps. The learned (else default) extra energy of the
    # predicted cycle is only expected load on the due day, spread over its
    # steps, without a temperature constraint.
    configured_power = power
    power = boiler_effective_power_kw(coordinator, configured_power)
    if note:
        _note_peak_cap_dropped(coordinator, False)
    expected = [0.0] * horizon_steps
    if len(due_steps) > 0:
        # Electric kWh -> thermal draw at the planning COP, so the LP counts
        # exactly the expected electric energy on those steps.
        cop_ref = cop_heating(t_amb, DEFAULT_COP_HEATING)
        share = legionella_extra_kwh(coordinator) * cop_ref / len(due_steps)
        for i in due_steps:
            expected[i] = share
    draw = [d + e for d, e in zip(draw, expected, strict=True)]
    hp_kw = _learned_heat_pump_kw(coordinator)
    by_power = (
        None
        if hp_kw is None and power == configured_power
        else tuple(
            power if hp_kw is None or i in due_steps else min(power, hp_kw)
            for i in range(horizon_steps)
        )
    )
    return BOILER_STATE_ACTIVE, BoilerInputs(
        power_max_kw=power,
        volume_l=volume,
        t_min_c=t_min,
        t_max_c=t_max,
        start_temp_c=start,
        loss_per_step=loss_per_step,
        t_amb_c=(t_amb,) * horizon_steps,
        cop_by_step=cop_steps,
        draw_kwh_th=tuple(draw),
        legionella_min_c=BOILER_LEGIONELLA_MIN_C,
        legionella_by_step=None,
        power_max_kw_by_step=by_power,
        heat_kwh_el_per_k=learned_heat,
        above_band_factor=_learned_above_band_factor(coordinator),
        t_comfort_c=_boiler_comfort_target(options, t_min, t_max),
        legionella_expected_kwh=tuple(expected) if len(due_steps) > 0 else (),
        legionella_expected_source=(
            "default" if learned_legionella_kwh(coordinator) is None else "learned"
        ),
        band_release_steps=(
            min(BOILER_LEGIONELLA_RELEASE_STEPS, horizon_steps)
            if _tracker(coordinator).run_open is True
            else 0
        ),
    )


def boiler_energy_decomposition(
    inputs: BoilerInputs, kw: Sequence[float], step_h: float, steps: int = 96
) -> dict[str, Any]:
    """Planned boiler electricity split into its parts (kWh_el), first ``steps``.

    Every step obeys the LP's own balance ``eff * kW * h = dT * C + draw +
    loss``, so dividing each term by that step's efficiency gives electric
    kWh that add up to the planned kWh. The efficiency per step is the one the
    LP uses: the learned heat-pump rate or the COP on normal steps, the
    resistive element (``BOILER_ELEMENT_EFFICIENCY`` = 1.0) on the legionella
    heat-up steps. Components: ``draw``, ``losses``, ``heat_up`` (storage
    change on normal steps; also absorbs what the step model leaves out, such
    as the above-band share) and ``legionella_extra`` (storage change on the
    element steps, the heat-up to 60 C, counted once and not as a draw).
    Never raises; ``None`` when the plan cannot be decomposed.
    """
    try:
        n = min(steps, len(kw), len(inputs.draw_kwh_th), len(inputs.t_amb_c))
        cap = inputs.volume_l * WATER_KWH_PER_L_K
        temp = inputs.start_temp_c
        draw_el = loss_el = extra = planned = element = 0.0
        expected = tuple(getattr(inputs, "legionella_expected_kwh", ()) or ())
        for k in range(n):
            power = max(0.0, float(kw[k]))
            cold = step_temperature(inputs, k, temp, 0.0, step_h)
            one = step_temperature(inputs, k, temp, 1.0, step_h)
            eff = (one - cold) * cap / step_h
            nxt = step_temperature(inputs, k, temp, power, step_h)
            loss = inputs.loss_per_step * (temp - inputs.t_amb_c[k]) * cap
            if eff > 1e-9:
                exp_k = expected[k] if k < len(expected) else 0.0
                draw_el += (inputs.draw_kwh_th[k] - exp_k) / eff
                extra += exp_k / eff
                loss_el += loss / eff
                if k in inputs.element_steps:
                    extra += (nxt - temp) * cap / eff
            planned += power * step_h
            if k in inputs.element_steps:
                element += power * step_h
            temp = nxt
        heat_up = planned - draw_el - loss_el - extra  # residual keeps the sum
        return {
            "steps": n,
            "planned_kwh": round(planned, 3),
            "draw_kwh_el": round(draw_el, 3),
            "losses_kwh_el": round(loss_el, 3),
            "heat_up_kwh_el": round(heat_up, 3),
            "legionella_extra_kwh_el": round(extra, 3),
            "element_kwh_el": round(element, 3),
            "heat_pump_kwh_el": round(planned - element, 3),
            "legionella_efficiency": BOILER_ELEMENT_EFFICIENCY,
            "legionella_expected_source": getattr(
                inputs, "legionella_expected_source", None
            ),
        }
    except Exception:
        _LOGGER.debug("Boiler energy decomposition failed", exc_info=True)
        return {}


def boiler_planning_state(coordinator: Any, options: Mapping[str, Any]) -> str:
    """Why boiler planning is on or off (off, invalid_options, ...)."""
    return _boiler_build(coordinator, options, 1, note=False)[0]


def _last_cycle_planned_by_ems(tracker: LegionellaTracker) -> bool | None:
    """Attribution of the window that starts at ``last_cycle``; None if unknown."""
    last = tracker.last_cycle
    if last is None:
        return None
    for window in reversed(tracker.windows):
        if window.get("start") == last.isoformat():
            return window_planned_by_ems(window)
    return None


def boiler_legionella_report(
    coordinator: Any, options: Mapping[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """Last cycle, next due and the planned step. Read only."""
    now = now or dt_util.utcnow()
    inputs = _boiler_build(coordinator, options, MAX_STEPS, now)[1]
    last = _tracker(coordinator).last_cycle
    due = next_cycle_due(last)
    return {
        "last_cycle": last.isoformat() if last else None,
        "next_due": due.isoformat() if due else None,
        "peak_c": _tracker(coordinator).peak_c,
        "window_count": len(_tracker(coordinator).windows),
        "planned_by_ems": _last_cycle_planned_by_ems(_tracker(coordinator)),
        "cycles": [
            {**w, "planned_by_ems": window_planned_by_ems(w)}
            for w in _tracker(coordinator).windows
        ],
        "by_step": inputs.legionella_by_step if inputs else None,
        "extra_kwh": {
            "learned": learned_legionella_kwh(coordinator),
            "default": BOILER_LEGIONELLA_EXTRA_KWH,
            "used": legionella_extra_kwh(coordinator),
        },
    }


def boiler_from_options(
    coordinator: Any,
    options: Mapping[str, Any],
    horizon_steps: int = MAX_STEPS,
    now: datetime | None = None,
) -> BoilerInputs | None:
    """Boiler buffer inputs; ``None`` unless planning is on, the options are valid
    and a real temperature reading exists.

    Never raises. An invalid value or a missing reading logs one INFO line per
    process (no entity id). The temperature entity is required for planning:
    there is no default start temperature, so an unreadable sensor means no LP
    boiler load and no write intent.
    """
    return _boiler_build(coordinator, options, horizon_steps, now)[1]


def observed_outdoor_c(coordinator: Any, options: Mapping[str, Any]) -> float | None:
    """Observed outdoor temperature: airco outdoor entity, else the weather entity."""
    entity = options.get(CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY) or options.get(
        CONF_WEATHER_ENTITY
    )
    return _temperature(coordinator, entity)


def observed_indoor_c(coordinator: Any, options: Mapping[str, Any]) -> float | None:
    """Observed indoor temperature from the airco indoor entity, else ``None``."""
    return _temperature(coordinator, options.get(CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY))


def _learned_entry(entry: Any) -> Mapping[str, Any] | None:
    """The entry when a mapping with status learned or last_trusted, else None."""
    if isinstance(entry, Mapping) and entry.get("status") in (
        "learned",
        "last_trusted",
    ):
        return entry
    return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def learned_airco_params(
    thermal: Any,
) -> tuple[dict[str, float] | None, CopParams | None, CopParams | None]:
    """Validated ``(abc, cop_heating, cop_cooling)`` from ``ems_learned.thermal``.

    Each part is ``None`` (constants / priors stay) when absent, not
    ``learned`` or invalid. Layout: see ``ems/forecast/cop_learn.py``.
    """
    if not isinstance(thermal, Mapping):
        return None, None, None
    abc = None
    rc = _learned_entry(thermal.get("rc"))
    if rc is not None:
        a, b, c = (_num(rc.get(k)) for k in "abc")
        if (
            None not in (a, b, c)
            and AIRCO_LEARNED_A_MIN <= a <= AIRCO_LEARNED_A_MAX
            and b > 0
        ):
            abc = {"a": a, "b": b, "c": c}
    cop = thermal.get("cop")
    modes: list[CopParams | None] = []
    for mode in ("heating", "cooling"):
        entry = _learned_entry(cop.get(mode)) if isinstance(cop, Mapping) else None
        c0 = None if entry is None else _num(entry.get("c0"))
        c1 = None if entry is None else _num(entry.get("c1"))
        wrong_sign = c1 is not None and (c1 < 0 if mode == "heating" else c1 > 0)
        ok = c0 is not None and c1 is not None and not wrong_sign
        modes.append(CopParams(c0, c1) if ok else None)
    return abc, modes[0], modes[1]


def airco_planning_state(coordinator: Any, options: Mapping[str, Any]) -> str:
    """Why airco planning is on or off (off, no_outdoor_signal, ...)."""
    if options.get(CONF_AIRCO_PLANNING_ENABLED, False) is not True:
        return "off"
    if (
        _temperature(coordinator, options.get(CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY))
        is None
    ):
        return "no_outdoor_signal"
    if observed_indoor_c(coordinator, options) is None:
        return "no_indoor_signal"
    return "active"


def _airco_units(
    airco: AircoInputs | None, options: Mapping[str, Any]
) -> tuple[AircoInputs, ...]:
    """One ``AircoInputs`` per configured airco unit (shared room readings).

    Fewer than two units keeps the single-airco path (``()``).
    """
    if airco is None:
        return ()
    count = len(dict.fromkeys(read_airco_devices(options)))
    return (airco,) * count if count > 1 else ()


def airco_from_options(
    coordinator: Any,
    options: Mapping[str, Any],
    horizon_steps: int = MAX_STEPS,
    *,
    now: datetime | None = None,
    weather: Any = None,
    room: Room | None = None,
    step_times: Sequence[datetime] | None = None,
    tz: Any = None,
    shadow: bool = False,
) -> AircoInputs | None:
    """Local airco inputs; ``None`` when off or a real reading is missing.

    ``shadow=True`` skips only the ``airco_planning_enabled`` check (read-only
    diagnostics; the result never feeds the LP or a write).

    With ``room`` the start temperature is that room's external sensor, else
    its internal sensor (``None`` when neither is readable), and ``step_times``
    gives the per-step comfort band from ``room_band``; the outdoor series
    stays the shared one. Without ``room`` the house-wide indoor sensor is used.

    Both the outdoor and the indoor temperature must be readable: there is no
    default indoor start temperature, so an unreadable indoor sensor means no
    LP airco load and no write intent.

    The outdoor series is the one current reading repeated for every horizon
    step, unless ``weather`` (the runtime weather state) and ``now`` are given
    and ``select_weather`` picks a series; that series then replaces the
    repeated reading and ``weather.status`` is updated. No network. An unreadable
    outdoor entity logs one INFO line per process, without the entity id.
    """
    global _airco_unreadable_logged, _airco_no_indoor_logged
    if not shadow and options.get(CONF_AIRCO_PLANNING_ENABLED, False) is not True:
        return None
    outdoor = _temperature(
        coordinator, options.get(CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY)
    )
    if outdoor is None:
        if not _airco_unreadable_logged:
            _airco_unreadable_logged = True
            _LOGGER.info(
                "Airco planning is on but the outdoor temperature is unreadable"
            )
        return None
    band: dict[str, Any] = {}
    if room is not None:
        indoor = _temperature(coordinator, room.temperature_sensor)
        if indoor is None:
            indoor = _temperature(coordinator, room.internal_sensor)
        if indoor is not None and step_times:
            presence = _room_presence(coordinator, room)
            steps = room_band(room, step_times[:horizon_steps], presence, tz)
            band = {
                "t_min_c": tuple(lo for lo, _ in steps),
                "t_max_c": tuple(hi for _, hi in steps),
            }
    else:
        indoor = _temperature(
            coordinator, options.get(CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY)
        )
    if indoor is None:
        if not _airco_no_indoor_logged:
            _airco_no_indoor_logged = True
            _LOGGER.info(
                "Airco planning is on but the indoor temperature is unreadable"
            )
        return None
    thermal = getattr(getattr(coordinator, "ems_learned", None), "thermal", None)
    abc, cop_heating, cop_cooling = learned_airco_params(thermal)
    t_out_c = (outdoor,) * horizon_steps
    if weather is not None and now is not None:
        try:
            # Step 0 must be the quarter the bridge starts at: its floor.
            start = _quarter_floor(now)
            selection = select_weather(
                start,
                horizon_steps,
                current_c=outdoor,
                **select_inputs(coordinator, weather, start),
            )
            if selection is not None and len(selection.temperature_c) == horizon_steps:
                t_out_c = tuple(selection.temperature_c)
                weather.status = selection.status
        except Exception:
            _LOGGER.debug("Weather selection failed", exc_info=True)
    return AircoInputs(
        t_out_c=t_out_c,
        start_temp_c=indoor,
        power_max_kw=float(
            options.get(CONF_AIRCO_POWER_MAX_KW, DEFAULT_AIRCO_POWER_MAX_KW)
        ),
        heat_below_c=float(
            options.get(CONF_AIRCO_HEAT_BELOW_C, DEFAULT_AIRCO_HEAT_BELOW_C)
        ),
        cool_above_c=float(
            options.get(CONF_AIRCO_COOL_ABOVE_C, DEFAULT_AIRCO_COOL_ABOVE_C)
        ),
        thermal=abc,
        cop_heating=cop_heating,
        cop_cooling=cop_cooling,
        **band,
    )


def _room_presence(coordinator: Any, room: Room) -> Any:
    """State string of the room's presence sensor, ``None`` when unreadable."""
    if not room.presence_sensor:
        return None
    try:
        state = coordinator.hass.states.get(room.presence_sensor)
        return None if state is None else state.state
    except Exception:
        return None


def _read_room_observation(hass: Any, entity: str) -> RoomObservation:
    """The climate entity's ``hvac_mode`` (its state) and ``temperature``."""
    try:
        return observation_from_state(hass.states.get(entity))
    except Exception:
        return RoomObservation()


def _rooms_configured(options: Mapping[str, Any]) -> bool:
    """True when the ``rooms`` option holds at least one usable room."""
    raw = options.get(CONF_ROOMS)
    return isinstance(raw, (list, tuple)) and any(
        validate_room(entry) is not None for entry in raw
    )


def airco_room_inputs(
    coordinator: Any,
    options: Mapping[str, Any],
    horizon_steps: int = MAX_STEPS,
    *,
    now: datetime | None = None,
    weather: Any = None,
    step_times: Sequence[datetime] | None = None,
    tz: Any = None,
) -> tuple[tuple[str, AircoInputs], ...]:
    """``(room id, AircoInputs)`` per planned room, in room order.

    Only with a configured ``rooms`` option; fallback rooms (the old
    house-wide sensors) return ``()`` and keep the single-input path. Rooms of
    stage ``off`` and rooms without a readable temperature are skipped.
    """
    if not _rooms_configured(options):
        return ()
    out: list[tuple[str, AircoInputs]] = []
    for room in read_rooms(options):
        if room.stage == "off":
            continue
        inputs = airco_from_options(
            coordinator,
            options,
            horizon_steps,
            now=now,
            weather=weather,
            room=room,
            step_times=step_times,
            tz=tz,
        )
        if inputs is not None:
            out.append((room.id, inputs))
    return tuple(out)


@dataclass(frozen=True)
class RoomShadow:
    """Read-only per-room diagnostics; never an LP input or a write intent."""

    room_id: str
    source: str  # "configured" or "legacy_fallback"
    stage: str
    start_temp_c: float | None = None
    band_min_c: float | None = None
    band_max_c: float | None = None
    planned_kw: float | None = None
    reason: str | None = None


def airco_room_shadow(
    coordinator: Any,
    options: Mapping[str, Any],
    *,
    now: datetime,
    tz: Any = None,
    planned_kw: Mapping[str, float] | None = None,
) -> tuple[RoomShadow, ...]:
    """One ``RoomShadow`` per room (legacy fallback rooms included).

    Reads sensors only. ``planned_kw`` is the room's executed LP load of the
    current quarter (``planned_kw`` maps room id to kW) and exists only while
    planning is on; with planning off it stays ``None``, never an estimate.
    ``reason`` is the blocker, ``planning_off`` while planning is off.
    """
    source = "configured" if _rooms_configured(options) else "legacy_fallback"
    planning_on = options.get(CONF_AIRCO_PLANNING_ENABLED, False) is True
    out: list[RoomShadow] = []
    for room in read_rooms(options):
        if room.stage == ROOM_STAGE_OFF:
            out.append(RoomShadow(room.id, source, room.stage, reason="stage_off"))
            continue
        inputs = airco_from_options(
            coordinator,
            options,
            1,
            room=room,
            step_times=[now],
            tz=tz,
            shadow=True,
        )
        if inputs is None:
            outdoor = _temperature(
                coordinator, options.get(CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY)
            )
            reason = "no_outdoor_signal" if outdoor is None else "no_indoor_signal"
            out.append(RoomShadow(room.id, source, room.stage, reason=reason))
            continue
        lo = inputs.t_min_c[0] if inputs.t_min_c else None
        hi = inputs.t_max_c[0] if inputs.t_max_c else None
        out.append(
            RoomShadow(
                room.id,
                source,
                room.stage,
                start_temp_c=inputs.start_temp_c,
                band_min_c=lo,
                band_max_c=hi,
                planned_kw=(planned_kw or {}).get(room.id) if planning_on else None,
                reason=None if planning_on else "planning_off",
            )
        )
    return tuple(out)


def airco_load_names(room_ids: Sequence[str]) -> dict[str, str]:
    """Room id -> LP load name, in planned order (``airco``, ``airco_2``, ...)."""
    return {rid: airco_load_name(i) for i, rid in enumerate(room_ids)}


# Neutral placeholder (import = export = market). Never a supplier assumption:
# used only for the display-only plan while tariffs are unconfirmed.
_UNCONFIRMED_PLACEHOLDER_RULES = TariffRules(
    energy_tax=0.0, purchase_margin=0.0, export_adjustment=0.0, vat=0.0
)
LOAD_SOURCE_LEARNED = "learned"
LOAD_SOURCE_LEGACY = "legacy"
LOAD_SOURCE_WEATHER = "weather"
PV_SOURCE_CORRECTED = "corrected"
PV_SOURCE_LEGACY = "legacy"
PRICE_SOURCE_SUPPLIER = "supplier"
PRICE_SOURCE_LOCAL = "local_forecast"
#: Committed-step samples older than this (against the newest) are dropped.
_SAMPLE_RETENTION = timedelta(days=3)


_EV_CONNECTED = frozenset(
    {
        "on",
        "connected",
        "plugged_in",
        "charging",
        "true",
        "awaiting_start",
        "ready_to_charge",
        "completed",
        "awaiting_authorization",
    }
)
_EV_DISCONNECTED = frozenset(
    {"off", "disconnected", "unplugged", "not_connected", "false"}
)
#: Status words that mean the sensor itself is faulty: unknown, no fallback.
_EV_STATUS_ERROR = frozenset({"error"})


def _ev_word(hass: Any, entity_id: Any) -> str:
    state = hass.states.get(entity_id)
    return str(getattr(state, "state", "") or "").strip().lower()


def _ev_running(hass: Any, entity_id: Any, word: str) -> dict[str, Any]:
    """``charging_now`` and ``running_since`` of the status entity's word."""
    if word == "awaiting_authorization":
        return {"awaiting_authorization": True}
    if word != "charging":
        return {}
    changed = getattr(hass.states.get(entity_id), "last_changed", None)
    return {
        "charging_now": True,
        "running_since": changed if isinstance(changed, datetime) else None,
    }


def ev_options(coordinator: Any) -> dict[str, Any]:
    """The entry's data and options merged (options win); read only."""
    entry = getattr(coordinator, "entry", None)
    return {**(entry.data or {}), **(entry.options or {})} if entry else {}


def _soc_max_age_s(options: Mapping[str, Any]) -> float:
    """The SoC age limit in seconds from the option (minutes); default 24 h."""
    raw = options.get(CONF_EV_SOC_MAX_AGE_MIN)
    try:
        minutes = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_PARKED_SOC_MAX_AGE_S
    if isinstance(raw, bool) or not math.isfinite(minutes) or minutes <= 0:
        return DEFAULT_PARKED_SOC_MAX_AGE_S
    return minutes * 60.0


def _read_entity(
    hass: Any,
    options: Mapping[str, Any],
    key: str,
    kind: str,
    now: datetime,
    max_age_s: float = DEFAULT_MAX_READING_AGE_S,
) -> tuple[float | None, str | None]:
    """One numeric EV sensor as ``(value, health)``; ``(None, None)`` if unset."""
    entity_id = options.get(key)
    if not entity_id:
        return None, None
    state = hass.states.get(entity_id)
    raw = getattr(state, "state", None)
    changed = getattr(state, "last_changed", None)
    health = assess_reading(
        raw,
        changed if isinstance(changed, datetime) else None,
        now,
        kind=kind,
        max_age_s=max_age_s,
    )
    if health != HEALTH_OK:
        return None, health
    value = float(raw)
    unit = (getattr(state, "attributes", None) or {}).get("unit_of_measurement")
    if kind == "power" and unit == "W":
        value /= 1000.0
    return value, health


def _car_charge_limit_pct(hass: Any, options: Mapping[str, Any]) -> float | None:
    """The car's own charge limit in percent, or None when unset or unreadable.

    A unit of ``%`` is taken as percent; without it a value in (0, 1] is a
    fraction. Values above 100 are clamped to 100; zero, negative, non-numeric
    and ``unavailable``/``unknown`` states are unreadable. Read-only.
    """
    entity_id = options.get("ev_charge_limit_entity")
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    raw = getattr(state, "state", None)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0.0:
        return None
    unit = (getattr(state, "attributes", None) or {}).get("unit_of_measurement")
    if unit != "%" and value <= 1.0:
        value *= 100.0
    return min(value, 100.0)


_SOC_AGE_UNIT_MIN = {"min": 1.0, "h": 60.0, "s": 1.0 / 60.0}


def _car_soc_age_min(
    hass: Any, options: Mapping[str, Any], now: datetime
) -> float | None:
    """Age in minutes from ``ev_soc_age_entity``, or None when unset/unusable.

    The state is an ISO timestamp (age = now - timestamp) or a non-negative
    number whose unit (``unit_of_measurement``) is min, h or s (default min).
    Unavailable, unparsable, naive or future values return None.
    """
    entity_id = options.get("ev_soc_age_entity")
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    raw = getattr(state, "state", None)
    if not isinstance(raw, str) or raw.strip().lower() in (
        "",
        "unknown",
        "unavailable",
    ):
        return None
    raw = raw.strip()
    try:
        minutes = float(raw)
    except ValueError:
        try:
            stamp = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if stamp.tzinfo is None:
            return None
        minutes = (now - stamp).total_seconds() / 60.0
    else:
        unit = getattr(state, "attributes", None)
        unit = unit.get("unit_of_measurement") if hasattr(unit, "get") else None
        factor = _SOC_AGE_UNIT_MIN.get(str(unit).strip().lower() if unit else "min")
        if factor is None:
            return None
        minutes *= factor
    if not math.isfinite(minutes) or minutes < 0:
        return None
    return round(minutes, 1)


def read_ev_state(
    hass: Any, options: Mapping[str, Any], now: datetime | None = None
) -> EvState:
    """Read the configured charger and car entities as plain values (no HA types).

    ``ev_state_entity`` is read first; ``ev_charger_entity`` is the fallback
    when it is unset or has no known word. A missing entity, ``unavailable``,
    ``unknown`` or any state that is not a known connected/disconnected word is
    unknown (``connected`` is None). The
    optional SoC, power and energy sensors carry a health (``ems.ev.health``).
    """
    now = now or datetime.now(UTC)
    soc, soc_health = _read_entity(
        hass, options, "ev_soc_entity", "soc", now, _soc_max_age_s(options)
    )
    soc_age_min = None
    soc_age_source = None
    soc_unchanged_min = None
    soc_id = options.get("ev_soc_entity")
    soc_changed = (
        getattr(hass.states.get(soc_id), "last_changed", None) if soc_id else None
    )
    if isinstance(soc_changed, datetime):
        soc_unchanged_min = round(
            max(0.0, (now - soc_changed).total_seconds()) / 60.0, 1
        )
    soc_raw = None
    if soc_health == HEALTH_STALE and soc_id:
        # Stale only by age: keep the plausible value for the session estimate.
        raw_state = hass.states.get(soc_id)
        raw_value = getattr(raw_state, "state", None)
        if assess_reading(raw_value, None, now, kind="soc") == HEALTH_OK:
            soc_raw = float(raw_value)
    if soc is not None:
        changed = soc_changed
        soc_age_min = _car_soc_age_min(hass, options, now)
        if soc_age_min is not None:
            soc_age_source = "car"
        elif isinstance(changed, datetime):
            soc_age_min = round(max(0.0, (now - changed).total_seconds()) / 60.0, 1)
            soc_age_source = "last_changed"
    power, power_health = _read_entity(hass, options, "ev_power_entity", "power", now)
    energy_id = usable_ev_energy_entity(hass, options.get("ev_energy_added_entity"))
    energy, energy_health = _read_entity(
        hass,
        {"ev_energy_added_entity": energy_id},
        "ev_energy_added_entity",
        "energy",
        now,
    )
    energy_changed = (
        getattr(hass.states.get(energy_id), "last_changed", None) if energy_id else None
    )
    plug_id = options.get("ev_plug_entity")
    plug_word = _ev_word(hass, plug_id) if plug_id else ""
    extra = {
        "plug_connected": (
            True
            if plug_word in _EV_CONNECTED
            else False
            if plug_word in _EV_DISCONNECTED
            else None
        ),
        "soc": soc,
        "soc_health": soc_health,
        "soc_age_min": soc_age_min,
        "soc_age_source": soc_age_source,
        "soc_unchanged_min": soc_unchanged_min,
        "soc_raw": soc_raw,
        "soc_changed_at": soc_changed if isinstance(soc_changed, datetime) else None,
        "energy_changed_at": (
            energy_changed if isinstance(energy_changed, datetime) else None
        ),
        "car_limit": _car_charge_limit_pct(hass, options),
        "power_kw": power,
        "power_health": power_health,
        "energy_kwh": energy,
        "energy_health": energy_health,
    }
    plug = extra["plug_connected"]

    def _state(connected: bool | None, source: str | None) -> EvState:
        verdict = connection_verdict(connected, source, plug)
        return EvState(
            verdict.connected,
            connected_source=verdict.source,
            connection_disagree=verdict.disagree,
            **extra,
        )

    status_id = options.get("ev_state_entity")
    if status_id:
        value = _ev_word(hass, status_id)
        if value in _EV_STATUS_ERROR:
            # A faulty status sensor is unknown: no plug fallback.
            return EvState(None, **extra)
        if value in _EV_CONNECTED:
            extra.update(_ev_running(hass, status_id, value))
            return _state(True, "ev_state_entity")
        if value in _EV_DISCONNECTED:
            return _state(False, "ev_state_entity")
    entity_id = options.get("ev_charger_entity")
    if not entity_id:
        return _state(None, None)
    value = _ev_word(hass, entity_id)
    if value in _EV_CONNECTED:
        extra.update(_ev_running(hass, entity_id, value))
        return _state(True, "ev_charger_entity")
    if value in _EV_DISCONNECTED:
        return _state(False, "ev_charger_entity")
    return _state(None, None)


@dataclass(frozen=True)
class EvDevicePlan:
    """The would-be EV charger command of one cycle; recorded, never sent."""

    #: Off, or a limit (``on`` with ``limit_w`` / ``limit_a``).
    intent: EvIntent
    planned_kw: float
    would_be_limit_w: float | None
    #: ``below_min``, ``not_connected``, ``disabled``, ``state_unknown``,
    #: ``after_departure`` or ``None`` (not off).
    reason_off: str | None
    #: Cycles with EV planning on since the runner started.
    cycles: int
    #: Why the plan is as it is (``capped_by_import_limit``, ``soc_stale`` ...).
    plan_reason: str | None = None
    #: Where the energy need came from (``soc``, ``manual_kwh`` ...) or ``None``.
    need_source: str | None = None
    #: Conflict with the car's own schedule (``ems.ev.conflict``); a conflict is
    #: reported here and blocks the write.
    conflict: str | None = None
    #: True when this cycle's plan holds a command for the charger. In ``trial``
    #: it is published instead of sent.
    would_write: bool = False

    def diagnostics(self) -> dict[str, Any]:
        return {
            "intent": "limit" if self.intent.on else "off",
            "planned_kw": self.planned_kw,
            "would_be_limit_w": self.would_be_limit_w,
            "would_be_limit_a": self.intent.limit_a if self.intent.on else None,
            "reason_off": self.reason_off,
            "cycles": self.cycles,
            "plan_reason": self.plan_reason,
            "need_source": self.need_source,
            "conflict": self.conflict,
            "executor": asdict(executor_decision(self.intent)),
        }


def _wear_eur_per_ac_kwh(problem: Any) -> float:
    """Battery wear per AC kWh discharged (DC wear divided by the discharge eta)."""
    segments = problem.battery.discharge_segments(problem.step_h)
    eta = segments[0].eta_discharge if segments else 1.0
    return problem.battery.wear_eur_per_dc_kwh / eta


def _plan_view_with_expectation(
    plan: Any,
    problem: Any,
    now: datetime,
    tz: tzinfo,
    actual_so_far_kwh: float = 0.0,
    modelled_price: Sequence[bool] | None = None,
) -> LpPlanView:
    """Plan view with its expectation; a failing expectation keeps the plan."""
    try:
        return build_plan_view(
            plan,
            problem,
            now,
            tz,
            actual_so_far_kwh=actual_so_far_kwh,
            modelled_price=modelled_price,
        )
    except Exception:
        _LOGGER.debug("Energy expectation failed", exc_info=True)
        return build_plan_view(plan, problem, now)


def _measured_so_far_kwh(coordinator: Any) -> float:
    """Today's measured energy so far; 0.0 when unknown, never raises."""
    try:
        value = coordinator.today_forecast.actual_so_far_kwh
        return max(0.0, float(value))
    except (AttributeError, TypeError, ValueError):
        return 0.0


@dataclass(frozen=True)
class RefreshView:
    """What one legacy refresh already computed, handed over read-only."""

    plan: Any
    today: date
    tomorrow: date
    tz: tzinfo
    today_interval_count: int
    baseline_today: Any
    forecast_tomorrow: Any
    pv_forecasts: Mapping[date, Any]
    price_forecasts: Mapping[date, Any]
    #: UTC quarter start -> market price (EUR/kWh) of the last 14 days.
    price_history: Mapping[datetime, float] = field(default_factory=dict)
    #: ``(start_utc, market EUR/kWh)`` of the own price store; empty when the
    #: own source is not active.
    market_quarters: tuple[tuple[datetime, float], ...] = ()


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _fill_record(snapshot: Any) -> dict[str, Any]:
    """Scalars and ISO strings only: the price fill detail of the diagnostics."""
    get = lambda name: getattr(snapshot, name, None)  # noqa: E731
    return {
        "forecast_first_start": _iso(get("forecast_first_start")),
        "forecast_last_start": _iso(get("forecast_last_start")),
        "supplier_series_end": _iso(get("supplier_series_end")),
        "filled_with_published_market": get("filled_with_published_market") or 0,
        "supplier_today_state": get("supplier_today_state"),
        "supplier_tomorrow_state": get("supplier_tomorrow_state"),
        "forecast_mode": get("forecast_mode"),
        "forecast_history_days": get("forecast_history_days"),
        "forecast_quality": get("forecast_quality"),
    }


def _supplier_state(view: RefreshView, day: date, attr: str) -> str:
    """``available`` or ``unavailable`` for the supplier day, from the forecasts."""
    forecast = view.price_forecasts.get(view.today)
    return "available" if getattr(forecast, attr, False) is True else "unavailable"


def _fill_detail(
    view: RefreshView,
    first: datetime,
    supplier_steps: int,
    total: int,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Which horizon quarters are forecast-filled and whether the store had them."""
    info = info or {}
    detail: dict[str, Any] = {
        "forecast_mode": info.get("forecast_mode", "none"),
        "forecast_history_days": info.get("forecast_history_days"),
        "forecast_quality": info.get("forecast_quality"),
        "supplier_series_end": first + supplier_steps * _STEP,
        "supplier_today_state": _supplier_state(view, view.today, "today_available"),
        "supplier_tomorrow_state": _supplier_state(
            view, view.tomorrow, "tomorrow_available"
        ),
    }
    if total > supplier_steps:
        starts = [first + i * _STEP for i in range(supplier_steps, total)]
        held = {start for start, _ in view.market_quarters}
        detail["forecast_first_start"] = starts[0]
        detail["forecast_last_start"] = starts[-1]
        detail["filled_with_published_market"] = sum(s in held for s in starts)
    return detail


def _series(
    start: datetime, now: datetime, days: Iterable[list[float | None]]
) -> ForecastSeries | None:
    """Join per-day P50 interval lists into one series starting at ``start``.

    A gap in the past is zero-filled; a gap at or after ``now`` ends the series,
    so the horizon is shortened rather than invented.
    """
    values: list[float] = []
    for day in days:
        for item in day:
            at = start + len(values) * _STEP
            if item is None:
                if at >= now:
                    return _make(start, now, values)
                item = 0.0
            values.append(float(item))
    return _make(start, now, values)


def _make(start: datetime, now: datetime, values: list[float]) -> ForecastSeries | None:
    if not values:
        return None
    v = tuple(values)
    return ForecastSeries(now, start, 15, v, v, v)


def _day_values(forecast: Any) -> list[float | None] | None:
    if forecast is None or not getattr(forecast, "available", True):
        return None
    values = list(getattr(forecast, "intervals", ()) or ())
    return values or None


def _pv_share(view: RefreshView) -> float | None:
    """Tomorrow's PV total relative to the best daily total held (``None``: unknown)."""
    totals: dict[date, float] = {}
    horizon = (view.today, view.today + timedelta(days=1))
    for day, forecast in view.pv_forecasts.items():
        if day not in horizon:
            continue
        values = _day_values(forecast)
        if values is None or any(v is None for v in values):
            continue
        totals[day] = float(sum(values))
    tomorrow = totals.get(view.today + timedelta(days=1))
    best = max(totals.values(), default=0.0)
    if tomorrow is None or best <= 0:
        return None
    return tomorrow / best


def _tariff_options(
    cfg: Any,
    tz: tzinfo | None = None,
    starts: Iterable[datetime] | None = None,
) -> TariffOptions | None:
    """Thin wrapper of :func:`resolve_price_options` (argument order kept)."""
    # Lazy: the ems_runtime package imports this module at load time.
    from .ems_runtime.price_options import resolve_price_options

    return resolve_price_options(cfg, starts, tz)


def _extend_prices(
    cfg: Any,
    view: RefreshView,
    now: datetime,
    first: datetime,
    by_start: dict[datetime, Any],
    imports: list[float],
    exports: list[float],
    horizon_steps: int = MAX_STEPS,
    info: dict[str, Any] | None = None,
) -> tuple[list[float], list[float]]:
    """Append the local price forecast (P50) after the last supplier price.

    Returns only the added import and export prices. Nothing is added without
    tariff options, without history, when the supplier series already covers the
    horizon or when a supplier price exists after the first gap (an interior
    hole is never filled). Any failure adds nothing.

    ``info`` (optional out-parameter) receives ``forecast_mode`` (``profile``,
    ``flat`` or ``none``), ``forecast_history_days`` and ``forecast_quality``.
    """
    if info is not None:
        info.update(
            forecast_mode="none", forecast_history_days=None, forecast_quality=None
        )
    n = len(imports)
    if not imports or n >= horizon_steps or not view.price_history:
        return [], []
    ext_starts = [first + _STEP * i for i in range(n, horizon_steps)]
    opts = _tariff_options(cfg, view.tz, ext_starts)
    if opts is None:
        return [], []
    gap = first + _STEP * n
    if any(
        t >= gap
        and iv.import_price_eur_kwh is not None
        and iv.export_price_eur_kwh is not None
        for t, iv in by_start.items()
    ):
        return [], []
    try:
        forecast = PriceForecaster().extend(
            known=view.price_history,
            horizon_end=first + _STEP * horizon_steps,
            as_of=now,
            tz=view.tz,
        )
        series = forecast.series
        starts = [first + _STEP * i for i in range(n, horizon_steps)]
        offset = (first - series.start) // _STEP
        market = [series.p50[offset + i] for i in range(n, horizon_steps)]
        from .ems_runtime.registry_notice import effective_rules

        result = AllInPriceService.prices(
            market, starts, opts, view.tz, effective_rules()
        )
        if info is not None:
            info.update(
                forecast_mode="profile" if forecast.quality == "ok" else "flat",
                forecast_history_days=forecast.days,
                forecast_quality=forecast.quality,
            )
        return result
    except Exception as err:
        _LOGGER.warning(
            "EMS price extension failed, keeping supplier prices (%s: %s)",
            type(err).__name__,
            err,
        )
        return [], []


def _published_prices(
    cfg: Any,
    view: RefreshView,
    first: datetime,
    by_start: dict[datetime, Any],
    n: int,
    horizon_steps: int,
) -> tuple[list[float], list[float]]:
    """All-in prices of published market quarters right after the supplier run.

    Takes the contiguous quarters of ``view.market_quarters`` starting at
    quarter ``n`` and converts them like :func:`_extend_prices` does (same
    options, same rules). Nothing is added when there are no such quarters,
    no tariff options, when a supplier price exists after the gap (an interior
    hole is never filled) or on any failure.
    """
    if n <= 0 or n >= horizon_steps or not view.market_quarters:
        return [], []
    held = dict(view.market_quarters)
    starts: list[datetime] = []
    at = first + _STEP * n
    while len(starts) + n < horizon_steps and at in held:
        starts.append(at)
        at += _STEP
    if not starts:
        return [], []
    gap = first + _STEP * n
    if any(
        t >= gap
        and iv.import_price_eur_kwh is not None
        and iv.export_price_eur_kwh is not None
        for t, iv in by_start.items()
    ):
        return [], []
    try:
        opts = _tariff_options(cfg, view.tz, starts)
        if opts is None:
            return [], []
        from .ems_runtime.registry_notice import effective_rules

        return AllInPriceService.prices(
            [held[t] for t in starts], starts, opts, view.tz, effective_rules()
        )
    except Exception as err:
        _LOGGER.warning(
            "EMS published-price conversion failed (%s: %s)",
            type(err).__name__,
            err,
        )
        return [], []


def _tariff_prices(
    cfg: Any,
    view: RefreshView,
    first: datetime,
    by_start: dict[datetime, Any],
    imports: list[float],
    exports: list[float],
) -> tuple[list[float], list[float]]:
    """Rebuild prices from the market price when the tariff options are set.

    Opt-in: unset options return the finished prices untouched. An interval
    without a market price keeps its finished price.
    """
    starts = [first + _STEP * i for i in range(len(imports))]
    opts = _tariff_options(cfg, view.tz, starts)
    if opts is None:
        return imports, exports
    market = [by_start[at].market_price_eur_kwh for at in starts]
    from .ems_runtime.registry_notice import effective_rules

    return priced_intervals(
        market, starts, opts, view.tz, imports, exports, effective_rules()
    )


def _netting_context(
    cfg: Any,
    view: RefreshView,
    first: datetime,
    by_start: dict[datetime, Any],
    steps: int,
) -> tuple[tuple[bool, ...], tuple[float | None, ...]]:
    """Per supplier quarter: is it priced under net metering, and its feed-in price.

    The feed-in price is the export price the same quarter would have outside
    net metering (the options with the rules switch moved before every quarter).
    It is ``None`` for a quarter that is not netted or whose price is unknown;
    nothing netted at all gives two empty tuples.
    """
    starts = [first + _STEP * i for i in range(steps)]
    opts = _tariff_options(cfg, view.tz, starts)
    if opts is None or opts.rules_from is None:
        return (), ()
    switch = opts.rules_from
    flags = tuple(
        (local := at.astimezone(view.tz).date()) < switch
        and netting_active_at(local, DUTCH_RULES)
        for at in starts
    )
    if not any(flags):
        return (), ()
    market = [by_start[at].market_price_eur_kwh for at in starts]
    outside = priced_intervals_checked(
        market,
        starts,
        replace(opts, rules_from=date.min),
        view.tz,
        [None] * steps,
        [None] * steps,
    )
    feed_in = tuple(
        price if flag and not bad else None
        for price, flag, bad in zip(
            outside.exports, flags, outside.unconfirmed, strict=True
        )
    )
    return flags, feed_in


def _slot_netting(snapshot: Any, slot_start: datetime) -> tuple[bool, float | None]:
    """Net-metering flag and feed-in price of one quarter of the snapshot."""
    start = getattr(snapshot, "prices_start", None)
    flags = getattr(snapshot, "netting_quarters", ())
    if start is None or not flags:
        return False, None
    index = round((slot_start - start) / _STEP)
    if not 0 <= index < len(flags) or not flags[index]:
        return False, None
    feed_in = getattr(snapshot, "feed_in_prices", ())
    price = feed_in[index] if index < len(feed_in) else None
    return True, price if _finite(price) else None


def _recovery_context(problem: Any) -> RecoveryContext | None:
    """Floor, shortfall and start SoC of the reserve recovery; ``None`` if none."""
    floor = recovery_status(problem)["floor_kwh"]
    shortfall = recovery_shortfall_kwh(problem)
    if floor is None or shortfall <= 0:
        return None
    soc = float(problem.soc0_kwh)
    measured = problem.recovery_soc0_kwh
    if measured is not None and _finite(measured):
        soc = min(soc, float(measured))
    mode = getattr(problem, "recovery_mode", None)
    return RecoveryContext(float(floor), shortfall, soc, mode)


def _recovery_plan_block(
    steps: tuple[RecoveryStep | None, ...],
) -> dict[str, Any]:
    """Plan-derived recovery numbers; the only string is the reason key."""
    n = sum(1 for st in steps if st is not None)
    first = steps[0] if steps else None
    last = next((st for st in reversed(steps) if st is not None), None)
    return {
        "recovery_steps": n,
        "current_reason_key": None
        if first is None
        else ECONOMIC_REASON_RESERVE_RECOVERY,
        "remaining_budget_kwh": 0.0 if last is None else float(last.remaining_kwh),
    }


def _modelled_roles(coordinator: Any, options: Mapping[str, Any]) -> frozenset[str]:
    """Roles the Problem models as an asset (never added back to the load)."""
    roles: set[str] = set()
    if airco_from_options(coordinator, options) is not None or airco_room_inputs(
        coordinator, options
    ):
        roles.add("airco")
    if boiler_from_options(coordinator, options) is not None:
        roles.add("boiler")
    return frozenset(roles)


def _add_back_temperatures(
    coordinator: Any,
    series: ForecastSeries,
    local: Sequence[datetime],
    days: Sequence[Any],
    tz: Any,
    wanted: bool,
) -> tuple[float, dict[date, float], dict[date, float]]:
    """Heating slope, learned day temperatures and forecast day temperatures.

    Only the airco add-back uses them. Any gap or error gives ``(0.0, {}, {})``,
    which keeps the flat mean.
    """
    if not wanted:
        return 0.0, {}, {}
    try:
        options = entry_options(coordinator)
        heating = coordinator.ems_learned.thermal.get("heating")
        weather = getattr(coordinator, "weather", None)
        if (
            weather is None
            or not isinstance(heating, Mapping)
            or heating.get("status") != HEATING_OK
        ):
            return 0.0, {}, {}
        slope = float(heating["slope_kwh_per_k"])
        steps = len(series.p50)
        selection = select_weather(
            series.start,
            steps,
            current_c=observed_outdoor_c(coordinator, options),
            **select_inputs(coordinator, weather, series.start),
        )
        if selection is None or len(selection.temperature_c) != steps:
            return 0.0, {}, {}
        by_day: dict[date, list[float]] = {}
        for t, temp in zip(local, selection.temperature_c, strict=True):
            if temp is not None and math.isfinite(temp):
                by_day.setdefault(t.date(), []).append(float(temp))
        forecast = {d: sum(v) / len(v) for d, v in by_day.items()}
        today = local[0].date() if local else None
        records = [r for r in days if today is None or r.day < today]
        view = SimpleNamespace(today=today, tz=tz)
        return slope, _day_mean_temps(coordinator, records, view), forecast
    except Exception as err:
        _LOGGER.debug("EMS airco add-back without temperature (%s)", err)
        return 0.0, {}, {}


def _profiled_means(
    coordinator: Any,
    series: ForecastSeries,
    roles: Collection[str],
    flex: frozenset[str],
    tz: Any,
) -> dict[str, list[float]]:
    """Profiled mean per quarter of each of ``roles``, aligned with ``series``."""
    days = learned_days(coordinator)
    steps = len(series.p50)
    local = [
        (series.start + timedelta(minutes=series.step_minutes * i)).astimezone(tz)
        for i in range(steps)
    ]
    slots = [t.hour * 4 + t.minute // 15 for t in local]
    local_days = [t.date() for t in local]
    slope, day_temps, forecast_temps = _add_back_temperatures(
        coordinator, series, local, days, tz, "airco" in flex
    )
    skip = window_dates(getattr(_tracker(coordinator), "windows", None), tz)
    return {
        role: profiled_role_means(
            days,
            role,
            local_days,
            slots,
            skip_days=skip if role == "boiler" else (),
            day_temps=day_temps,
            forecast_temps=forecast_temps,
            slope=slope,
            holiday_period=_holiday_period_on(coordinator),
        )
        for role in sorted(roles)
    }


def _add_back(
    coordinator: Any, series: ForecastSeries, flex: frozenset[str], tz: Any
) -> ForecastSeries:
    """Add back every classified flexible role that is not modelled.

    Boiler: mean of the same day type; airco: mean scaled by the forecast day
    temperature; both flat 14-day mean when data is missing (see
    ``profiled_role_means``).
    """
    modelled = _modelled_roles(coordinator, entry_options(coordinator))
    steps = len(series.p50)
    role_means = _profiled_means(coordinator, series, flex - modelled, flex, tz)
    extra = add_back_flexible([0.0] * steps, role_means, modelled)
    return replace(
        series,
        p10=tuple(v + e for v, e in zip(series.p10, extra, strict=True)),
        p50=tuple(v + e for v, e in zip(series.p50, extra, strict=True)),
        p90=tuple(v + e for v, e in zip(series.p90, extra, strict=True)),
    )


def _day_mean_temps(
    coordinator: Any, records: Sequence[Any], view: RefreshView
) -> dict[date, float]:
    """Mean outdoor temperature per learned day; empty when it is not known."""
    try:
        weather = coordinator.ems_learned.weather
        obs = ObsBuffer.from_state(weather.get("obs")).hourly()
        quarters = [
            (interval_start_utc(r.day, i, view.tz), r.measured[i])
            for r in records
            for i in range(r.interval_count)
        ]
        now = datetime.combine(view.today, time(0), tzinfo=view.tz)
        return {
            row.day: row.mean_temp_c
            for row in daily_rows(quarters, obs, now, view.tz)
            if math.isfinite(row.mean_temp_c)
        }
    except Exception as err:
        _LOGGER.debug("EMS base profile without day temperatures (%s)", err)
        return {}


def _base_spread(coordinator: Any, view: RefreshView, flex: frozenset[str]) -> Any:
    """Per 6 hour block relative base-load error band, or ``None`` (< 14 days).

    From the causal backtest of the stored closed days; only feeds P10/P90.
    Never raises: a failure keeps today's band.
    """
    try:
        records = [
            r
            for r in learned_days(coordinator, before=view.today)
            if r.interval_count == SLOTS_PER_DAY
        ]

        def _base(rec: Any, i: int) -> float | None:
            roles = {
                r: (rec.role_kwh.get(r) or [None] * SLOTS_PER_DAY)[i] for r in flex
            }
            return base_quarter_kwh(
                rec.measured[i], rec.ev[i], rec.ev_expected[i], roles, flex
            )

        days, _ = build_days(records, _base)
        return base_error_spread(days)
    except Exception as err:
        _LOGGER.debug("EMS base load band not available (%s)", err)
        return None


def _holiday_period_on(coordinator: Any) -> bool:
    """Return True when the year-end period day type option is on (default off)."""
    cfg = getattr(coordinator, "config", None)
    return getattr(cfg, "holiday_period_day_type", False) is True


def _base_profile(
    coordinator: Any,
    view: RefreshView,
    flex: frozenset[str],
    target: date | None = None,
    slope: float = 0.0,
) -> Any:
    """Blended base kWh per wall-clock quarter slot of the learned days (NaN = none).

    Same recency windows, weights and weekday/weekend split as the legacy
    profile (``blend_slot``), for the day type of ``target`` (default: today).
    With ``slope > 0`` (an ``ok`` heating fit) the heating already inside each
    training day's measured load, ``slope * max(0, 16 - T_day)`` spread flat
    over the day and clamped at 0, is removed, because the composer adds it
    back from the forecast temperature. Days without a temperature are kept
    as they are.
    """
    holiday_period = _holiday_period_on(coordinator)
    day_type = day_type_of(target or view.today, holiday_period)
    records = [
        r
        for r in learned_days(coordinator, before=view.today)
        if r.interval_count == SLOTS_PER_DAY
    ]
    temps = _day_mean_temps(coordinator, records, view) if slope > 0 else {}
    per_slot: list[list[tuple[int, str, float]]] = [[] for _ in range(SLOTS_PER_DAY)]
    for record in records:
        age = (view.today - record.day).days
        heat = (
            heating_energy_kwh(slope, temps[record.day]) / SLOTS_PER_DAY
            if record.day in temps
            else 0.0
        )
        for i in range(SLOTS_PER_DAY):
            roles = {
                r: (record.role_kwh.get(r) or [None] * SLOTS_PER_DAY)[i] for r in flex
            }
            value = base_quarter_kwh(
                record.measured[i], record.ev[i], record.ev_expected[i], roles, flex
            )
            if value is not None:
                per_slot[i].append(
                    (
                        age,
                        record.day_type_with(holiday_period),
                        max(0.0, value - heat),
                    )
                )
    typed = sum(1 for r in records if r.day_type_with(holiday_period) == day_type)
    pooled = typed < MIN_DAYS_FOR_DAY_TYPE
    out = []
    for observations in per_slot:
        blended = blend_slot(observations, day_type, pooled, set())
        out.append(math.nan if blended is None else blended)
    return np.array(out)


def _heating_pattern(
    coordinator: Any,
    view: RefreshView,
    flex: frozenset[str],
    profile: Any,
) -> Any:
    """Learned hour-of-day heating pattern from the cold learned days, or None.

    Recomputed every refresh from the learned days (no stored state). Cold
    days are those with a known mean temperature below the heating balance.
    """
    records = [
        r
        for r in learned_days(coordinator, before=view.today)
        if r.interval_count == SLOTS_PER_DAY
    ]
    temps = _day_mean_temps(coordinator, records, view)
    cold: list[list[float | None]] = []
    for record in records:
        temp = temps.get(record.day)
        if temp is None or temp >= HEATING_BALANCE_C:
            continue
        cold.append(
            [
                base_quarter_kwh(
                    record.measured[i],
                    record.ev[i],
                    record.ev_expected[i],
                    {
                        r: (record.role_kwh.get(r) or [None] * SLOTS_PER_DAY)[i]
                        for r in flex
                    },
                    flex,
                )
                for i in range(SLOTS_PER_DAY)
            ]
        )
    return learn_heating_pattern(cold, profile)


def _boiler_quarters(
    coordinator: Any,
    options: Mapping[str, Any],
    view: RefreshView,
    start: datetime,
    steps: int,
) -> list[float] | None:
    """Learned boiler kWh per forecast quarter, or ``None`` for no boiler part.

    ``None`` unless boiler history exists and the boiler is not an LP asset, so
    the boiler is never counted twice. Forecast only: nothing is written.
    """
    profile, status = boiler_profile(
        learned_days(coordinator, before=view.today),
        modelled="boiler" in _modelled_roles(coordinator, options),
        skip_days=window_dates(
            getattr(_tracker(coordinator), "windows", None), view.tz
        ),
    )
    if status != BOILER_OK:
        return None
    slots = [
        t.hour * 4 + t.minute // 15
        for t in (
            (start + timedelta(minutes=15 * i)).astimezone(view.tz)
            for i in range(steps)
        )
    ]
    return [profile[slot] for slot in slots]


#: Runner reason while the weather load is scored in shadow, not yet promoted.
FALLBACK_NOT_PROMOTED = "shadow_not_promoted"


def _weather_load(
    coordinator: Any,
    now: datetime,
    view: RefreshView,
    legacy: ForecastSeries | None,
) -> ForecastSeries | None:
    """The weather-driven house load, or ``None`` to use the next source.

    The series is composed (and scored in shadow) whenever the owner has not
    switched the option off, but it is returned only once the promotion
    criterion is met on the same-basis gate records. ``None`` also when the
    airco is modelled (the series is a whole-house total), an input is missing
    or anything raises. The latched ``switched`` flag never steers.
    """
    options = entry_options(coordinator)
    if options.get(CONF_WEATHER_LOAD_ENABLED, DEFAULT_WEATHER_LOAD_ENABLED) is False:
        _set_comparison_disabled(coordinator, True)
        return None
    try:
        if "airco" in _modelled_roles(coordinator, options):
            _LOGGER.debug("Weather load skipped: the airco is modelled separately")
            _set_comparison_disabled(coordinator, True)
            return None
        _set_comparison_disabled(coordinator, False)
        weather = getattr(coordinator, "weather", None)
        base = coordinator.ems_learned.thermal.get("base")
        if weather is None or not isinstance(base, Mapping):
            _set_fallback(coordinator, FALLBACK_NO_HISTORY)
            return None
        steps = len(legacy.p50) if legacy is not None else MAX_STEPS
        start = _quarter_floor(now)
        selection = select_weather(
            start,
            steps,
            current_c=observed_outdoor_c(coordinator, options),
            **select_inputs(coordinator, weather, start),
        )
        if selection is None or len(selection.temperature_c) != steps:
            _set_fallback(coordinator, FALLBACK_NO_TEMPERATURE)
            return None
        flex = flex_roles(resolve_device_roles(options))
        heating = coordinator.ems_learned.thermal.get("heating")
        slope = 0.0
        reason = FALLBACK_NO_HEATING
        if isinstance(heating, Mapping) and heating.get("status") == HEATING_OK:
            slope = float(heating["slope_kwh_per_k"])
            reason = FALLBACK_NONE
        profile = _base_profile(
            coordinator, view, flex, start.astimezone(view.tz).date(), slope
        )
        if bool(np.all(np.isnan(profile))):
            _set_fallback(coordinator, FALLBACK_NO_HISTORY)
            return None
        series, components = compose_load(
            profile,
            slope,
            _boiler_quarters(coordinator, options, view, start, steps),
            np.array(selection.temperature_c, dtype=float),
            np.array([sigma_k(h) for h in selection.lead_h], dtype=float),
            now,
            start,
            view.tz,
            sigma_table=learned_sigma_table(coordinator),
            bias=getattr(coordinator, "_ems_component_bias", None),
            base_spread=_base_spread(coordinator, view, flex),
            heating_pattern=(
                _heating_pattern(coordinator, view, flex, profile)
                if slope > 0
                else None
            ),
        )
    except Exception as err:
        _LOGGER.warning(
            "EMS weather load forecast failed, using the next source (%s: %s)",
            type(err).__name__,
            err,
        )
        return None
    if len(series.p50) != steps:
        return None
    series, components = _weather_add_back(
        coordinator, options, series, components, flex, view
    )
    _remember_challenger(coordinator, series, start)
    if not _promotion_met(coordinator, now, view):
        _set_fallback(coordinator, FALLBACK_NOT_PROMOTED)
        return None
    _set_fallback(coordinator, reason)
    _remember_components(coordinator, series, components)
    return series


#: Roles the weather path may add back; the boiler has its own weather part.
_WEATHER_ADD_BACK_ROLES = frozenset({"airco", "deferrable"})


def _weather_add_back(
    coordinator: Any,
    options: Mapping[str, Any],
    series: ForecastSeries,
    components: Sequence[tuple[float, float, float]],
    flex: frozenset[str],
    view: RefreshView,
) -> tuple[ForecastSeries, Sequence[tuple[float, float, float]]]:
    """Add back the unmodelled airco/deferrable energy the base profile dropped.

    The add-back is always computed in shadow and its per-day kWh kept for
    diagnostics. The series is replaced only when the owner switched
    ``weather_load_add_back_flex`` on (default off: output identical to before).
    """
    try:
        added = _add_back(coordinator, series, flex & _WEATHER_ADD_BACK_ROLES, view.tz)
        extra = [a - b for a, b in zip(added.p50, series.p50, strict=True)]
        per_day: dict[str, float] = {}
        for i, value in enumerate(extra):
            day = (series.start + i * _STEP).astimezone(view.tz).date().isoformat()
            per_day[day] = round(per_day.get(day, 0.0) + value, 4)
        coordinator._ems_weather_addback_shadow = per_day
        by_role: dict[str, dict[str, float]] = {}
        for role in sorted(_WEATHER_ADD_BACK_ROLES):
            role_added = _add_back(
                coordinator, series, flex & frozenset({role}), view.tz
            )
            role_days: dict[str, float] = {}
            for i, (a, b) in enumerate(zip(role_added.p50, series.p50, strict=True)):
                day = (series.start + i * _STEP).astimezone(view.tz).date().isoformat()
                role_days[day] = round(role_days.get(day, 0.0) + (a - b), 4)
            by_role[role] = role_days
        coordinator._ems_weather_addback_shadow_by_role = by_role
    except Exception as err:
        _LOGGER.debug("Weather add-back shadow not computed (%s)", err)
        return series, components
    if not options.get(
        CONF_WEATHER_LOAD_ADD_BACK_FLEX, DEFAULT_WEATHER_LOAD_ADD_BACK_FLEX
    ):
        return series, components
    shifted = [
        (base + e, heating, boiler)
        for (base, heating, boiler), e in zip(components, extra, strict=True)
    ]
    return added, shifted


def _promotion_met(coordinator: Any, now: datetime, view: RefreshView) -> bool:
    """Whether the weather load has proven itself; ``False`` on any error."""
    try:
        records = read_gate(coordinator.ems_learned)["recent"]
        today = now.astimezone(view.tz).date()
        return promotion_status(records, today)["criterion_met"] is True
    except Exception as err:
        _LOGGER.debug("EMS weather load promotion not readable (%s)", err)
        return False


def _set_fallback(coordinator: Any, reason: str) -> None:
    """Keep the last composition fallback reason (in memory, never persisted)."""
    try:
        coordinator._ems_load_fallback = reason
    except Exception as err:
        _LOGGER.debug("EMS load fallback reason not kept (%s)", err)


def _set_comparison_disabled(coordinator: Any, disabled: bool) -> None:
    """Keep whether the weather comparison is off by design (in memory only)."""
    try:
        coordinator._ems_comparison_disabled = disabled
    except Exception as err:
        _LOGGER.debug("EMS comparison flag not kept (%s)", err)


def _remember_components(
    coordinator: Any,
    series: ForecastSeries,
    components: Sequence[tuple[float, float, float]],
) -> None:
    """Replace the per-quarter (base, heating, boiler) kWh by UTC quarter start."""
    try:
        coordinator._ems_issued_components = {
            (series.start + i * _STEP).astimezone(UTC): comp
            for i, comp in enumerate(components)
        }
    except Exception as err:
        _LOGGER.debug("EMS load components not kept (%s)", err)


def _remember_challenger(
    coordinator: Any, series: ForecastSeries, floor: datetime
) -> None:
    """Keep the weather P50 per UTC quarter start, strictly after ``floor``."""
    try:
        store = getattr(coordinator, "_ems_issued_challenger", None)
        if store is None:
            return
        floor_utc = floor.astimezone(UTC)
        items = []
        for i, value in enumerate(series.p50):
            key = (series.start + i * _STEP).astimezone(UTC)
            if key > floor_utc and _finite(value):
                items.append((key, value))
        remember_issued(store, items)
    except Exception as err:
        _LOGGER.debug("EMS challenger series not remembered (%s)", err)


def _record_alignment(
    coordinator: Any,
    base: ForecastSeries | None,
    lp: ForecastSeries | None,
    flex: frozenset[str],
    tz: Any,
) -> None:
    """Measure only: hand the LP load and its add-back to the alignment buffer."""
    if base is None or lp is None:
        return
    try:
        # Imported here: ems_runtime imports this module at load time.
        from .ems_runtime.learned import record_alignment_series

        record_alignment_series(coordinator, lp, base, load_basis(flex), tz)
    except Exception as err:
        _LOGGER.debug("EMS load alignment not recorded (%s)", err)


def _modelled_means(
    coordinator: Any,
    series: ForecastSeries,
    flex: frozenset[str],
    tz: Any,
    skip_airco: bool = False,
) -> dict[str, list[float]]:
    """Profiled means of the modelled flexible roles (the LP plans them as assets)."""
    roles = _modelled_roles(coordinator, entry_options(coordinator)) & flex
    if skip_airco:
        roles = roles - {"airco"}
    if not roles:
        return {}
    return _profiled_means(coordinator, series, roles, flex, tz)


def _skip_immature_addback(
    coordinator: Any,
    state: dict[str, Any],
    base: ForecastSeries,
    lifted: ForecastSeries,
    tz: Any,
    modelled_means: Mapping[str, Sequence[float]] | None = None,
) -> ForecastSeries:
    """Keep the add-back only for quarters whose learner bucket is mature.

    An immature bucket returns the uncorrected legacy total, which still
    contains the flexible roles; adding their mean again would count them
    twice. Mature quarters keep ``lifted`` exactly. The modelled roles
    (``modelled_means``) are assets in the LP, so their means are removed from
    the immature quarters (floored at 0): only unmodelled roles stay in the
    total. The skipped quarters and kWh of this plan (the add-back that was not
    added, before that removal) go to ``coordinator._ems_addback_skipped`` (and,
    per day, to the persistent counter).
    """
    learner = BiasCorrectedLoadForecaster.from_state(
        state, FixedSeriesForecaster(None), min_samples=8
    )
    step = timedelta(minutes=base.step_minutes)
    keep = [
        learner.is_mature((base.start + i * step).astimezone(tz))
        for i in range(len(base.p50))
    ]
    skipped: dict[str, float] = {}
    for i, mature in enumerate(keep):
        if not mature:
            key = (base.start + i * step).astimezone(UTC).isoformat()
            skipped[key] = lifted.p50[i] - base.p50[i]

    def _pick(raw: Sequence[float], up: Sequence[float]) -> tuple[float, ...]:
        return tuple(u if m else r for r, u, m in zip(raw, up, keep, strict=True))

    coordinator._ems_addback_skipped = skipped
    try:
        # Imported here: ems_runtime imports this module at load time.
        from .ems_runtime.learned import record_addback_skipped

        record_addback_skipped(coordinator, skipped)
    except Exception as err:
        _LOGGER.debug("EMS add-back skip not recorded (%s)", err)
    if not skipped:
        return lifted
    cut = [0.0] * len(base.p50)
    for means in (modelled_means or {}).values():
        cut = [c + m for c, m in zip(cut, means, strict=True)]

    def _immature(raw: Sequence[float]) -> list[float]:
        return [max(0.0, r - c) for r, c in zip(raw, cut, strict=True)]

    return replace(
        lifted,
        p10=_pick(_immature(base.p10), lifted.p10),
        p50=_pick(_immature(base.p50), lifted.p50),
        p90=_pick(_immature(base.p90), lifted.p90),
    )


def _load_series_unscaled(
    coordinator: Any, now: datetime, view: RefreshView, legacy: ForecastSeries | None
) -> tuple[ForecastSeries | None, str]:
    """Pick the LP load series: weather (opt-in or gate), learned, else the legacy one.

    The learned series is a base-load series when flexible sub-meters are
    classified; their mean is then added back unless the Problem models them.
    """
    weather_series = _weather_load(coordinator, now, view, legacy)
    if weather_series is not None:
        return weather_series, LOAD_SOURCE_WEATHER
    if legacy is None:
        return None, LOAD_SOURCE_LEGACY
    try:
        state = coordinator.ems_learned.load
        if not state:
            return legacy, LOAD_SOURCE_LEGACY
        flex = flex_roles(resolve_device_roles(entry_options(coordinator)))
        history = history_from_days(
            learned_days(coordinator, before=view.today),
            view.today,
            view.tz,
            flex,
        )
        learned = learned_load_series(state, legacy, history, now, view.tz)
        learned_base = learned
        if learned is not None and flex:
            thermal = coordinator.ems_learned.thermal
            choice = select_load_models(
                _modelled_roles(coordinator, entry_options(coordinator)),
                thermal.get("airco"),
                thermal.get("base"),
                state,
            )
            # The learned series is already on the base basis. With the airco
            # as an LP asset plus a base model the airco is never added back;
            # the add-back below skips every modelled role either way.
            if choice.variant != VARIANT_AIRCO_BASE or flex - {"airco"}:
                learned = _skip_immature_addback(
                    coordinator,
                    state,
                    learned_base,
                    _add_back(coordinator, learned, flex, view.tz),
                    view.tz,
                    _modelled_means(
                        coordinator,
                        learned_base,
                        flex,
                        view.tz,
                        # With a base model the airco is already out of the
                        # series: never remove it twice.
                        skip_airco=choice.variant == VARIANT_AIRCO_BASE,
                    ),
                )
        _record_alignment(coordinator, learned_base, learned, flex, view.tz)
    except Exception as err:
        _LOGGER.warning(
            "EMS learned load forecast failed, using legacy (%s: %s)",
            type(err).__name__,
            err,
        )
        return legacy, LOAD_SOURCE_LEGACY
    if learned is None:
        return legacy, LOAD_SOURCE_LEGACY
    return learned, LOAD_SOURCE_LEARNED


def _pv_series_unscaled(
    coordinator: Any, now: datetime, view: RefreshView, legacy: ForecastSeries | None
) -> tuple[ForecastSeries | None, str]:
    """Pick the LP PV series: the learned-corrected one when usable, else legacy."""
    if legacy is None:
        return None, PV_SOURCE_LEGACY
    try:
        learned = getattr(coordinator, "ems_learned", None)
        corrected = corrected_pv_series(
            getattr(learned, "pv", None) or {}, legacy, view, now, view.tz
        )
    except Exception as err:
        _LOGGER.warning(
            "EMS corrected PV forecast failed, using legacy (%s: %s)",
            type(err).__name__,
            err,
        )
        return legacy, PV_SOURCE_LEGACY
    if corrected is None:
        return legacy, PV_SOURCE_LEGACY
    return corrected, PV_SOURCE_CORRECTED


def _bias_scaled(
    coordinator: Any,
    quantity: str,
    picked: tuple[ForecastSeries | None, str],
    learned_source: str,
    view: RefreshView,
    now: datetime | None = None,
) -> tuple[ForecastSeries | None, str]:
    """Scale the learned series by its own bias factor (never raises).

    The load series also gets the intraday correction of today's later bands.
    """
    now = now or datetime.now(UTC)
    series, source = picked
    if series is None or source != learned_source:
        return picked
    try:
        # Restored from the runtime store on first use, so the correction also
        # applies after a restart (the coordinator defines no such attribute).
        # Imported here: ems_runtime imports this module at load time.
        from .ems_runtime.learned import restore_bias_correction

        state = restore_bias_correction(coordinator)
        factor, _source, _reason = state.effective(quantity, view.today)
        scaled = apply_bias_factor(series, factor)
        quarters = getattr(coordinator, "_ems_intraday_load", None)
        if quantity == "load" and quarters:
            # Recomputed each round from today's realised quarters, not stored.
            scaled = apply_intraday_factors(
                scaled,
                quarters,
                view.today,
                now,
                view.tz,
            )
        return scaled, source
    except Exception as err:
        _LOGGER.warning("EMS %s bias correction skipped (%s)", quantity, err)
        return picked


def _load_series(
    coordinator: Any, now: datetime, view: RefreshView, legacy: ForecastSeries | None
) -> tuple[ForecastSeries | None, str]:
    """The LP load series, scaled by the learned load bias factor when learned."""
    picked = _load_series_unscaled(coordinator, now, view, legacy)
    return _bias_scaled(coordinator, "load", picked, LOAD_SOURCE_LEARNED, view, now)


def _pv_series(
    coordinator: Any, now: datetime, view: RefreshView, legacy: ForecastSeries | None
) -> tuple[ForecastSeries | None, str]:
    """The LP PV series, scaled by the learned PV bias factor when corrected."""
    picked = _pv_series_unscaled(coordinator, now, view, legacy)
    return _bias_scaled(coordinator, "pv", picked, PV_SOURCE_CORRECTED, view)


LOAD_EXTENSION_DAY_TYPE = "day_type"
LOAD_EXTENSION_COPY = "copy_fallback"


def _base_history(
    coordinator: Any, view: RefreshView, flex: frozenset[str]
) -> dict[date, list[float | None]]:
    """Base kWh per wall-clock slot of each learned 96-quarter day (EV excluded)."""
    out: dict[date, list[float | None]] = {}
    try:
        records = learned_days(coordinator, before=view.today)
    except Exception as err:
        _LOGGER.warning(
            "EMS learned days unavailable, load extension uses the copy fallback"
            " (%s: %s)",
            type(err).__name__,
            err,
        )
        return out
    for record in records:
        if record.interval_count != SLOTS_PER_DAY:
            continue
        out[record.day] = [
            base_quarter_kwh(
                record.measured[i],
                record.ev[i],
                record.ev_expected[i],
                {
                    r: (record.role_kwh.get(r) or [None] * SLOTS_PER_DAY)[i]
                    for r in flex
                },
                flex,
            )
            for i in range(SLOTS_PER_DAY)
        ]
    return out


def _extended_load(
    load: ForecastSeries | None,
    count: int,
    now: datetime,
    view: RefreshView | None = None,
    history: dict[date, list[float | None]] | None = None,
) -> tuple[ForecastSeries | None, str | None]:
    """Append day +2 and +3 load; the second item says how (``None`` = unchanged).

    The day-type profile of the learned base days is used when it covers every
    needed slot. Without it the old copy of tomorrow's last 96 quarters stands
    in (crude; DST misaligns) and the source says so.
    """
    if load is None or len(load.p50) != count or count < 96:
        return load, None
    if view is not None and history:
        try:
            modelled = extend_load_days(
                view.tz,
                now,
                load,
                view.today + timedelta(days=2),
                2,
                history,
                is_holiday=is_dutch_public_holiday,
            )
        except Exception:
            _LOGGER.debug("Day-type load extension failed", exc_info=True)
            modelled = None
        if modelled is not None:
            return modelled, LOAD_EXTENSION_DAY_TYPE
    tail = load.p50[-96:]
    return _make(load.start, now, [*load.p50, *tail, *tail]), LOAD_EXTENSION_COPY


def _extended_pv(
    pv: ForecastSeries | None, view: RefreshView, now: datetime
) -> ForecastSeries | None:
    """Append coarse PV for day +2 and +3 from the daily totals, when present."""
    return _extended_pv_flagged(pv, view, now)[0]


def _extended_pv_flagged(
    pv: ForecastSeries | None, view: RefreshView, now: datetime
) -> tuple[ForecastSeries | None, bool]:
    """``_extended_pv`` plus whether a day +2 total was actually appended."""
    if pv is None:
        return None, False
    totals: list[float] = []
    for offset in (2, 3):
        forecast = view.pv_forecasts.get(view.today + timedelta(days=offset))
        values = _day_values(forecast)
        if values is None or any(v is None for v in values):
            break
        totals.append(float(sum(values)))
    if not totals:
        return pv, False
    try:
        coarse = extend_days(
            view.tz, now, view.today + timedelta(days=2), len(totals), totals
        ).series
    except ValueError:
        return pv, False
    if pv.start + len(pv.p50) * _STEP != coarse.start:
        return pv, False
    return _make(pv.start, now, [*pv.p50, *coarse.p50]), True


def _source_updated_at(forecasts: Iterable[Any]) -> datetime | None:
    """Oldest known ``provenance.source_updated_at`` (UTC) of the forecasts.

    ``None`` when no forecast knows it: the age is then unknown, not too old.
    """
    stamps = [
        t
        for f in forecasts
        if isinstance(
            t := getattr(getattr(f, "provenance", None), "source_updated_at", None),
            datetime,
        )
        and t.tzinfo is not None
    ]
    return min(stamps).astimezone(UTC) if stamps else None


def _later_outlook(
    view: RefreshView,
    load: ForecastSeries | None,
    imports: list[float],
    exports: list[float],
    extended: bool,
    *,
    pv: ForecastSeries | None = None,
    net_load: bool = False,
    daytype_shadow: bool = False,
    first: datetime | None = None,
    tz: tzinfo | None = None,
    holiday_period: bool = False,
) -> LaterOutlook | None:
    """Outlook for the day after the horizon, ``None`` unless the data exists.

    Only without the extended horizon (it plans days +2 and +3 itself). The
    expected surplus is the day +2 PV total minus the expected load, floored at
    0 (P50 only). The expected load repeats tomorrow's last 96 quarters, like
    ``_extended_load``. No supplier prices exist beyond the horizon: the last 96
    import and export quarters stand in, as in ``terminal_for_horizon``.

    With ``net_load`` (option ``terminal_outlook_net_load``) and a ``pv`` series
    as long as ``load`` (at least 96 quarters), ``expected_load_kwh`` is the
    PV-uncovered load: the sum of max(0, load - pv) over the last 96 quarters,
    as in ``terminal_for_horizon``. Otherwise it is the total load. The expected
    surplus keeps the total load as its reference.

    With ``daytype_shadow`` (option ``terminal_daytype_shadow``, diagnostics only)
    the outlook also carries the import prices scaled per step by the price ratio
    of the day type the quarter stands in for over its own day type (see
    ``daytype_shadow_prices``). Quarter i of the outlook starts at
    ``first + 15 min x (len(imports) - 96 + i)``; without ``first`` and ``tz`` the
    shadow is empty with reason ``no_start``. The plan never reads it.
    """
    if extended or load is None or len(load.p50) < 96:
        return None
    if len(imports) < 96 or len(exports) < 96:
        return None
    values = _day_values(view.pv_forecasts.get(view.today + timedelta(days=2)))
    if values is None or any(v is None for v in values):
        return None
    pv_kwh = float(sum(values))
    load_kwh = float(sum(load.p50[-96:]))
    if not (math.isfinite(pv_kwh) and math.isfinite(load_kwh)):
        return None
    outlook_load_kwh = load_kwh
    if (
        net_load
        and pv is not None
        and len(pv.p50) >= 96
        and len(pv.p50) == len(load.p50)
    ):
        net_kwh = float(
            sum(
                max(0.0, d - p)
                for d, p in zip(load.p50[-96:], pv.p50[-96:], strict=True)
            )
        )
        if math.isfinite(net_kwh):
            outlook_load_kwh = net_kwh
    shadow: dict[str, Any] = {}
    if daytype_shadow:
        shadow = _daytype_shadow_fields(
            view, imports[-96:], len(imports) - 96, first, tz, holiday_period
        )
    return LaterOutlook(
        import_prices=tuple(imports[-96:]),
        export_prices=tuple(exports[-96:]),
        expected_load_kwh=outlook_load_kwh,
        expected_surplus_kwh=max(0.0, pv_kwh - load_kwh),
        **shadow,
    )


def _daytype_shadow_fields(
    view: RefreshView,
    outlook_imports: Sequence[float],
    offset: int,
    first: datetime | None,
    tz: tzinfo | None,
    holiday_period: bool,
) -> dict[str, Any]:
    """``LaterOutlook`` shadow fields; never raises."""
    if first is None or tz is None:
        return {"shadow_reason": "no_start"}
    try:
        dates = [
            (first + _STEP * (offset + i)).astimezone(tz).date()
            for i in range(len(outlook_imports))
        ]
        res = daytype_shadow_prices(
            outlook_imports,
            dates,
            view.price_history,
            tz,
            lambda day: day_type_of(day, holiday_period),
        )
    except Exception:
        _LOGGER.debug("Day-type shadow not built", exc_info=True)
        return {"shadow_reason": "invalid_history"}
    return {
        "shadow_import_prices": res.prices,
        "daytype_proxy": res.proxy,
        "daytype_target": res.target,
        "shadow_reason": res.reason,
    }


def _margin_charge(charge: Any) -> Any:
    """Charge bound with the planner headroom margin; non-numbers pass through."""
    if isinstance(charge, bool) or not isinstance(charge, int | float):
        return charge
    if not math.isfinite(charge):
        return charge
    return charge * (1.0 - CHARGE_POWER_MARGIN_FRACTION)


def _margin_discharge(coordinator: Any, discharge: Any) -> Any:
    """Discharge bound with the same margin, only with ``write_budget_constraint``."""
    if not bool(getattr(coordinator.config, "write_budget_constraint", False)):
        return discharge
    return _margin_charge(discharge)


def _planner_power_limits(
    coordinator: Any, cfg: Any, soc_kwh: Any, now: datetime
) -> tuple[Any, Any]:
    """Planner power bounds (reads only).

    Charge: ``min(configured, active learned limit) * (1 - margin)``, the margin
    being ``CHARGE_POWER_MARGIN_FRACTION``; it applies with or without a learned
    limit. Discharge: exactly what ``apply_limits`` returns, or, with the option
    ``write_budget_constraint`` on, that value times ``(1 - margin)`` (margin only,
    no discharge band table). The band follows the current SoC. SoC floors are not
    touched here.
    """
    charge, discharge = cfg.battery_max_charge_kw, cfg.battery_max_discharge_kw
    state = getattr(coordinator, "achievable_power", None)
    if state is None or not hasattr(state, "apply_limits"):
        return _margin_charge(charge), _margin_discharge(coordinator, discharge)
    try:
        capacity = float(cfg.battery_capacity_kwh)
        percent = (
            100.0 * float(soc_kwh) / capacity
            if soc_kwh is not None and capacity > 0
            else None
        )
        limited_charge, limited_discharge = state.apply_limits(
            percent, charge, discharge, now
        )
        return _margin_charge(limited_charge), _margin_discharge(
            coordinator, limited_discharge
        )
    except Exception:
        _LOGGER.debug("Learned power limit not applied", exc_info=True)
        return _margin_charge(charge), _margin_discharge(coordinator, discharge)


def _row_cap_fields(coordinator: Any, cfg: Any, now: datetime) -> dict[str, Any]:
    """Per-row cap tables for the snapshot; empty unless the option is on (reads only).

    Option ``planner_cap_rows_on_achievable_power``: per direction the guard-approved
    ``min(configured, learned)`` of every SoC band, so the solver can read the band
    of each quarter's expected SoC instead of the one scalar at planning start. With
    the option off (the default) nothing is added and the plan is unchanged.
    """
    if getattr(cfg, "planner_cap_rows_on_achievable_power", False) is not True:
        return {}
    state = getattr(coordinator, "achievable_power", None)
    if state is None or not hasattr(state, "row_cap_table"):
        return {}
    try:
        return {
            "battery_charge_row_cap_bands": state.row_cap_table(
                "charge", cfg.battery_max_charge_kw, now
            ),
            "battery_discharge_row_cap_bands": state.row_cap_table(
                "discharge", cfg.battery_max_discharge_kw, now
            ),
        }
    except Exception:
        _LOGGER.debug("Row cap tables not built", exc_info=True)
        return {}


def _monotone_charge_ceiling(
    rows: Iterable[tuple[float, float]], scalar_kw: Any
) -> tuple[tuple[float, float], ...]:
    """Conservative non-increasing form of a learned charge ceiling table.

    A running minimum from the lowest band upwards (no band above a learned
    value at a lower SoC), every row clamped to the scalar planner charge limit,
    and a single row starting at 0 % extended to the next band start so it stays
    active. A single row above 0 % stays as it is (ignored by the battery).
    """
    out: list[tuple[float, float]] = []
    cap = (
        float(scalar_kw)
        if isinstance(scalar_kw, int | float)
        and not isinstance(scalar_kw, bool)
        and math.isfinite(scalar_kw)
        else math.inf
    )
    for start, kw in rows:
        cap = min(cap, kw)
        out.append((start, cap))
    if len(out) == 1 and out[0][0] == 0.0:
        later = [b for b in charge_band_starts() if b > 0.0]
        if later:
            out.append((later[0], out[0][1]))
    return tuple(out)


def _charge_ceiling_bands(
    coordinator: Any, cfg: Any, now: datetime, scalar_kw: Any = None
) -> tuple[tuple[float, float], ...]:
    """Guard-approved charge ceiling table for the snapshot (reads only).

    The learned table is made non-increasing and clamped to ``scalar_kw`` (see
    ``_monotone_charge_ceiling``); the raw table stays in the diagnostics.
    Empty when the learner state is missing or raises.
    """
    state = getattr(coordinator, "achievable_power", None)
    if state is None or not hasattr(state, "charge_ceiling_table"):
        return ()
    try:
        rows = tuple(state.charge_ceiling_table(cfg.battery_max_charge_kw, now))
        return _monotone_charge_ceiling(rows, scalar_kw)
    except Exception:
        _LOGGER.debug("Charge ceiling table not built", exc_info=True)
        return ()


def _netting_baseline(cfg: Any) -> NettingBaseline | None:
    """A dated baseline only when both options are set and valid, else ``None``."""
    kwh = getattr(cfg, "netting_baseline_kwh", None)
    on = getattr(cfg, "netting_baseline_date", None)
    if isinstance(kwh, bool) or not isinstance(kwh, int | float):
        return None
    if not math.isfinite(kwh) or not isinstance(on, date) or isinstance(on, datetime):
        return None
    return NettingBaseline(float(kwh), on)


def _period_start(cfg: Any) -> tuple[int, int]:
    """Settlement period start ``(month, day)`` of the config (default 1-1)."""
    month, day, _ = resolve_period_start(
        getattr(cfg, "netting_period_start_month", None),
        getattr(cfg, "netting_period_start_day", None),
    )
    return month, day


def _airco_inputs_guarded(
    coordinator: Any,
    options: Mapping[str, Any],
    horizon_steps: int,
    now: datetime,
    view: Any,
    plan_starts: Any,
    failed: list[str],
) -> tuple[list[Any], Any]:
    """Airco room inputs and fallback input; a fault leaves the airco out."""
    try:
        room_inputs = airco_room_inputs(
            coordinator,
            options,
            horizon_steps,
            now=now,
            weather=getattr(coordinator, "weather", None),
            step_times=plan_starts,
            tz=view.tz,
        )
        if room_inputs:
            return room_inputs, room_inputs[0][1]
        airco = airco_from_options(
            coordinator,
            options,
            horizon_steps,
            now=now,
            weather=getattr(coordinator, "weather", None),
        )
        return room_inputs, airco
    except Exception as err:
        _LOGGER.warning("Airco inputs left out of the plan: %s", type(err).__name__)
        failed.append("airco")
        return [], None


def snapshot_from_refresh(
    coordinator: Any,
    now: datetime,
    view: RefreshView,
    sources: dict[str, str] | None = None,
    year_points: tuple[Sequence[StatPoint], Sequence[StatPoint]] = ((), ()),
) -> BridgeSnapshot:
    """Map the refresh's own results to a snapshot; reads only.

    ``sources``, when given, receives the chosen ``"load"`` and ``"pv"`` sources.
    ``year_points`` are the import and export meter statistics read by the
    caller; empty points resolve the year totals from the ledger counters.
    """
    cfg = coordinator.config
    _warn_tariff_fields(cfg, now, view.tz)
    options = entry_options(coordinator)
    midnight = interval_start_utc(view.today, 0, view.tz)
    state = getattr(view.plan, "state", None)
    soc = getattr(state, "energy_kwh", None)
    if soc is None:
        # No plan (the restart reserve gate is closed): the measured SoC feeds
        # the LP and the reserve attempt that opens the gate.
        soc = _measured_soc_kwh(coordinator)

    def horizon(per_day: list[tuple[int, Any]]) -> ForecastSeries | None:
        out: list[list[float | None]] = []
        for count, forecast in per_day:
            values = _day_values(forecast)
            if values is None or len(values) != count:
                break
            out.append(values)
        return _series(midnight, now, out)

    tomorrow_count = len(getattr(view.forecast_tomorrow, "intervals", ()) or ())
    load = horizon(
        [
            (view.today_interval_count, view.baseline_today),
            (tomorrow_count, view.forecast_tomorrow),
        ]
    )
    load, load_source = _load_series(coordinator, now, view, load)
    if sources is not None:
        sources["load"] = load_source
    pv = horizon(
        [
            (view.today_interval_count, view.pv_forecasts.get(view.today)),
            (tomorrow_count, view.pv_forecasts.get(view.tomorrow)),
        ]
    )
    pv, pv_source = _pv_series(coordinator, now, view, pv)
    if sources is not None:
        sources["pv"] = pv_source
    extended = options.get(CONF_HORIZON_EXTENDED_ENABLED, False) is True
    day2_appended = False
    horizon_steps = MAX_STEPS_EXTENDED if extended else MAX_STEPS
    if extended:
        count = view.today_interval_count + tomorrow_count
        flex = flex_roles(resolve_device_roles(entry_options(coordinator)))
        load, load_extension = _extended_load(
            load, count, now, view, _base_history(coordinator, view, flex)
        )
        if sources is not None and load_extension is not None:
            sources["load_extension"] = load_extension
        pv, day2_appended = _extended_pv_flagged(pv, view, now)

    by_start: dict[datetime, Any] = {}
    for forecast in view.price_forecasts.values():
        for interval in forecast.intervals:
            by_start[interval.start_utc] = interval
    first = _quarter_floor(now)
    imports: list[float] = []
    exports: list[float] = []
    at = first
    while True:
        interval = by_start.get(at)
        if (
            interval is None
            or interval.import_price_eur_kwh is None
            or interval.export_price_eur_kwh is None
        ):
            break
        imports.append(interval.import_price_eur_kwh)
        exports.append(interval.export_price_eur_kwh)
        at += _STEP
    if imports:
        imports, exports = _tariff_prices(cfg, view, first, by_start, imports, exports)
    market: list[float] = []
    if not imports:
        # No all-in price (supplier unconfirmed): plan on market prices with the
        # neutral placeholder rules; the tariff block keeps the plan display-only.
        at = first
        while (interval := by_start.get(at)) is not None:
            price = getattr(interval, "market_price_eur_kwh", None)
            if price is None:
                break
            # Display-only plan: a negative quarter would reward grid import,
            # so the placeholder price is floored at zero.
            market.append(max(price, 0.0))
            at += _STEP
    netting_quarters, feed_in_prices = _netting_context(
        cfg, view, first, by_start, len(imports)
    )
    if imports:
        pub_imp, pub_exp = _published_prices(
            cfg, view, first, by_start, len(imports), horizon_steps
        )
        imports, exports = imports + pub_imp, exports + pub_exp
    # Published market quarters count as priced, not forecast-filled.
    supplier_steps = len(imports)
    fill_info: dict[str, Any] = {}
    add_imp, add_exp = _extend_prices(
        cfg, view, now, first, by_start, imports, exports, horizon_steps, fill_info
    )
    imports, exports = imports + add_imp, exports + add_exp

    from .ems_runtime.registry_notice import (
        effective_rules,
        resolve_supplier,
        resolve_timeline,
    )

    plan_starts = [first + _STEP * i for i in range(len(imports))]
    supplier_configured = bool(
        getattr(cfg, "supplier_id", "") and getattr(cfg, "contract_id", "")
    )
    assessment = assess_tariffs(
        _tariff_options(cfg, view.tz, plan_starts),
        resolve_supplier(cfg),
        local_date=now.astimezone(view.tz).date(),
        rule_set=effective_rules(),
        import_prices=imports,
        export_prices=exports,
        starts=plan_starts,
        tz=view.tz,
        supplier_configured=supplier_configured,
    )
    by_step = assess_tariffs_by_step(
        _tariff_options(cfg, view.tz, plan_starts),
        resolve_timeline(cfg, view.tz).resolutions(plan_starts),
        plan_starts,
        view.tz,
        rule_set=effective_rules(),
        import_prices=imports,
        export_prices=exports,
        supplier_configured=supplier_configured,
    )
    if assessment.confirmed and by_step.confirmed:
        # Never plan on placeholder rules once the tariffs are confirmed.
        market = []
    learned = getattr(coordinator, "learned_battery", None)
    learned_confidence = getattr(learned, "confidence", None)
    airco_failed: list[str] = []
    room_inputs, airco = _airco_inputs_guarded(
        coordinator, options, horizon_steps, now, view, plan_starts, airco_failed
    )
    # A reason of the window-wide assessment that no step carries covers every
    # quarter; otherwise a confirmed leading prefix is planned and steered alone.
    window_wide = bool(by_step.global_reasons) or bool(
        set(assessment.reasons) - set(by_step.reasons)
    )
    prefix = confirmed_prefix_steps(by_step.blocked)
    prefix_ok = not window_wide and prefix >= MIN_CONFIRMED_STEPS
    tariff_reasons = tuple(sorted({*assessment.reasons, *by_step.reasons}))
    tariffs_confirmed = (assessment.confirmed and by_step.confirmed) or prefix_ok
    global_block = not assessment.confirmed and not prefix_ok
    rules = effective_rules()
    local_dates = {s.astimezone(view.tz).date() for s in plan_starts}
    tariff_gate = build_tariff_gate(
        plan_starts,
        view.tz,
        {d: config_rule_statuses(cfg, d, rules) for d in local_dates},
        tariff_reasons,
        by_step.blocked,
        global_block,
        prefix if prefix_ok else None,
        tariffs_confirmed,
        rules,
    )
    power_limits = _planner_power_limits(coordinator, cfg, soc, now)
    # First-pass estimate of the planned grid flows for the netting headroom:
    # the previous solve, shifted onto the new quarter grid.
    shadow = getattr(coordinator, "ems_shadow", None)
    planned_export, planned_import = planned_grid_flows(
        getattr(shadow, "last_plan_view", None),
        getattr(shadow, "last_solve_status", None),
        first,
        len(imports),
    )
    # Estimated-price cap (off by default): lower the estimated quarters to the
    # published quarter one day earlier. Placed after the tariff assessment so
    # that sees the uncapped series; it feeds the LP and the outlook only.
    # Exports stay unchanged: the night plan has no export.
    imports_uncapped = tuple(imports)
    estimated_cap_n = 0
    if getattr(cfg, "estimated_price_cap", False) is True:
        imports, estimated_cap_n = cap_estimated_prices(imports, supplier_steps)
    outlook = _later_outlook(
        view,
        load,
        imports,
        exports,
        extended,
        pv=pv,
        net_load=getattr(cfg, "terminal_outlook_net_load", False) is True,
        daytype_shadow=getattr(cfg, "terminal_daytype_shadow", False) is True,
        first=first,
        tz=view.tz,
        holiday_period=_holiday_period_on(coordinator),
    )
    return BridgeSnapshot(
        now=now,
        # The mode-1 flag the coordinator set from its last gate evaluation;
        # closed unless it is exactly True.
        extended_dispatch_open=(
            getattr(
                getattr(coordinator, "ems_shadow", None),
                "extended_dispatch_open",
                False,
            )
            is True
        ),
        tariffs_confirmed=tariffs_confirmed,
        tariff_reasons=tariff_reasons,
        tariff_blocked_steps=by_step.blocked,
        tariff_global_block=global_block,
        tariff_confirmed_steps=prefix if prefix_ok else None,
        tariff_gate=tariff_gate,
        strategy_season=resolve_season(view.today, _pv_share(view)),
        soc_kwh=soc,
        battery_capacity_kwh=cfg.battery_capacity_kwh,
        battery_min_soc_percent=physical_floor_percent(
            cfg.battery_min_soc_percent,
            entry_options(coordinator),
            read_discharge_cutoff_percent(getattr(coordinator, "hass", None)),
        ),
        battery_max_charge_kw=power_limits[0],
        battery_max_discharge_kw=power_limits[1],
        battery_charge_ceiling_bands=_charge_ceiling_bands(
            coordinator, cfg, now, power_limits[0]
        ),
        **_row_cap_fields(coordinator, cfg, now),
        battery_round_trip_efficiency_percent=(
            cfg.battery_round_trip_efficiency_percent
        ),
        battery_round_trip_learned=getattr(learned, "round_trip", None),
        battery_round_trip_confidence=(
            learned_confidence.get("round_trip")
            if isinstance(learned_confidence, Mapping)
            else None
        ),
        **efficiency_evidence_fields(learned),
        battery_efficiency_override_percent=getattr(
            cfg, "battery_efficiency_override_percent", None
        ),
        prices_start=first if (imports or market) else None,
        market_prices=tuple(market),
        tariff=_UNCONFIRMED_PLACEHOLDER_RULES if market else None,
        load_forecast=load,
        pv_forecast=pv,
        # None selects the bridge's market + tariff path (empty would be final).
        import_prices=tuple(imports) if imports or not market else None,
        export_prices=tuple(exports) if imports or not market else None,
        netting_quarters=netting_quarters,
        feed_in_prices=feed_in_prices,
        planned_export_kwh=planned_export,
        planned_import_kwh=planned_import,
        padded_from_index=supplier_steps if add_imp else None,
        year_totals=resolve_year_totals(
            year_points[0],
            year_points[1],
            getattr(getattr(coordinator, "ledger", None), "netting_ytd", NettingYtd()),
            now,
            view.tz,
            import_configured=bool(
                getattr(coordinator.config, "grid_import_energy_entity", None)
            ),
            export_configured=bool(
                getattr(coordinator.config, "grid_export_energy_entity", None)
            ),
            manual_balance_kwh=getattr(
                coordinator.config, "netting_ytd_balance_kwh", None
            ),
        ),
        netting_headroom=resolve_netting_headroom(
            year_points[0],
            year_points[1],
            now,
            view.tz,
            _period_start(coordinator.config),
            getattr(coordinator.config, "netting_ytd_balance_kwh", None),
            getattr(getattr(coordinator, "ledger", None), "netting_ytd", NettingYtd()),
            _netting_baseline(coordinator.config),
        ),
        pv_curtail_supported=options.get(CONF_PV_CURTAIL_SUPPORTED, False) is True,
        pv_switch_open=getattr(
            getattr(coordinator, "ems_shadow", None), "pv_switch_open", False
        )
        is True,
        steering=str(parse_steering(options.get(CONF_STEERING))),
        airco=airco,
        aircos=tuple(i for _, i in room_inputs) or _airco_units(airco, options),
        input_build_failed=tuple(airco_failed),
        airco_room_ids=tuple(r for r, _ in room_inputs),
        boiler=boiler_from_options(coordinator, options, horizon_steps),
        later_outlook=outlook,
        day2_pv_used=outlook is not None or day2_appended,
        horizon_steps=horizon_steps,
        price_low_confidence=tuple(i >= supplier_steps for i in range(len(imports))),
        estimated_cap_n=estimated_cap_n,
        imports_uncapped=imports_uncapped,
        **_fill_detail(view, first, supplier_steps, len(imports), fill_info),
        prices_updated_at=_source_updated_at(view.price_forecasts.values()),
        pv_updated_at=_source_updated_at(
            f
            for d, f in view.pv_forecasts.items()
            if d in (view.today, view.today + timedelta(days=1))
        ),
        allow_grid_charging=bool(
            getattr(cfg, "allow_grid_charging", DEFAULT_ALLOW_GRID_CHARGING)
        ),
        minimum_trade_gain_eur=getattr(cfg, "minimum_trade_gain_eur", 0.0),
        grid_charge_margin_eur_per_kwh=getattr(
            cfg, "grid_charge_margin_eur_per_kwh", 0.0
        ),
        min_charge_net_benefit_eur=getattr(
            cfg, "min_charge_net_benefit_eur", DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR
        ),
        max_export_kw=getattr(cfg, "max_export_kw", None),
        battery_export_blocked=getattr(coordinator, "battery_export_plannable", True)
        is False,
        inverter_max_ac_kw=_plain_number(
            getattr(coordinator, "inverter_max_ac_kw", None)
        ),
        wear_options=options,
        wear_capacity_raise=capacity_raise_for(coordinator),
        wear_usage_ratio=usage_ratio_for(coordinator, options),
        wear_evidence_days=evidence_days_for(coordinator),
        battery_export_margin_eur_per_kwh=getattr(
            cfg,
            "battery_export_margin_eur_per_kwh",
            DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
        ),
        battery_hold_threshold_eur_per_kwh=getattr(
            cfg, "battery_hold_threshold_eur_per_kwh", 0.0
        ),
        grid_margin_single_count=getattr(cfg, "grid_margin_single_count", False)
        is True,
        pv_charge_surplus_only=getattr(cfg, "pv_charge_surplus_only", False) is True,
        export_uncertainty_cap_eur_per_kwh=getattr(
            cfg, "export_uncertainty_cap_eur_per_kwh", 0.0
        ),
    )


def _plain_number(raw: Any) -> float | None:
    """Return ``raw`` when it is a real number, else ``None`` (never a mock)."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    return float(raw)


_SOURCE_TO_STRATEGY = {"lp": "lp", "alphaess_own": "native"}


#: Decision reason of a selector refusal on unconfirmed tariffs.
BLOCKED_UNCONFIRMED_TARIFFS = "blocked_unconfirmed_tariffs"

#: Internal selector / runner reasons -> published ``NG_FALLBACK_REASON_OPTIONS``.
#: Runner reason while the first-action gate holds the LP back. A plain runner
#: reason, not a chain reason; ``steering_status`` still treats it as recovering.
LP_GATE_PENDING = "lp_gate_pending"
#: Own-mode reasons of a reserve recovery or the first-action gate.
_RECOVERY_GATE_REASONS = frozenset(
    {
        LP_GATE_PENDING,
        str(FallbackReason.LP_RECOVERING),
        str(FallbackReason.RECOVERY_TIMEOUT),
    }
)
#: Order in which a failing first-action guard is named in ``steering_gap``.
_GATE_GUARD_ORDER = (
    "reserve_floor",
    "tariff_confirmed",
    "inputs_fresh",
    "purchase_class_ok",
)

_FALLBACK_REASON_MAP = {
    "steering_own": "steering_own",
    "lp_recovering": "recovering",
    "recovery_timeout": "recovery_timed_out",
    # The first-action gate holds the LP back (reserve not ready, or a
    # precautionary purchase blocked): not the hysteresis wait of lp_recovering.
    LP_GATE_PENDING: "gate_pending",
    "lp_missing": "plan_missing",
    "lp_timeout": "solver_timeout",
    "lp_infeasible": "solver_failed",
    "lp_error": "solver_failed",
    "no_solver": "no_solver",
    "selector_error": "selector_error",
    "runner_error": "runner_error",
    "lp_simultaneous_battery": "solver_failed",
}


def strategy_fields(live: Any) -> tuple[str, str | None]:
    """``(active_strategy, fallback_reason)`` from the live selector's choice.

    A non-``lp`` strategy always carries a published reason; ``lp`` never does.
    """
    source = getattr(live, "chosen", None)
    reason = getattr(live, "reason", None)
    strategy = _SOURCE_TO_STRATEGY.get(source, "native")
    if strategy == "lp":
        return strategy, None
    reason = None if reason is None else str(reason)
    if reason in NG_FALLBACK_REASON_OPTIONS:
        return strategy, reason
    return strategy, _FALLBACK_REASON_MAP.get(reason, "unknown_fallback")


def apply_strategy(
    coordinator: Any, strategy: str | None = None, reason: str | None = None
) -> None:
    """Update the strategy fields of ``coordinator.insight``; never raises."""
    try:
        if strategy is None:
            strategy, reason = strategy_fields(getattr(coordinator, "ems_live", None))
        current = getattr(coordinator, "insight", None)
        if current is not None:
            coordinator.insight = replace(
                current, active_strategy=strategy, fallback_reason=reason
            )
    except Exception:
        _LOGGER.debug("Insight strategy update failed", exc_info=True)


#: One quarter; a closed quarter resolves at most MAX_SAMPLE_GAP_SECONDS after it.
_QUARTER = timedelta(minutes=15)
#: A quarter-boundary SoC sample counts only when taken this soon after the
#: boundary (about one call cycle); a later one would misstate the boundary.
#: Closed quarters a ``counter_pending`` record waits for the lagging counter.
COUNTER_BACKFILL_WINDOW_QUARTERS = 4
_ALLOC_SOC_TOLERANCE = timedelta(minutes=2)
#: Fallback for a quarter boundary without a sample inside the tolerance: the
#: nearest sample on either side within this bound (record only, ``soc_source``).
_ALLOC_SOC_NEAREST_BOUND = timedelta(minutes=5)
#: Bound on closed quarters awaiting the flow meter (a few refreshes' worth).
_PENDING_KEEP = 8
#: Closed holds kept waiting for their last window quarter, and the age (after
#: the end quarter) at which such a record is dropped.
HOLD_PENDING_MAX = 4
#: Longest step (minutes) one round adds to ``minutes_below_reserve``.
FLOOR_MINUTES_STEP_CAP_MIN = 15.0
HOLD_PENDING_MAX_AGE = 4 * _QUARTER


def _fill_reasons(fill: Any) -> str:
    """The distinct per-direction reasons of a counter fill, comma separated."""
    reasons = [r for r in (fill.charge_reason, fill.discharge_reason) if r]
    return ",".join(dict.fromkeys(reasons))


def _counter_detail(fill: Any) -> dict[str, str] | None:
    """Sub-reason per direction that ended as ``counter_unavailable``, or None."""
    detail = getattr(fill, "detail", None)
    if not isinstance(detail, dict):
        return None
    out = {
        name: sub
        for name, sub, reason in (
            ("charge", detail.get("charge"), fill.charge_reason),
            ("discharge", detail.get("discharge"), fill.discharge_reason),
        )
        if sub and reason == REASON_COUNTER_UNAVAILABLE
    }
    return out or None


def _fill_has_numbers(fill: Any) -> bool:
    """True when a counter fill holds a value for at least one direction."""
    return fill.charge_kwh is not None or fill.discharge_kwh is not None


def _measured_soc_kwh(coordinator: Any) -> float | None:
    """Measured stored energy in kWh; None without a usable percent or capacity."""
    try:
        percent = coordinator.read_soc_percent()
        config = getattr(coordinator, "config", None)
        capacity = getattr(config, "battery_capacity_kwh", None)
        if percent is None or capacity is None:
            return None
        percent, capacity = float(percent), float(capacity)
    except Exception:
        return None
    if not (math.isfinite(percent) and math.isfinite(capacity)) or capacity <= 0:
        return None
    return min(max(percent, 0.0), 100.0) / 100.0 * capacity


def _configured_wear_dc(coordinator: Any) -> float:
    """The resolved wear as the DC-discharge rate (EUR per DC kWh)."""
    return resolved_wear_dc(coordinator, apply_raise=WEAR_APPLY_RAISE).eur_per_dc_kwh


def wear_inputs_record(resolution: Any) -> dict[str, Any]:
    """The inputs behind a wear rate, as stored with a sealed day (total).

    ``cpy_known`` is ``False`` when the cycles-per-year estimate is missing.
    """
    inputs = getattr(resolution, "inputs", None)
    if not isinstance(inputs, Mapping):
        inputs = {}
    cpy = inputs.get("cpy_est")
    return {
        "cpy_est": cpy,
        "evidence_days": inputs.get("evidence_days"),
        "marginal_factor": inputs.get("marginal_factor"),
        "average": inputs.get("average_eur_per_dc_kwh"),
        "basis": inputs.get("wear_basis"),
        "cpy_known": (
            isinstance(cpy, (int, float))
            and not isinstance(cpy, bool)
            and math.isfinite(cpy)
        ),
    }


def _apply_totals(
    coordinator: Any,
    today: float | None,
    month: float | None,
    incomplete: tuple[float, float] = (0.0, 0.0),
    extra: Mapping[str, Any] | None = None,
) -> None:
    current = getattr(coordinator, "insight", None)
    if current is None:
        current = build_snapshot(
            None,
            plan_start=None,
            step_h=0.25,
            import_price_now=None,
            export_price_now=None,
            active_strategy="off",
            fallback_reason=None,
            solve_time_ms=None,
            net_today_eur=None,
            net_month_eur=None,
        )
    changes = {
        "net_today_eur": today,
        "net_month_eur": month,
        "incomplete_minutes_today": incomplete[0],
        "incomplete_minutes_month": incomplete[1],
        **(extra or {}),
    }
    if all(getattr(current, key) == value for key, value in changes.items()):
        return  # nothing changed: keep the same snapshot object
    coordinator.insight = replace(current, **changes)


#: Plan-only ``InsightSnapshot`` fields reset when a round fails without a plan.
_PLAN_FIELDS_CLEARED: Mapping[str, None] = dict.fromkeys(
    (
        "plan_horizon_end",
        "plan_horizon_h",
        "next_action",
        "next_action_reason",
        "plan_net_cost_eur",
        "plan_terminal_value_eur",
        "solve_time_ms",
        "plan_terminal_slope_eur_kwh",
        "plan_terminal_basis",
        "plan_horizon_steps",
        "plan_horizon_limit_reason",
        "plan_day2_pv_used",
        "plan_terminal_breakeven_avoided_ac_eur_kwh",
        "plan_terminal_detail",
        "plan_objective_breakdown",
    )
)

#: A quarter of the deferrable sub-meter above this many kWh counts as running.
START_ADVICE_THRESHOLD_KWH = 0.05
#: The device role whose learned run profile the start advice is for.
START_ADVICE_ROLE = "deferrable"


def _deferrable_days(coordinator: Any, role: str) -> list[float | None]:
    """One quarterly series of ``role`` from the stored days, oldest first.

    A missing day breaks the series with a ``None`` so no run spans it.
    """
    days = coordinator.store.days
    series: list[float | None] = []
    previous: date | None = None
    for day in sorted(days):
        values = getattr(days[day], "role_kwh", {}).get(role)
        if not values:
            continue
        if previous is not None and day - previous != timedelta(days=1):
            series.append(None)
        series.extend(values)
        previous = day
    return series


def _start_advice(coordinator: Any, prices: Any) -> StartAdvice | None:
    """Cheapest start window for the learned run profile; never raises.

    Index 0 of ``prices`` is the current quarter, so ``now`` is 0.
    """
    try:
        series = _deferrable_days(coordinator, START_ADVICE_ROLE)
        profile = learn_run_profile(
            series, start_threshold_kwh=START_ADVICE_THRESHOLD_KWH
        )
        if profile is None:
            return None
        return best_start_window(profile.shape_kwh, list(prices), range(len(prices)), 0)
    except Exception:
        _LOGGER.debug("Start advice failed", exc_info=True)
        return None


def _limit_from_state(state: Any, *, numeric_ok: bool) -> float | None:
    """The charger-level limit (A) from ``current``, or a numeric state.

    A legacy ``current_p1..3`` read-back counts as its maximum, the value the
    charger-level write sends.
    """
    attrs = getattr(state, "attributes", None)
    if attrs:
        try:
            if attrs.get("current") is not None:
                value = float(attrs["current"])
                if math.isfinite(value):
                    return value
            phases = [attrs.get(k) for k in ("current_p1", "current_p2", "current_p3")]
            if all(v is not None for v in phases):
                value = max(float(v) for v in phases)
                if math.isfinite(value):
                    return value
        except (TypeError, ValueError):
            pass
    if numeric_ok:
        try:
            amps = float(getattr(state, "state", None))
        except (TypeError, ValueError):
            return None
        if math.isfinite(amps):
            return amps
    return None


def _ev_limit_now(coordinator: Any) -> float | None:
    """The charger's present dynamic limit (A), or ``None``; never raises.

    Reads the optional read-back entity first (attribute ``current``, or a numeric
    state in A), then the attributes of the configured charger entity.
    """
    options = ev_options(coordinator)
    for key, numeric_ok in (
        (CONF_EV_LIMIT_READBACK_ENTITY, True),
        (CONF_EV_CHARGER_ENTITY, False),
    ):
        entity_id = options.get(key)
        if not isinstance(entity_id, str) or not entity_id:
            continue
        limit = _limit_from_state(
            coordinator.hass.states.get(entity_id), numeric_ok=numeric_ok
        )
        if limit is not None:
            return limit
    return None


def _ev_readback_none(coordinator: Any) -> bool:
    """True when no limit read-back source is configured and none yields a limit."""
    try:
        options = ev_options(coordinator)
        configured = options.get(CONF_EV_LIMIT_READBACK_ENTITY)
        if isinstance(configured, str) and configured:
            return False
        return _ev_limit_now(coordinator) is None
    except Exception:
        return False


async def _read_ev_limit(coordinator: Any) -> float | None:
    """The charger's present dynamic limit; ``None`` fails the write closed."""
    return _ev_limit_now(coordinator)


def _outage_state_of(coordinator: Any) -> str | None:
    """The previous refresh's published outage state, or None; never raises."""
    data = getattr(coordinator, "data", None)
    outage = data.get("outage") if isinstance(data, Mapping) else None
    state = outage.get("state") if isinstance(outage, Mapping) else None
    return None if state is None else str(state)


def lp_suspended_now(coordinator: Any) -> bool:
    """True while an outage holds the LP back; never raises, False in shadow mode.

    Also False while ``OUTAGE_EXECUTOR_WIRED`` is False: no code executes the
    outage plan yet, so suspending the LP would leave nothing steering.
    """
    try:
        if not outage_const.OUTAGE_EXECUTOR_WIRED:
            return False
        approval = getattr(coordinator, "outage_approval", None)
        stored = entry_options(coordinator).get(CONF_OUTAGE_AUTOMATIC_CONTROL)
        auto_on = effective_auto_control(
            stored,
            shadow_export_present=int(
                getattr(
                    getattr(
                        getattr(coordinator, "outage_shadow", None), "summary", None
                    ),
                    "cycles",
                    0,
                )
                or 0
            )
            > 0,
            simulation_approved=isinstance(approval, Mapping)
            and approval.get("simulation_approved") is True,
            shadow_forced=isinstance(approval, Mapping)
            and approval.get("shadow_forced") is True,
            shadow_days=shadow_day_count(approval),
            required_days=required_shadow_days(entry_options(coordinator)),
        )
        data = getattr(coordinator, "data", None)
        outage = data.get("outage") if isinstance(data, Mapping) else None
        state = outage.get("state") if isinstance(outage, Mapping) else None
        return lp_suspended(
            auto_control_on=auto_on,
            outage_confirmed=state == OutageState.CONFIRMED,
            recovering=state == OutageState.RECOVERING,
        )
    except Exception:
        _LOGGER.debug("LP suspension check failed", exc_info=True)
        return False


def _registry_entry_id(coordinator: Any) -> str | None:
    """Entry id whose registry cache the prime may read; ``None`` without an entry.

    A real coordinator always has its config entry. Without one (a bare test
    double) the prime still loads the override or bundled registry, it only skips
    the per-entry cache, exactly as before cached updates existed.
    """
    return getattr(getattr(coordinator, "entry", None), "entry_id", None)


def _with_reserve_attributes(
    coordinator: Any, reserve_source: str | None, explanation: Any
) -> Any:
    """Add ``reserve_level``, ``level_source`` and ``recovery_mode``.

    Runs for every action, including the hold at the reserve; the explanation
    is unchanged when the reserve data is unknown.
    """
    reserve = getattr(coordinator, "emergency_reserve", None)
    mode = resolve_recovery_mode(
        None if reserve is None else reserve.risk.level, reserve_source
    )
    if mode is None:
        return explanation
    return replace(
        explanation,
        recovery_mode=str(mode.mode),
        reserve_level=mode.level.name.lower(),
        level_source=mode.source,
    )


def _next_executable_moment(coordinator: Any, now: datetime | None) -> str | None:
    """Local label of the next LP charge/discharge command target, or None."""
    moment = dt_util.utcnow() if now is None else now
    best: datetime | None = None
    for target in getattr(coordinator, "execution_targets", None) or ():
        if target.get("plan_source") != "lp":
            continue
        if target.get("intent") not in ("grid_charge", "net_export"):
            continue
        try:
            start = datetime.fromisoformat(str(target["window_start"]))
        except (KeyError, ValueError):
            continue
        if start.tzinfo is None or start < moment:
            continue
        if best is None or start < best:
            best = start
    if best is None:
        return None
    return dt_util.as_local(best).strftime("%Y-%m-%d %H:%M")


EV_PLAN_SNAPSHOT_VERSION = 1
#: Heartbeat of the session part of the EV plan store (seconds).
EV_SESSION_SAVE_INTERVAL_S = 300.0


def _ev_manual_mode_blocked(coordinator: Any) -> str | None:
    """``mode_trial`` when the Control Mode is Proef, else None.

    Reuses ``ev_permission`` (handles the ``shadow`` alias). The EV control
    stage is deliberately not consulted: the manual path bypasses it.
    """
    code = ev_permission(coordinator.control_mode, True, None).blocker_code
    return code if code == BLOCKER_MODE_TRIAL else None


def _plan_energy(plan: Any) -> dict[str, float]:
    return {
        "charge_kwh": round(sum(float(s.charge_ac_kwh) for s in plan.steps), 3),
        "discharge_kwh": round(sum(float(s.discharge_ac_kwh) for s in plan.steps), 3),
    }


def _plan_penalty(plan: Any) -> float | None:
    """Comfort-slack penalty (EUR) inside a plan's objective, else ``None``."""
    if plan is None:
        return None
    value = getattr(getattr(plan, "breakdown", None), "penalty_eur", None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _excl_penalty(cost: Any, penalty: float | None) -> float | None:
    if cost is None or penalty is None:
        return None
    return float(cost) - penalty


def _lp_shadow_record(shadow: Any, baseline: Any) -> dict[str, Any]:
    """The ``write_feasibility.lp_shadow`` block of one shadow pre-pass."""
    second = shadow.second_plan
    with_cost = shadow.cost_with if second is not None else None
    without = shadow.cost_without
    penalty_without = _plan_penalty(baseline)
    penalty_with = _plan_penalty(second) if with_cost is not None else None
    excl_without = _excl_penalty(without, penalty_without)
    excl_with = _excl_penalty(with_cost, penalty_with)
    return {
        "solves": shadow.solves,
        "forbidden_hold_quarters": shadow.forbidden_hold_quarters,
        "cost_without": without,
        "cost_with": with_cost,
        "cost_difference": (
            with_cost - without
            if with_cost is not None and without is not None
            else None
        ),
        "energy_without": _plan_energy(baseline),
        "energy_with": _plan_energy(second) if with_cost is not None else None,
        "cost_without_excl_penalty": excl_without,
        "cost_with_excl_penalty": excl_with,
        "cost_difference_excl_penalty": (
            excl_with - excl_without
            if excl_with is not None and excl_without is not None
            else None
        ),
        "penalty_without": penalty_without,
        "penalty_with": penalty_with,
    }


#: Freshness rule for the EV power that is deducted from the import cap: the
#: reading must be ``HEALTH_OK`` under ``assess_reading`` with this maximum age.
EV_LOAD_MAX_AGE_S = DEFAULT_MAX_READING_AGE_S


def _ev_import_deduction_kw(options: Any, state: Any) -> float:
    """Measured EV power (kW) to deduct from the executed import cap, else 0.0.

    Only while the EV is outside the LP (stage not live), the car is charging and
    its power reading is fresh (``EV_LOAD_MAX_AGE_S``), finite and positive.
    """
    try:
        if ev_write_allowed(options) or state is None or not state.charging_now:
            return 0.0
        power = state.power_kw
        if state.power_health != HEALTH_OK or power is None:
            return 0.0
        power = float(power)
        return power if math.isfinite(power) and power > 0.0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _deliverable_ac_kwh(problem: Any, eta: float) -> float | None:
    """AC energy the battery can deliver above the active reserve (display cap).

    ``max(0, soc0 - floor) * eta`` on the planner's own state (the floor is the
    applied emergency floor of the first step, else the physical floor): the same
    quantity as ``battery_plan.state.deliverable_energy_ac_kwh``. It ignores
    inverter power limits, so it is an upper bound and the displayed figure can
    still be slightly generous. ``None`` when the inputs are missing.
    """
    try:
        battery = problem.battery
        capacity = float(battery.capacity_kwh)
        floor = capacity * float(battery.min_soc_frac)
        frac = getattr(problem, "emergency_floor_frac", None)
        if frac:
            want = min(max(float(frac[0]), 0.0), float(battery.max_soc_frac))
            floor = max(floor, want * capacity)
        cap = max(0.0, float(problem.soc0_kwh) - floor) * float(eta)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None
    return cap if math.isfinite(cap) else None


def _hold_display(
    coordinator: Any,
    explanation: Any,
    outcome: Any,
    problem: Any,
    eta: float,
    now: datetime | None,
) -> Any:
    """One amount and one alternative for a hold (display fields only).

    Source: the multiday net figure when that trade-off is shown, else the
    positive ``holding_benefit`` value. Gate inputs are not touched; the energy
    in the net figure is capped at the deliverable energy, for display only.
    """
    base = dt_util.utcnow() if now is None else now
    dates = [
        dt_util.as_local(base + timedelta(hours=STEP_H * i)).date()
        for i in range(len(outcome.plan.steps))
    ]
    net = multiday_tradeoff_net_eur(
        outcome.plan.steps,
        problem.import_price,
        dates,
        wear_eur_per_ac_kwh=_wear_eur_per_ac_kwh(problem),
        efficiency=eta,
        deliverable_ac_kwh=_deliverable_ac_kwh(problem, eta),
    )
    for_tomorrow = net is not None
    amount = net
    if amount is None:
        held_benefit = getattr(coordinator, "holding_benefit", None)
        value = (
            held_benefit.get("benefit_eur") if isinstance(held_benefit, dict) else None
        )
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and holding_benefit_explanation(Action.HOLD, float(value))
        ):
            amount = float(value)
    chosen, _idle = step_costs(
        outcome.plan.steps[0],
        soc0_kwh=problem.soc0_kwh,
        import_price=problem.import_price[0],
        export_price=problem.export_price[0],
        wear_eur_per_ac_kwh=_wear_eur_per_ac_kwh(problem),
    )
    return with_hold_display(
        explanation,
        amount,
        for_tomorrow=for_tomorrow,
        chosen_cost_eur=chosen.cost_eur,
    )


def _planned_boiler(inputs: Any) -> Any:
    """The boiler of this cycle: ``inputs.boiler``, else the planned load.

    A real ``PlannerInputs`` has no ``boiler`` field; the planned
    ``BoilerBufferLoad`` (with ``t_min_c`` and ``t_max_c``) sits in
    ``inputs.problem.loads``.
    """
    boiler = getattr(inputs, "boiler", None)
    if boiler is not None:
        return boiler
    loads = getattr(getattr(inputs, "problem", None), "loads", None) or ()
    for load in loads:
        if isinstance(load, BoilerBufferLoad):
            return load
    return None


@dataclass(frozen=True)
class _AircoView:
    """What the airco writer needs of one airco, whatever the inputs shape."""

    room_id: str | None
    name: str
    t_out_c: tuple[float, ...]
    start_temp_c: float
    heat_allowed: bool
    cool_allowed: bool


def _stub_airco_view(airco: Any, room_id: str | None, name: str) -> _AircoView | None:
    """View of a stub ``airco`` input (thresholds on the object itself)."""
    t_out = tuple(getattr(airco, "t_out_c", None) or ())
    if airco is None or not t_out:
        return None
    return _AircoView(
        room_id,
        name,
        t_out,
        airco.start_temp_c,
        t_out[0] < airco.heat_below_c,
        t_out[0] > airco.cool_above_c,
    )


def _load_airco_view(load: AircoLoad) -> _AircoView:
    """View of a planned ``AircoLoad``; step 0 gates as the bridge built them."""
    heat = load.heat_allowed
    cool = load.cool_allowed
    return _AircoView(
        load.room_id,
        load.name,
        tuple(load.t_out_c),
        load.start_temp_c,
        True if heat is None else bool(heat[0]),
        True if cool is None else bool(cool[0]),
    )


def _planned_aircos(inputs: Any) -> tuple[_AircoView, ...]:
    """The aircos of this cycle, first the single one, then per room.

    A real ``PlannerInputs`` has no ``airco``, ``aircos`` or ``airco_room_ids``
    field; the planned ``AircoLoad`` items (with their ``room_id``) sit in
    ``inputs.problem.loads``. Stub inputs that carry those attributes win.
    """
    views: list[_AircoView] = []
    single = _stub_airco_view(getattr(inputs, "airco", None), None, "airco")
    if single is not None:
        views.append(single)
    ids = tuple(getattr(inputs, "airco_room_ids", ()) or ())
    units = tuple(getattr(inputs, "aircos", ()) or ())
    if ids and len(units) == len(ids):
        for rid, name in airco_load_names(ids).items():
            view = _stub_airco_view(units[ids.index(rid)], rid, name)
            if view is not None:
                views.append(view)
    if views:
        return tuple(views)
    loads = getattr(getattr(inputs, "problem", None), "loads", None) or ()
    return tuple(_load_airco_view(x) for x in loads if isinstance(x, AircoLoad))


def _planned_room_names(inputs: Any) -> dict[str, str]:
    """Room id -> LP load name of this cycle (stub ids, else the loads)."""
    ids = tuple(getattr(inputs, "airco_room_ids", ()) or ())
    if ids:
        return airco_load_names(ids)
    return {v.room_id: v.name for v in _planned_aircos(inputs) if v.room_id}


@dataclass
class ShadowRunner:
    """Holds the planner loop, the last outcome and the solve timings."""

    loop: PlannerLoop = field(
        default_factory=lambda: PlannerLoop(
            lambda p, s: solve_joint_gated(p, time_limit_s=s), 10.0
        )
    )
    timings: SolveTimings = field(default_factory=SolveTimings)
    last_outcome: PlannerOutcome | None = None
    #: Write-budget pre-pass record of the last real solve (diagnostics), or ``None``.
    write_budget: dict[str, Any] | None = None
    #: Shadow run of the write-budget pre-pass while the option is off (the
    #: ``write_feasibility.lp_shadow`` block), or ``None``; cleared every run.
    write_budget_shadow: dict[str, Any] | None = None
    #: Shadow probe of the evening hold (option ``evening_hold_probe``): numbers
    #: per variant, never applied; ``None`` while the option is off; cleared every run.
    evening_hold_probe: dict[str, Any] | None = None
    #: Shadow planner variants (option ``planner_variant_shadow``): numbers per
    #: variant, never applied; ``None`` while the option is off; cleared every run.
    planner_variant_shadow: dict[str, Any] | None = None
    #: Per-local-day roll-up of the shadow variant records (last 14 days of this
    #: process, memory only, reset at restart); empty while the option is off.
    planner_variant_daily: dict[str, Any] = field(default_factory=dict)
    #: Option values of this run for the shadow variants; ``None`` outside a run.
    variant_context: VariantContext | None = None
    #: Latest round that produced no plan (since start; survives success and the
    #: suspend reset): ``at``, ``status``, ``reason``, ``input_reason`` (closed enums).
    last_failure: dict[str, Any] | None = None
    #: When the planner last ran for real (any non-idle outcome); health age source.
    last_solved_at: datetime | None = None
    #: Season level of the current step the plan in use was solved with.
    _solved_season: Any = None
    #: When the last season-triggered replan was requested (the dwell clock).
    _season_replan_at: datetime | None = None
    #: Cancel callback of the one pending debounce retry, or ``None``.
    _retry_unsub: Any = None
    #: The last good LP plan with its inputs; idle cycles keep the previous one.
    last_plan_view: LpPlanView | None = None
    #: Status of the last real (non-idle) solve; idle cycles keep it. Tells
    #: whether ``last_plan_view`` still belongs to the latest solve.
    last_solve_status: str | None = None
    last_reason: str | None = None
    #: Consecutive rounds skipped because the LP inputs could not be built.
    _skip_streak: int = 0
    #: When the last round that was not skipped started (a solve was attempted).
    _last_round_at: datetime | None = None
    #: Netting budget of the last bridge run (diagnostics only), or ``None``.
    netting: dict[str, Any] | None = None
    #: Hour (tz-aware, floored) of the last stored plan-input record.
    _plan_input_hour: datetime | None = None
    #: Plan-input records stored / refused by the evidence store (diagnostics).
    plan_inputs_written: int = 0
    plan_inputs_refused: int = 0
    #: Trigger of the last replan that actually ran (closed set, see loop.py).
    last_trigger: str | None = None
    #: When the last price event was seen and not yet answered by a replan.
    _price_event_at: datetime | None = None
    #: The last non-idle replan: trigger, reason, time, price-event latency.
    last_replan: dict[str, Any] | None = None
    #: Planned versus measured battery energy per closed quarter (96 = 24 h).
    plan_execution: PlanExecutionTrace = field(default_factory=PlanExecutionTrace)
    #: Closed quarters (traces and unplanned quarters) awaiting the flow meter's
    #: quarter; see ``_resolve_pending_quarters``. In memory only.
    pending_quarters: list[Any] = field(default_factory=list)
    #: Why the last cycle had no EV (closed set, see ev_inputs.py) or ``None``.
    ev_reason: str | None = None
    #: True while an outage holds the LP back (no write of any kind).
    suspended: bool = False
    ev_source: str | None = None
    _ev_target_source: str | None = None
    #: Per-day record of the inputs the EV plan used (diagnostics only).
    ev_input_days: dict[str, Any] = field(default_factory=dict)
    _ev_car_limit_pct: float | None = None
    _ev_planned_target_pct: float | None = None
    #: Shadow record of the last cycle with EV planning on; ``None`` otherwise.
    ev_plan: EvDevicePlan | None = None
    #: What the EV sensors show (charge plan, expected SoC, reason); ``None`` off.
    ev_view: EvPlanView | None = None
    #: Per device (``ev``, ``boiler``, ``airco``): whether this cycle's plan holds
    #: a command and the control mode it was judged under. Written once per
    #: cycle by each device's plan step; never a service call.
    would_write: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: EV writes stopped by the shadow gate (``ev_control_stage`` not ``live``).
    write_attempts_blocked: int = 0
    #: Committed-step samples (dp, lp, baseline) of the last 3 days; in memory.
    committed_samples: list[SequencedSample] = field(default_factory=list)
    #: Counts only, for diagnostics: evidence sections kept and quarters seen.
    evidence_sections_written: int = 0
    evidence_quarters_recorded: int = 0
    evidence_quarters_filled: int = 0
    #: ``"weather"``, ``"learned"`` or ``"legacy"``: where the last LP load series
    #: came from.
    load_source: str | None = None
    #: ``"corrected"`` or ``"legacy"``: where the last LP PV series came from.
    pv_source: str | None = None
    #: ``{filled_quarters, total_quarters, source}`` of the last run, ``source``
    #: being ``supplier`` or ``local_forecast``; ``None`` before any run.
    price_fill: dict[str, Any] | None = None
    #: Year-to-date grid totals of the last cycle (source and partial flag).
    year_totals: YearTotals | None = None
    #: Netting headroom of the last cycle (provenance for diagnostics).
    netting_headroom: NettingHeadroom | None = None
    #: Input ages and modelled quarters of the last run, read by ``LiveSelector``.
    input_guard: InputGuard | None = None
    #: Tariff assessment of the last run (read from the snapshot, never
    #: recomputed); ``None`` until a run happened, which the selector refuses.
    tariff_assessment: TariffAssessment | None = None
    tariff_gate: TariffGateState | None = None
    #: Season of the last run (diagnostics only; the plan ignores it); ``None``
    #: until a run happened.
    strategy_season: str | None = None
    #: Why curtailment is on or off in the last plan (diagnostics only).
    curtail_reason: str | None = None
    #: Start SoC before the LP clamp of the last run (recovery bookkeeping only).
    measured_soc_kwh: float | None = None
    #: Reserve-recovery status of the last run (diagnostics only).
    recovery_status: dict[str, Any] | None = None
    #: Plan-derived recovery fields of the last plan (diagnostics only).
    recovery_plan: dict[str, Any] | None = None
    #: Where the shadow count of non-steerable quarters is read from (the live
    #: selector); ``None`` leaves it out of the diagnostics.
    non_steerable_source: Any = None
    #: Set by the coordinator from its mode-1 gate evaluation: whether the device
    #: was recognised. Closed (False) until it says otherwise.
    recognition_ok: bool = False
    #: The last ``RecognitionReport`` the coordinator evaluated (``None`` before
    #: the first run). Diagnostics only: it never feeds a gate or the counter.
    recognition_report: Any = None
    #: Would-be ``pv_only_charge`` evidence from the shadow solve (diagnostics and
    #: the mode-1 flag only; nothing it sees is executed).
    shadow_evidence: ShadowEvidence = field(default_factory=ShadowEvidence)
    #: Estimated euro value of the shadow plan against the live plan at equal end
    #: SoC (diagnostics only); ``None`` until a comparable pair was solved.
    shadow_value: dict[str, Any] | None = None
    #: Outcome of the EV shadow joint solve (``ShadowJointResult``); ``None``
    #: while the option is off or it never ran. Memory only, never executed.
    shadow_joint: Any = None
    #: Would the import limit bind the executed plan (``executed_import_check``
    #: dict); ``None`` without a solved plan. Memory only, never executed.
    executed_import: dict[str, Any] | None = None
    #: Result of the extended-dispatch gate, set by the owner of the gate. Closed
    #: by default; it only adds ``pv_only_charge`` to the capability.
    extended_dispatch_open: bool = False
    pv_switch_open: bool = False
    #: Running net-return totals for the insight snapshot; in memory only.
    net_return: NetReturnAccumulator = field(default_factory=NetReturnAccumulator)
    #: ``(today, month)`` totals of the last ``feed_net_return``; in memory only.
    net_totals: tuple[float | None, float | None] = (None, None)
    #: True once the missing-SoC-source warning was logged (one per run).
    soc_source_warned: bool = False
    #: Purchase-value feed: per quarter ``[charge_kwh, grid_charge_kwh]`` estimate,
    #: the last sample moment and the first quarter seen by this run.
    _pv_acc: dict[datetime, list[float]] = field(default_factory=dict, init=False)
    _pv_last_sample: datetime | None = field(default=None, init=False)
    _pv_first_quarter: datetime | None = field(default=None, init=False)
    _backfill_last_quarter: datetime | None = field(default=None, init=False)
    _alloc_export: dict[datetime, float] = field(default_factory=dict, init=False)
    # Record-only: SoC (kWh) sampled at the first call inside each quarter.
    _alloc_soc: dict[datetime, float] = field(default_factory=dict, init=False)
    #: Every valid (time, SoC kWh) sample of the last two hours, for the
    #: nearest-sample fallback of a boundary without a first-call sample.
    _alloc_soc_samples: deque = field(
        default_factory=lambda: deque(maxlen=720), init=False
    )
    _alloc_last_sample: datetime | None = field(default=None, init=False)
    #: Emergency reserve sources and floors; inert while the feature is off.
    _emergency: EmergencyReserveRuntime = field(
        default_factory=EmergencyReserveRuntime, init=False
    )
    _sequence: int = field(default=0, init=False)
    _ev_spec: Any = None
    _ev_awaiting_authorization: bool = False
    #: SoC fraction (0..1) of the last cycle's healthy reading, else ``None``.
    _ev_soc: float | None = None
    _ev_soc_age_min: float | None = None
    #: First cycle of the current plug-in (``None`` while not connected).
    _ev_connected_since: datetime | None = None
    _ev_soc_age_source: str | None = None
    _ev_soc_unchanged_min: float | None = None
    _ev_soc_energy_entity: str | None = None
    _ev_soc_source: str | None = None
    _ev_soc_reason: str | None = None
    #: Last energy counter reading and the ``running_since`` it belongs to, and
    #: whether that session's counter was reset (estimate suppressed).
    _ev_energy_last: float | None = None
    _ev_energy_session: datetime | None = None
    _ev_energy_reset: bool = False
    #: Charger says the car is charging, and since when (shadow plan view).
    _ev_charging: bool = False
    #: Measured EV charging power (kW) deducted from the executed import cap.
    _ev_import_deduct_kw: float = 0.0
    _ev_running_since: datetime | None = None
    #: Delivered energy of the running session.
    _ev_energy: RunningEnergy = field(default_factory=RunningEnergy, init=False)
    #: Session part of the EV plan store: what the store holds or will hold
    #: (``None`` without a running session), and the session part loaded at
    #: setup that is tried once on the first cycle with a charger state.
    _ev_session: dict[str, Any] | None = None
    _ev_session_stored: dict[str, Any] | None = None
    #: Recent measured car power (kW) of a running session; in memory only.
    _ev_power_samples: deque = field(
        default_factory=lambda: deque(maxlen=EV_POWER_SAMPLES), init=False
    )
    _ev_power_cap_source: str | None = None
    _ev_power_cap_w: float | None = None
    _ev_window_source: str = "none"
    _ev_need_kwh_per_pct: float | None = None
    #: Option key that decided the connected state of the last cycle, else ``None``.
    _ev_connected_source: str | None = None
    #: Charger-versus-plug disagreement timer (in memory only).
    _ev_agreement: SourceAgreement = field(default_factory=SourceAgreement, init=False)
    _ev_mismatch_s: float | None = None
    _ev_source_disagreement: bool | None = None
    _ev_disagreement_flag: bool | None = None
    _ev_cycles: int = 0
    _ev_intent: EvIntent | None = None
    #: Manual charge-now: an on write was attempted / an off write must be retried.
    _ev_manual_active: bool = False
    _ev_manual_stop_pending: bool = False
    #: When the manual switch-on started and whether charging was confirmed.
    _ev_takeover_at: datetime | None = None
    _ev_takeover_confirmed: bool = False
    #: ``takeover_failed`` / ``authorization_required`` / ``status_unavailable``
    #: after a failed takeover.
    ev_takeover_failure: str | None = None
    #: Planned-quarter release check: when the release was seen sent, whether
    #: charging was confirmed, and the persistent failure marker
    #: (``authorization_required``) shown in the diagnostics ``ev_write`` block.
    _ev_planned_release_at: datetime | None = None
    _ev_planned_release_confirmed: bool = False
    ev_planned_release_failure: str | None = None
    #: (plan time, planned EV kW per step) of the last plan that had the EV.
    _ev_plan: tuple[datetime, tuple[float, ...]] | None = None
    #: Shadow side plan (kW, import price per quarter); never part of the LP.
    _ev_side: tuple[tuple[float, ...], tuple[float, ...]] | None = None
    #: Last side plan: (plan time, kW per quarter, price signature, spec key,
    #: delivered kWh at plan time); reused until a replan trigger fires.
    _ev_side_cache: tuple[Any, ...] | None = None
    #: Plan dict loaded from the EV plan store at setup; tried once by
    #: ``_ev_side_plan`` and then dropped.
    _ev_plan_stored: dict[str, Any] | None = None
    #: Last EV plan snapshot written to, or restored from, the store.
    _ev_plan_saved: dict[str, Any] | None = None
    #: Set when the EV plan snapshot changed and must be saved.
    _ev_plan_dirty: bool = False
    #: Outcome of the stored plan restore: restored, rejected:<reason>, empty.
    _ev_plan_restore_outcome: str | None = None
    #: Delivered EV kWh of the current session as read this cycle (None unknown).
    _ev_delivered_kwh: float | None = None
    #: Delivered kWh when the live LP plan in ``_ev_plan`` was solved; set only
    #: for a live (LP) plan, never for the shadow side plan.
    _ev_live_delivered0: float | None = None
    #: How often the side planner ran, and why the last replan happened.
    ev_planner_calls: int = 0
    ev_last_replan: str | None = None
    #: Planned target, car limit and target source the current side plan used.
    _ev_plan_target_pct: float | None = None
    _ev_plan_car_limit_pct: float | None = None
    _ev_plan_target_source: str | None = None
    # Weekly EV insight: one step per planned quarter, newest plan wins.
    ev_steps: deque[EvStep] = field(default_factory=lambda: deque(maxlen=672))
    ev_charger: Any = None
    #: Last-written charger limit and the result of the last write attempt.
    ev_write: EvWriteState = field(default_factory=EvWriteState)
    ev_adapter: EvAdapterState = field(default_factory=EvAdapterState)
    ev_plan_start: datetime | None = None
    #: Last-written boiler setpoint, the yield window (memory only) and intent.
    boiler_write: BoilerWriteState = field(default_factory=BoilerWriteState)
    boiler_ownership: OwnershipState = field(default_factory=OwnershipState)
    _boiler_intent: BoilerIntent | None = None
    #: Last seen state of the permit_boiler gate (None before the first cycle);
    #: only used for the ``boiler_release_on_gate_close`` edge.
    _boiler_gate_open: bool | None = None
    #: Base setpoint (``t_min_c``) seen on the last boiler cycle; None until then.
    _boiler_base_c: float | None = None
    #: Summary of the boiler row of the last solve (memory only); see
    #: ``last_boiler_plan_summary``.
    _last_boiler_plan_summary: dict[str, Any] | None = None
    #: Energy decomposition of the first solve of each local day (memory only,
    #: newest ``BOILER_DECOMPOSITION_DAYS``), for the last settled day.
    _boiler_decomposition_by_day: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    #: Devices left out of this round's plan after a build fault (per round).
    _snapshot_build_failed: tuple[str, ...] = ()
    _bridge_build_failed: tuple[str, ...] = ()
    _ev_build_failed: bool = False
    #: Last-written airco setpoint, the yield window (memory only) and intent.
    airco_write: AircoWriteState = field(default_factory=AircoWriteState)
    airco_ownership: OwnershipState = field(default_factory=OwnershipState)
    #: Per-unit state keyed by entity id. The first unit configured shares its
    #: state and yield window with ``airco_write`` / ``airco_ownership``.
    airco_units: dict[str, AircoWriteState] = field(default_factory=dict)
    airco_ownerships: dict[str, OwnershipState] = field(default_factory=dict)
    _airco_primary: str | None = None
    _airco_intent: AircoIntent | None = None
    # Previous intent per room (hysteresis state of the room-aware plan).
    _airco_room_intents: dict[str, AircoIntent] = field(default_factory=dict)
    # Last observed HA state per room (manual change observer).
    _room_observed: dict[str, RoomObservation] = field(default_factory=dict)
    _room_shadow: tuple[RoomShadow, ...] = ()
    # Executed plan kWh per room and quarter (epoch minutes), last 8 quarters.
    _room_planned_kwh: dict[str, dict[int, float]] = field(default_factory=dict)
    # Previous cumulative meter reading per room (kWh), for quarter deltas.
    _room_meter_last: dict[str, float | None] = field(default_factory=dict)

    def sync_suspension(self, coordinator: Any) -> None:
        """Update ``suspended`` from the outage state.

        On the True to False edge the old plan is discarded, so the first
        write after the outage comes from a fresh solve.
        """
        now_suspended = lp_suspended_now(coordinator)
        if self.suspended and not now_suspended:
            self.loop = PlannerLoop(self.loop._solve_fn, self.loop._time_limit_s)
            self.last_outcome = None
            self.last_solved_at = None
            self.last_plan_view = None
            self.last_solve_status = None
            self._last_boiler_plan_summary = None
            live = getattr(coordinator, "ems_live", None)
            if live is not None:
                live.discard_plan()
        self.suspended = now_suspended

    @staticmethod
    def _current_season(coordinator: Any) -> Any:
        """Season level of the current step; ``None`` while the reserve is off."""
        decision = getattr(coordinator, "emergency_reserve", None)
        if decision is None or not getattr(decision, "enabled", False):
            return None
        return getattr(decision, "current_season", None)

    def _season_events(self, season: Any, now: datetime) -> tuple[str, ...]:
        """``(SEASON,)`` when the season changed since the plan in use was solved.

        At most one such replan per ``min_dwell``, so a temperature oscillating
        around the season threshold cannot flap. Nothing is cleared or discarded:
        the held plan stays valid until the new solve lands.
        """
        if season is None or self._solved_season in (None, season):
            return ()
        last = self._season_replan_at
        if last is not None and now - last < RiskConfig().min_dwell:
            return ()
        return (SEASON,)

    def _ev_live_events_safe(self, coordinator: Any, now: datetime) -> tuple[str, ...]:
        try:
            return self._ev_live_events(coordinator, now)
        except Exception:
            _LOGGER.debug("EV live deviation check failed", exc_info=True)
            return ()

    def _ev_live_events(self, coordinator: Any, now: datetime) -> tuple[str, ...]:
        """``(EV_DEVIATION,)`` when the live EV plan and delivered energy diverge.

        Same rule and threshold as the shadow side plan (``replan_reason`` with
        ``REPLAN_DEVIATION_KWH``). Only for a plan solved by the live LP.
        """
        plan = self._ev_plan
        start = self._ev_live_delivered0
        delivered = self._ev_delivered_kwh
        if (
            plan is None
            or start is None
            or delivered is None
            or delivered < start  # a new session restarted the counter
            or self._ev_spec is None
            or not ev_write_allowed(ev_options(coordinator))
        ):
            return ()
        at, kw = plan
        reason = replan_reason(
            have_plan=True,
            prices_changed=False,
            spec_changed=False,
            exhausted=False,
            planned_kwh=planned_kwh_since(kw, at, now, _STEP.total_seconds()),
            delivered_kwh=delivered - start,
        )
        return (EV_DEVIATION,) if reason == REPLAN_DEVIATION else ()

    def _persist_boiler_plan(
        self, coordinator: Any, now: datetime, inputs: Any, outcome: Any
    ) -> None:
        """Store the planned boiler kWh of the quarters that have not started.

        Today and tomorrow, per civil day, in the learning store; never raises.
        Nothing is stored without a boiler row in the plan (the LP only adds one
        for an active boiler).
        """
        try:
            loads = getattr(getattr(outcome, "plan", None), "loads", None)
            if (
                outcome.status != STATUS_OK
                or not isinstance(loads, Mapping)
                or "boiler_buffer" not in loads
                or not len(loads["boiler_buffer"])
            ):
                return
            step_h = float(inputs.problem.step_h)
            per_step = max(1, round(step_h * 4))
            anchor = _quarter_floor(now).astimezone(UTC)
            tz = dt_util.get_default_time_zone()
            by_day: dict[date, dict[int, float]] = {}
            for k, value in enumerate(loads["boiler_buffer"]):
                kwh = float(value) * step_h / per_step
                for sub in range(per_step):
                    start = anchor + timedelta(minutes=15 * (k * per_step + sub))
                    if start <= anchor:
                        continue  # the running quarter has started: frozen
                    day = start.astimezone(tz).date()
                    index = index_for_start_utc(day, start, tz)
                    by_day.setdefault(day, {})[index] = kwh
            today = now.astimezone(tz).date()
            planned_at = dt_util.utcnow().isoformat()
            for day, planned in by_day.items():
                if day > today + timedelta(days=1):
                    continue
                first_open = max(
                    0,
                    index_for_start_utc(day, anchor + timedelta(minutes=15), tz),
                )
                coordinator.store.note_boiler_plan(
                    day,
                    tz,
                    planned,
                    first_open,
                    planned_at,
                    self._boiler_decomposition_by_day.get(day.isoformat()),
                )
        except Exception:
            _LOGGER.debug("Boiler plan persistence failed", exc_info=True)

    def _note_boiler_plan(
        self, now: datetime, inputs: Any, outcome: Any, coordinator: Any = None
    ) -> None:
        """Keep a small summary of the boiler row of this solve; never raises."""
        # A plan solved without the boiler (retry after an infeasible LP): the
        # boiler solve itself failed, so its status stays ``infeasible``.
        dropped = getattr(outcome, "boiler_dropped", False) is True
        summary: dict[str, Any] = {
            "solver_status": "infeasible" if dropped else str(outcome.status),
            "boiler_dropped": dropped,
            "boiler_dropped_reason": (
                getattr(outcome, "boiler_dropped_reason", None) if dropped else None
            ),
            "dropped_devices": list(getattr(outcome, "dropped_devices", ()) or ()),
            "dropped_reasons": dict(getattr(outcome, "dropped_reasons", {}) or {}),
            "input_build_failed": sorted(
                {
                    *self._snapshot_build_failed,
                    *self._bridge_build_failed,
                    *(("ev",) if self._ev_build_failed else ()),
                }
            ),
            "solved_at": dt_util.utcnow().isoformat(),
            "rows": None,
            "first_quarter": None,
            "last_quarter": None,
            "planned_kwh": None,
            "comfort_penalty_eur_per_c": None,
            "t_comfort_c": None,
        }
        try:
            planned_boiler = _planned_boiler(inputs)
            if planned_boiler is not None:
                summary["comfort_penalty_eur_per_c"] = float(
                    planned_boiler.comfort_penalty_eur_per_c
                )
                t_comfort = planned_boiler.t_comfort_c
                summary["t_comfort_c"] = None if t_comfort is None else float(t_comfort)
        except Exception:
            _LOGGER.debug("Boiler comfort settings unavailable", exc_info=True)
        try:
            loads = getattr(getattr(outcome, "plan", None), "loads", None)
            if outcome.status == STATUS_OK and isinstance(loads, Mapping):
                kw = loads.get("boiler_buffer")
                step_h = float(inputs.problem.step_h)
                anchor = _quarter_floor(now)
                used = [k for k, v in enumerate(kw or ()) if float(v) > 1e-9]
                # Boiler not in the plan: keep rows None, not 0 (#5443).
                if "boiler_buffer" in loads:
                    summary["rows"] = len(used)
                if used:
                    summary["first_quarter"] = (
                        anchor + timedelta(hours=step_h * used[0])
                    ).isoformat()
                    summary["last_quarter"] = (
                        anchor + timedelta(hours=step_h * used[-1])
                    ).isoformat()
                    summary["planned_kwh"] = round(
                        sum(float(kw[k]) for k in used) * step_h, 3
                    )
                summary["energy_decomposition"] = self._decompose_boiler_plan(
                    coordinator, now, kw, step_h
                )
        except Exception:
            _LOGGER.debug("Boiler plan summary failed", exc_info=True)
        self._last_boiler_plan_summary = summary

    def _decompose_boiler_plan(
        self, coordinator: Any, now: datetime, kw: Sequence[float], step_h: float
    ) -> dict[str, Any] | None:
        """Components of the next 24 h of the plan; keeps the first one per day."""
        if coordinator is None or not kw:
            return None
        inputs = _boiler_build(
            coordinator, entry_options(coordinator), len(kw), now, note=False
        )[1]
        if inputs is None:
            return None
        parts = boiler_energy_decomposition(inputs, kw, step_h)
        if not parts:
            return None
        basis = dict(boiler_draw_profile_summary())
        confident = basis.get("basis") in (SOURCE_OVERRIDE, SOURCE_LEARNED) or (
            basis.get("basis") == "median" and basis.get("basis_days", 0) >= 7
        )
        daily_th = sum(inputs.draw_kwh_th[:96])
        factor = basis.pop("conversion_factor", None)
        loss_th = basis.pop("conversion_loss_th_day", 0.0)
        planned_el = (
            round((daily_th + loss_th) / factor, 3)
            if isinstance(factor, (int, float)) and factor > 0
            else None
        )
        parts["draw_basis"] = basis | {
            "confident": confident,
            "daily_draw_kwh_th": round(daily_th, 3),
            "planned_draw_kwh_el": planned_el,
        }
        day = now.astimezone(dt_util.DEFAULT_TIME_ZONE).date().isoformat()
        store = self._boiler_decomposition_by_day
        if day not in store:
            store[day] = {**parts, "day": day, "solved_at": now.isoformat()}
            for old in sorted(store)[:-BOILER_DECOMPOSITION_DAYS]:
                del store[old]
        return parts

    def boiler_decomposition_for_day(self, day: str) -> dict[str, Any] | None:
        """Decomposition kept for a local day (``YYYY-MM-DD``), else ``None``."""
        found = self._boiler_decomposition_by_day.get(day)
        return dict(found) if found else None

    def last_boiler_plan_summary(self) -> dict[str, Any]:
        """Copy of the boiler row summary of the last solve; empty before one."""
        return dict(self._last_boiler_plan_summary or {})

    @property
    def last_round_at(self) -> datetime | None:
        """Time of the last non-skipped plan round, or ``None``."""
        return self._last_round_at

    @property
    def retry_pending(self) -> bool:
        """Whether a debounce/skip retry refresh is queued."""
        return self._retry_unsub is not None

    def cancel_retry(self) -> None:
        """Drop the pending debounce retry (unload)."""
        unsub, self._retry_unsub = self._retry_unsub, None
        if unsub is not None:
            unsub()

    def _note_skip(self, reason: str) -> None:
        """Log a skipped plan round: WARNING at the first, ERROR from the third.

        The first ``no_forecast`` skip before any round has succeeded (the
        startup grace) is expected and logged at INFO.
        """
        self._skip_streak += 1
        if self._skip_streak == 1:
            if reason == "no_forecast" and self._last_round_at is None:
                _LOGGER.info("EMS plan round skipped: %s", reason)
            else:
                _LOGGER.warning("EMS plan round skipped: %s", reason)
        elif self._skip_streak >= SKIP_ERROR_ROUNDS:
            _LOGGER.error(
                "EMS plan round skipped %d rounds in a row: %s",
                self._skip_streak,
                reason,
            )

    def _schedule_retry(self, coordinator: Any, delay_s: float) -> None:
        """Queue one refresh after ``delay_s``; never more than one is pending."""
        if self._retry_unsub is not None:
            return

        async def _fire(_now: Any) -> None:
            self._retry_unsub = None
            await coordinator.async_refresh()

        self._retry_unsub = async_call_later(coordinator.hass, delay_s, _fire)

    async def _async_write_budget(
        self,
        coordinator: Any,
        now: datetime,
        inputs: Any,
        outcome: PlannerOutcome,
    ) -> PlannerOutcome:
        """Optional pre-pass (option ``write_budget_constraint``, default off).

        The loop's solve is the baseline (solve 1). With the option on, the holds
        the write budget cannot carry out are forbidden and the plan is solved
        once more (at most 2 solves); any failure keeps the baseline plan.
        """
        if outcome.status != STATUS_OK or outcome.plan is None:
            return outcome
        enabled = bool(getattr(coordinator.config, "write_budget_constraint", False))
        problem = (
            inputs.fallback_problem
            if outcome.horizon_fallback and inputs.fallback_problem is not None
            else inputs.problem
        )
        allow_grid = bool(getattr(coordinator.config, "allow_grid_charging", True))

        def _infeasible(plan: Any) -> frozenset[int]:
            from .coordinator import write_budget_infeasible_steps

            # Start energy of each step (the plan carries the end energy): the
            # replay derives the planned SoC at a hold start from it.
            starts_kwh = [float(problem.soc0_kwh)] + [
                float(st.soc_kwh) for st in plan.steps[:-1]
            ]
            rows = [
                {
                    "start": r.start.isoformat(),
                    "action": r.action,
                    "battery_kw": r.battery_kwh * 4.0,
                    "soc_start_kwh": start_kwh,
                }
                for r, start_kwh in zip(
                    plan_to_quarter_rows(
                        plan,
                        now,
                        allow_grid,
                        dwell_run_shift=bool(
                            getattr(coordinator.config, "dwell_run_shift", False)
                        ),
                    ),
                    starts_kwh,
                    strict=False,
                )
            ]
            return write_budget_infeasible_steps(coordinator, rows, now)

        def _solve(p: Any) -> Any:
            return solve_joint_gated(p, time_limit_s=10.0)

        try:
            result = await coordinator.hass.async_add_executor_job(
                lambda: refine(
                    problem, outcome.plan, _solve, _infeasible, enabled=enabled
                )
            )
        except Exception:  # the pre-pass never fails the plan
            _LOGGER.debug("Write-budget pre-pass failed", exc_info=True)
            return outcome
        self.write_budget = result.to_dict()
        if not enabled:
            await self._async_write_budget_shadow(
                coordinator, problem, outcome.plan, _solve, _infeasible
            )
        if result.plan is outcome.plan:
            return outcome
        return replace(outcome, plan=result.plan)

    async def _async_write_budget_shadow(
        self,
        coordinator: Any,
        problem: Any,
        baseline: Any,
        solve: Any,
        infeasible: Any,
    ) -> None:
        """Measure the constrained plan while the option is off (never applied).

        Same pre-pass with ``enabled=True``; only the record
        ``write_budget_shadow`` is set, the active plan and the ``lp_constraint``
        record are not touched. The discharge margin of the option is not applied.
        """
        try:
            shadow = await coordinator.hass.async_add_executor_job(
                lambda: refine(problem, baseline, solve, infeasible, enabled=True)
            )
            self.write_budget_shadow = _lp_shadow_record(shadow, baseline)
        except Exception:  # a shadow measurement never fails the plan
            _LOGGER.debug("Write-budget shadow failed", exc_info=True)
            self.write_budget_shadow = None

    async def _async_evening_hold_probe(
        self, coordinator: Any, inputs: Any, outcome: PlannerOutcome
    ) -> None:
        """Shadow probe (option ``evening_hold_probe``, default off, never applied).

        Re-solves the problem in four variants in the executor and sets only
        ``evening_hold_probe``; the plan and the other records are not touched.
        Without the option no solve runs.
        """
        if not bool(getattr(coordinator.config, "evening_hold_probe", False)):
            return
        if outcome.status != STATUS_OK or outcome.plan is None:
            return
        problem = (
            inputs.fallback_problem
            if outcome.horizon_fallback and inputs.fallback_problem is not None
            else inputs.problem
        )

        def _solve(p: Any) -> Any:
            return solve_joint_gated(p, time_limit_s=10.0)

        try:
            self.evening_hold_probe = await coordinator.hass.async_add_executor_job(
                lambda: probe_evening_hold(problem, outcome.plan, _solve)
            )
        except Exception:  # a shadow measurement never fails the plan
            _LOGGER.debug("Evening hold probe failed", exc_info=True)
            self.evening_hold_probe = None

    async def _async_planner_variant_shadow(
        self,
        coordinator: Any,
        inputs: Any,
        outcome: PlannerOutcome,
        now: datetime | None = None,
    ) -> None:
        """Shadow variants (option ``planner_variant_shadow``, default off).

        Re-solves the live problem once per registered variant in the executor
        and sets only ``planner_variant_shadow``; the plan is not touched.
        """
        if not bool(getattr(coordinator.config, "planner_variant_shadow", False)):
            self.planner_variant_daily = {}
            return
        if outcome.status != STATUS_OK or outcome.plan is None:
            return
        problem = (
            inputs.fallback_problem
            if outcome.horizon_fallback and inputs.fallback_problem is not None
            else inputs.problem
        )
        ctx = replace(
            self.variant_context or VariantContext(),
            fallback_problem=inputs.fallback_problem,
        )

        def _solve(p: Any) -> Any:
            return solve_joint_gated(p, time_limit_s=10.0)

        try:
            self.planner_variant_shadow = await coordinator.hass.async_add_executor_job(
                lambda: run_variants(problem, outcome.plan, ctx, _solve)
            )
        except Exception:  # a shadow measurement never fails the plan
            _LOGGER.debug("Planner variant shadow failed", exc_info=True)
            self.planner_variant_shadow = None
        if self.planner_variant_shadow is not None:
            with contextlib.suppress(Exception):  # the roll-up never fails the plan
                self.planner_variant_daily = roll_up(
                    self.planner_variant_daily,
                    self.planner_variant_shadow,
                    dt_util.as_local(now or dt_util.utcnow()).date(),
                )

    async def async_run(
        self, coordinator: Any, now: datetime, view: RefreshView
    ) -> PlannerOutcome | None:
        """Plan once in shadow; returns the outcome, ``None`` without inputs."""
        self.write_budget_shadow = None
        self.evening_hold_probe = None
        self.planner_variant_shadow = None
        self.variant_context = None
        self.sync_suspension(coordinator)
        suspended = self.suspended
        steering = _live_steering(coordinator)
        try:
            self.plan_execution.note_steering(
                now, steering, _reserve_held_now(coordinator)
            )
        except Exception:
            _LOGGER.debug("Steering note failed", exc_info=True)
        if not self.recognition_ok:
            self.shadow_evidence.observe(VERDICT_NOT_RECOGNISED)
        sources: dict[str, str] = {}
        cfg = coordinator.config
        year_points = await async_read_year_points(
            coordinator.hass,
            getattr(cfg, "grid_import_energy_entity", None),
            getattr(cfg, "grid_export_energy_entity", None),
            netting_period_bounds(now, view.tz, _period_start(cfg))[0]
            - timedelta(hours=1),
            now,
        )
        self._snapshot_build_failed = ()
        self._bridge_build_failed = ()
        self._ev_build_failed = False
        snapshot = snapshot_from_refresh(coordinator, now, view, sources, year_points)
        self._snapshot_build_failed = tuple(snapshot.input_build_failed)
        self.year_totals = snapshot.year_totals
        self.netting_headroom = snapshot.netting_headroom
        from .ems_runtime.weather_notice import sync_weather_issue

        sync_weather_issue(coordinator)
        from .ems_runtime.registry_notice import (
            async_prime_registry,
            sync_future_period_issue,
            sync_price_supplier_issue,
            sync_registry_issue,
        )

        await async_prime_registry(coordinator.hass, _registry_entry_id(coordinator))
        sync_registry_issue(coordinator)
        extended = (
            entry_options(coordinator).get(CONF_HORIZON_EXTENDED_ENABLED, False) is True
        )
        sync_future_period_issue(
            coordinator,
            now,
            view.tz,
            MAX_STEPS_EXTENDED if extended else MAX_STEPS,
        )
        sync_price_supplier_issue(coordinator)
        source = sources.get("load")
        if source != self.load_source:
            _LOGGER.info("EMS shadow load series source: %s", source)
        self.load_source = source
        pv_source = sources.get("pv")
        if pv_source != self.pv_source:
            _LOGGER.info("EMS shadow PV series source: %s", pv_source)
        self.pv_source = pv_source
        filled = sum(snapshot.price_low_confidence)
        self.price_fill = {
            "filled_quarters": filled,
            "total_quarters": len(snapshot.price_low_confidence),
            "source": PRICE_SOURCE_LOCAL if filled else PRICE_SOURCE_SUPPLIER,
            **_fill_record(snapshot),
        }
        # Estimated = locally forecast quarters in the horizon (requirement 3).
        self.price_fill["prices_estimated"] = filled > 0
        self.price_fill["first_estimated_start"] = (
            self.price_fill.get("forecast_first_start") if filled > 0 else None
        )
        # Read-only shadow of the estimated-price cap, from the uncapped series.
        uncapped = tuple(getattr(snapshot, "imports_uncapped", ()) or ())
        self.price_fill["estimated_cap_shadow"] = (
            estimated_cap_shadow(uncapped, len(uncapped) - filled)
            if filled > 0 and len(uncapped) == len(snapshot.price_low_confidence)
            else None
        )
        self.input_guard = input_guard(snapshot)
        self.tariff_assessment = TariffAssessment(
            getattr(snapshot, "tariffs_confirmed", False),
            tuple(getattr(snapshot, "tariff_reasons", ())),
        )
        self.tariff_gate = getattr(snapshot, "tariff_gate", None)
        self.strategy_season = getattr(snapshot, "strategy_season", None)
        self.curtail_reason = curtail_decision(snapshot)[1]
        result = build_problem_inputs(snapshot)
        self._bridge_build_failed = tuple(result.device_build_failed)
        self.last_reason = result.reason
        self.netting = result.netting
        self.measured_soc_kwh = None
        self.recovery_status = None
        self.recovery_plan = None
        if result.reason != OK or result.inputs is None:
            skip_reason = result.reason if result.reason != OK else "no_inputs"
            self._note_skip(skip_reason)
            self.last_failure = {
                "at": now.isoformat(),
                "status": "skipped",
                "reason": skip_reason,
                "input_reason": skip_reason,
            }
            if skip_reason == NO_PRICES:
                # Links the skip to the price state shown by ``price_source``.
                self.last_failure["price_state"] = "none"
            if self._skip_streak < SKIP_ERROR_ROUNDS:
                self._schedule_retry(coordinator, SKIP_RETRY_SECONDS)
            self.ev_reason = None
            self.ev_source = None
            self.ev_plan = None
            self._ev_plan = None
            self.ev_view = None
            self.would_write.clear()
            return None
        self._skip_streak = 0
        self._last_round_at = now
        shadow_base = result.inputs.problem
        inputs = self._with_ev(coordinator, now, result.inputs)
        inputs = await self._emergency.async_prepare(
            coordinator, entry_options(coordinator), now, inputs
        )
        self.recovery_status = recovery_status(inputs.problem)
        self._share_plan_limits(result.inputs.problem)
        self._share_keep_option(entry_options(coordinator))
        self.measured_soc_kwh = getattr(
            result.inputs.problem, "recovery_soc0_kwh", None
        )
        season = self._current_season(coordinator)
        events = (
            *self._season_events(season, now),
            *self._ev_live_events_safe(coordinator, now),
        )
        outcome = await coordinator.hass.async_add_executor_job(
            self.loop.step, now, inputs, *((events,) if events else ())
        )
        outcome = await self._async_write_budget(coordinator, now, inputs, outcome)
        await self._async_evening_hold_probe(coordinator, inputs, outcome)
        self.variant_context = VariantContext(
            minimum_trade_gain_eur=float(
                getattr(snapshot, "minimum_trade_gain_eur", 0.0) or 0.0
            ),
            grid_charge_margin_eur_per_kwh=float(
                getattr(snapshot, "grid_charge_margin_eur_per_kwh", 0.0) or 0.0
            ),
            season=getattr(snapshot, "strategy_season", None),
            season_factor=season_margin_factor(
                getattr(snapshot, "strategy_season", None)
            ),
            local_hours=tuple(
                dt_util.as_local(
                    _quarter_floor(now) + timedelta(hours=i * inputs.problem.step_h)
                ).hour
                for i in range(inputs.problem.steps)
            ),
        )
        await self._async_planner_variant_shadow(coordinator, inputs, outcome, now)
        if outcome.trigger == SEASON and outcome.status == STATUS_OK:
            self._season_replan_at = now
        if outcome.retry_after_s is not None:
            self._schedule_retry(coordinator, outcome.retry_after_s)
        self.last_outcome = outcome
        if outcome.status in _FAILURE_STATUSES:
            self.last_failure = {
                "at": now.isoformat(),
                "status": outcome.status,
                "reason": outcome.trigger,
                "input_reason": self.last_reason,
            }
        if outcome.status != "idle":
            self.last_solved_at = dt_util.utcnow()
            self.last_solve_status = outcome.status
            self._note_boiler_plan(now, inputs, outcome, coordinator)
            self._persist_boiler_plan(coordinator, now, inputs, outcome)
        if outcome.status == STATUS_OK:
            self._solved_season = season
        await self._emergency.async_finish(coordinator, inputs, outcome)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            await self._async_shadow_pv_only(coordinator, inputs.problem, outcome.plan)
        if ev_options(coordinator).get("ev_shadow_joint_enabled"):
            await self._async_shadow_joint(coordinator, now, shadow_base)
        else:
            self.shadow_joint = None
        self._note_executed_import(coordinator, inputs, outcome)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            plan_view = _plan_view_with_expectation(
                outcome.plan,
                result.inputs.problem,
                now,
                view.tz,
                _measured_so_far_kwh(coordinator),
                modelled_price=snapshot.price_low_confidence,
            )
            # Display only: the cost inputs of this solve, for the per-quarter
            # alternative and benefit in the plan series.
            self.last_plan_view = replace(
                plan_view,
                wear_eur_per_ac_kwh=_wear_eur_per_ac_kwh(result.inputs.problem),
                tariff_assessment=self.tariff_assessment or TariffAssessment(False),
            )
        if outcome.horizon_fallback:
            _LOGGER.info(
                "EMS extended horizon timed out, planned the 48 h fallback instead"
            )
        self._set_insight(coordinator, now, result.inputs, outcome, view)
        self._set_trading_gain(coordinator, inputs, outcome)
        self._set_holding_benefit(coordinator, inputs, outcome)
        if outcome.trigger is not None:
            self.last_trigger = outcome.trigger
        if outcome.status != "idle":
            self._record_replan(outcome, now)
        if outcome.status != "idle":
            status = (
                outcome.status
                if outcome.status in (STATUS_OK, STATUS_TIMEOUT)
                else STATUS_ERROR
            )
            self.timings.record(outcome.solve_ms, status)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            try:
                self._record_committed(inputs, outcome.plan, now, view, snapshot)
            except Exception:
                _LOGGER.debug("Committed-step samples failed", exc_info=True)
            try:
                self._record_plan_inputs(coordinator, inputs, outcome, now, snapshot)
            except Exception:
                _LOGGER.debug("Plan-input record failed", exc_info=True)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            try:
                step = outcome.plan.steps[0]
                allow_grid = bool(
                    getattr(
                        getattr(coordinator, "config", None),
                        "allow_grid_charging",
                        True,
                    )
                )
                try:
                    no_command = step_has_no_battery_command(
                        step, now, allow_grid, _hold_executable_of(coordinator, now)
                    )
                except Exception:
                    # The plan record itself must survive a classification error.
                    no_command = False
                    _LOGGER.debug("No-battery-command check failed", exc_info=True)
                action: str | None = None
                price: float | None = None
                row_export_kwh: float | None = None
                row_battery_kwh: float | None = None
                try:
                    first_row = plan_to_quarter_rows(
                        outcome.plan,
                        now,
                        allow_grid,
                        dwell_run_shift=bool(
                            getattr(
                                getattr(coordinator, "config", None),
                                "dwell_run_shift",
                                False,
                            )
                        ),
                    )[0]
                    action = str(first_row.action)
                    row_export_kwh = float(first_row.grid_export_target_kwh)
                    row_battery_kwh = float(first_row.battery_kwh)
                except Exception:
                    _LOGGER.debug("Plan-execution action read failed", exc_info=True)
                try:
                    price = float(inputs.problem.import_price[0])
                except Exception:
                    _LOGGER.debug("Plan-execution price read failed", exc_info=True)
                hold_value: float | None = None
                try:
                    hold_value = hold_value_eur(inputs.problem, outcome.plan, 0)
                except Exception:
                    _LOGGER.debug("Plan-execution hold value failed", exc_info=True)
                if steering != STEERING_LP:
                    # The LP only solves in shadow: the native mode decides.
                    action = ACTION_NATIVE
                planned_kwh = step.charge_ac_kwh - step.discharge_ac_kwh
                modelled_kwh = self._modelled_self_consume_kwh(coordinator, action)
                if modelled_kwh is not None:
                    planned_kwh = modelled_kwh
                    if (
                        getattr(
                            getattr(coordinator, "config", None),
                            "planned_action_follows_model",
                            False,
                        )
                        is True
                    ):
                        # Option ``planned_action_follows_model``: the label
                        # agrees with the modelled number (#4797).
                        action = ACTION_SELF_CONSUME
                lp_row_action: str | None = action
                lp_row_kwh: float | None = planned_kwh
                try:
                    # Diagnostics only: an admitted, running target is the plan
                    # of its quarter, not the LP row a late re-plan re-solved.
                    admitted = admitted_target_for_quarter(
                        (
                            (getattr(coordinator, "data", None) or {}).get("control")
                            or {}
                        ).get("execution"),
                        _quarter_floor(now),
                    )
                except Exception:
                    admitted = None
                    _LOGGER.debug("Admitted target read failed", exc_info=True)
                if admitted is not None:
                    action, planned_kwh = admitted
                self.plan_execution.plan(
                    _quarter_floor(now),
                    planned_kwh,
                    no_command=no_command,
                    import_kwh=step.import_kwh,
                    day=_quarter_floor(now).astimezone(view.tz).date(),
                    action=action,
                    price=price,
                    hold_value_eur_kwh=hold_value,
                    tz=view.tz,
                    grid_export_target_kwh=row_export_kwh,
                    row_battery_kwh=row_battery_kwh,
                    lp_row_action=lp_row_action,
                    lp_row_kwh=lp_row_kwh,
                )
            except Exception:
                _LOGGER.debug("Plan-execution plan failed", exc_info=True)
        self._record_device_plans(coordinator, now, outcome)
        if not suspended or not ev_allowed_by_outage(_outage_state_of(coordinator)):
            # Outage blocks the EV: its off intent must also stop a charge while
            # the LP is suspended (confirmed or recovering).
            await self._write_ev(coordinator)
        # Suspended: boiler fallback only (no intent), so the TTL path still
        # restores the base setpoint during an outage.
        await self._write_boiler(
            coordinator, now, inputs, outcome, fallback_only=suspended
        )
        await self._observe_rooms(coordinator, now)
        self._compute_room_shadow(coordinator, now, inputs, outcome)
        if not suspended:
            await self._write_airco(coordinator, now, inputs, outcome)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            self._record_ev_week(inputs, outcome.plan, snapshot.prices_start or now)
        return outcome

    def _modelled_self_consume_kwh(
        self, coordinator: Any, action: str | None
    ) -> float | None:
        """Signed net battery AC energy (kWh) the plan view models for step 0.

        A hold the executor does not write runs as self-consumption: the plan
        view then shows ``self_consume`` with the modelled discharge, while the
        LP step has no battery flow (#3278). The value comes from the very series
        the plan view publishes, so the two cannot drift apart. ``None`` when
        the quarter is not such a modelled hold: the LP step's own energy stays.
        """
        if action != ACTION_HOLD or self.last_plan_view is None:
            return None
        try:
            from .sensor import _lp_series  # lazy: sensor imports this module

            view = self.last_plan_view
            rows = _lp_series(coordinator, view)
            # Step 0 of the plan is the quarter being recorded.
            if not rows or rows[0]["action"] != ACTION_SELF_CONSUME:
                return None
            kwh = float(rows[0]["battery_kw"]) * view.step_h
            return kwh if math.isfinite(kwh) else None
        except Exception:
            _LOGGER.debug("Modelled self-consume read failed", exc_info=True)
            return None

    def _record_ev_week(self, inputs: Any, plan: Any, plan_start: datetime) -> None:
        """Store the planned EV quarters for the weekly metrics; never raises."""
        try:
            spec = self._ev_spec
            loads = getattr(plan, "loads", None)
            side = self._ev_side
            if spec is not None and side is not None:
                loads = {spec.name: side[0]}
            if spec is None or not isinstance(loads, Mapping) or spec.name not in loads:
                self.ev_charger = None
                return
            problem = inputs.problem
            step_h = problem.step_h
            start = _quarter_floor(plan_start)
            kw = loads[spec.name]
            new = [
                EvStep(
                    start=start + i * timedelta(hours=step_h),
                    planned_kw=float(kw[i]),
                    price_eur_kwh=float(problem.import_price[i]),
                    pv_surplus_kw=max(0.0, problem.pv_kwh[i] - problem.load_kwh[i])
                    / step_h,
                    step_hours=step_h,
                )
                for i in range(min(len(kw), problem.steps))
            ]
            self.ev_steps = deque(merge_steps(self.ev_steps, new), maxlen=672)
            self.ev_charger = spec
            self.ev_plan_start = start
        except Exception:
            _LOGGER.debug("EV week steps failed", exc_info=True)

    def ev_week(self) -> EvWeek | None:
        """Weekly EV metrics, ``None`` without a charger or recorded steps."""
        if self.ev_charger is None or self.ev_plan_start is None or not self.ev_steps:
            return None
        return weekly_ev_metrics(self.ev_steps, self.ev_charger, self.ev_plan_start)

    def _set_trading_gain(self, coordinator: Any, inputs: Any, outcome: Any) -> None:
        """Store the trading gain of the plan just solved; never raises.

        Idle cycles keep the previous figure; a solve without a usable plan (or
        on the fallback horizon, whose problem is not ``inputs.problem``)
        removes it, so the report shows ``None`` instead of a stale number.
        """
        try:
            if outcome.status == "idle":
                return
            reports = coordinator.insight_reports
            raw = getattr(outcome.plan, "raw", None)
            gain = None
            if (
                outcome.status == STATUS_OK
                and raw is not None
                and not outcome.horizon_fallback
            ):
                gain = trading_gain_vs_self_consumption_eur(
                    inputs.problem,
                    raw,
                    soc_value_eur_kwh=self.net_return.stored_value_now(),
                )
            if gain is None:
                reports.pop("trading_gain", None)
            else:
                reports["trading_gain"] = gain
        except Exception:
            _LOGGER.debug("Trading gain failed", exc_info=True)

    def _set_holding_benefit(self, coordinator: Any, inputs: Any, outcome: Any) -> None:
        """Publish ``what_if.holding`` for a holding plan; never raises.

        Idle cycles keep the previous figure; any other cycle without a holding
        plan removes it, and a plan that does not hold costs no second solve.
        """
        try:
            if outcome.status == "idle":
                return
            report = None
            if (
                outcome.status == STATUS_OK
                and outcome.plan is not None
                and not outcome.horizon_fallback
            ):
                report = holding_benefit_report(
                    inputs.problem,
                    outcome.plan,
                    self.tariff_assessment or TariffAssessment(False),
                    soc_value_eur_kwh=self.net_return.stored_value_now(),
                )
            coordinator.holding_benefit = report
        except Exception:
            _LOGGER.debug("Holding benefit failed", exc_info=True)

    def _set_insight(
        self,
        coordinator: Any,
        now: datetime,
        inputs: Any,
        outcome: Any,
        view: RefreshView,
    ) -> None:
        """Set ``coordinator.insight`` from the LP plan; never raises.

        The strategy fields follow the live selector's last choice (``native``
        until it chose otherwise). A deliberately idle run without a plan keeps
        the previous plan fields and only refreshes the totals. A failed run
        (no plan, status other than ``idle``) clears the plan-only fields
        (``_PLAN_FIELDS_CLEARED``) so they go unknown instead of showing a
        stale plan; strategy and start-advice fields stay as they were.
        """
        try:
            problem = inputs.problem
            today, month = self.net_totals
            incomplete = self.net_return.incomplete_minutes(now, view.tz)
            if outcome.plan is None:
                _apply_totals(
                    coordinator,
                    today,
                    month,
                    incomplete,
                    {
                        **(_PLAN_FIELDS_CLEARED if outcome.status != "idle" else {}),
                        **self.net_return.snapshot_fields(),
                    },
                )
                return
            recovery_ctx = _recovery_context(problem)
            recovery_steps = (
                classify_recovery(outcome.plan, recovery_ctx)
                if recovery_ctx is not None
                else ()
            )
            self.recovery_plan = _recovery_plan_block(recovery_steps)
            strategy, reason = strategy_fields(getattr(coordinator, "ems_live", None))
            discharge_segments = problem.battery.discharge_segments(problem.step_h)
            coordinator.insight = build_snapshot(
                outcome.plan,
                plan_start=_quarter_floor(now),
                step_h=problem.step_h,
                import_price_now=problem.import_price[0],
                export_price_now=problem.export_price[0],
                active_strategy=strategy,
                fallback_reason=reason,
                solve_time_ms=outcome.solve_ms,
                net_today_eur=today,
                net_month_eur=month,
                incomplete_minutes_today=incomplete[0],
                incomplete_minutes_month=incomplete[1],
                start_advice=_start_advice(coordinator, problem.import_price),
                terminal_slope_eur_kwh=(
                    None
                    if problem.terminal is None
                    else problem.terminal.slopes_eur_kwh[0]
                ),
                terminal_basis=problem.terminal_basis,
                terminal_outlook=problem.terminal_outlook,
                terminal_shadow=problem.terminal_shadow,
                horizon_limit_reason=problem.horizon_limit_reason,
                day2_pv_used=problem.day2_pv_used,
                recovery=recovery_ctx,
                eta_discharge=(
                    discharge_segments[0].eta_discharge if discharge_segments else 1.0
                ),
                wear_eur_per_dc_kwh=problem.battery.wear_eur_per_dc_kwh,
                terminal=problem.terminal,
                soc_lo_kwh=(
                    problem.battery.capacity_kwh * problem.battery.min_soc_frac
                ),
                **self.net_return.snapshot_fields(),
            )
            self._set_decision_explanation(
                coordinator,
                inputs,
                outcome,
                recovery_steps[0] if recovery_steps else None,
                now,
            )
        except Exception:
            _LOGGER.debug("Insight snapshot failed", exc_info=True)

    #: The hold in progress (start quarter, day, SoC, DC kWh) or ``None``.
    _hold_open: dict[str, Any] | None = None
    #: Closed holds whose last window quarter was not resolved yet (memory only;
    #: lost on restart, the stored entry then keeps ``window_unresolved``).
    _hold_pending: list[dict[str, Any]] | None = None
    #: Reason the last closed hold got no physical cap (``None``: capped).
    hold_cap_reason: str | None = None

    def _track_hold(
        self,
        coordinator: Any,
        problem: Any,
        action: Any,
        now: datetime | None,
        planned_end: str | None = None,
    ) -> None:
        """Capture, settle and store hold periods (shadow; never raises).

        Read-only on the plan: copies values the round already has. A failure
        only logs and never reaches the control path.
        """
        try:
            base = dt_util.utcnow() if now is None else now
            self._hold_resolve_pending(coordinator, base)
            if action is Action.HOLD:
                self._hold_capture(coordinator, problem, base, planned_end)
                self._hold_note_load(problem, base)
            elif self._hold_open is not None:
                self._hold_close(coordinator, base)
        except Exception:
            _LOGGER.debug("Hold capture failed", exc_info=True)

    #: Time of the previous floor-minutes round (``None`` before the first).
    _floor_last: datetime | None = None

    def _track_floor_minutes(self, coordinator: Any, now: datetime | None) -> None:
        """Add the minutes since the previous round below the write floor.

        Record only (never raises, writes nothing to the inverter). The floor is
        ``battery_plan.reserve.write_floor_percent``, never the policy minimum.
        The step is capped at ``FLOOR_MINUTES_STEP_CAP_MIN``, so a refresh gap
        makes the day's total a lower bound. Without a SoC or floor read the
        field stays unset.
        """
        try:
            base = dt_util.utcnow() if now is None else now
            previous, self._floor_last = self._floor_last, base
            store = getattr(coordinator, "decision_day_store", None)
            plan = (getattr(coordinator, "data", None) or {}).get("battery_plan")
            floor = getattr(getattr(plan, "reserve", None), "write_floor_percent", None)
            soc = getattr(coordinator, "current_soc_percent", None)
            if store is None or isinstance(floor, bool) or isinstance(soc, bool):
                return
            if not isinstance(floor, (int, float)) or not isinstance(soc, (int, float)):
                return
            minutes = 0.0
            if previous is not None and soc < floor:
                step = (base - previous).total_seconds() / 60.0
                minutes = min(max(step, 0.0), FLOOR_MINUTES_STEP_CAP_MIN)
            store.add_minutes_below_reserve(
                dt_util.as_local(base).date().isoformat(), minutes
            )
        except Exception:
            _LOGGER.debug("Floor minutes not tracked", exc_info=True)

    def _hold_capture(
        self,
        coordinator: Any,
        problem: Any,
        now: datetime,
        planned_end: str | None = None,
    ) -> None:
        if self._hold_open is not None:
            return
        battery = problem.battery
        # Usable energy above the active floor (reserve included), read once at open.
        floor_kwh = _natural_floor_kwh(problem, 0)
        read_soc = getattr(coordinator, "_read_soc_percent", None)
        self._hold_open = {
            "start": _quarter_floor(now).isoformat(),
            "day": dt_util.as_local(now).date().isoformat(),
            "soc": read_soc() if callable(read_soc) else None,
            "kwh": max(0.0, float(problem.soc0_kwh) - floor_kwh),
            "wear": float(battery.wear_eur_per_dc_kwh),
            "planned_end": planned_end,
        }

    @staticmethod
    def _planned_hold_end(rows: Any) -> str | None:
        """Start of the first non-hold row after the leading HOLD run of ``rows``.

        The run is the contiguous HOLD rows from the opening quarter (row 0); the
        end of the last row when the whole horizon holds. ``None`` without rows.
        """
        rows = tuple(rows or ())
        if not rows or rows[0].action != ACTION_HOLD:
            return None
        for row in rows[1:]:
            if row.action != ACTION_HOLD:
                return row.start.isoformat()
        return rows[-1].end.isoformat()

    def _hold_capture_planned_end(
        self, coordinator: Any, plan: Any, now: datetime | None
    ) -> str | None:
        """Planned end of a hold about to open (``None``: rows unavailable)."""
        if self._hold_open is not None:
            return None
        try:
            config = getattr(coordinator, "config", None)
            rows = plan_to_quarter_rows(
                plan,
                dt_util.utcnow() if now is None else now,
                bool(getattr(config, "allow_grid_charging", True)),
                dwell_run_shift=bool(getattr(config, "dwell_run_shift", False)),
            )
            return self._planned_hold_end(rows)
        except Exception:
            _LOGGER.debug("Planned hold end not read", exc_info=True)
            return None

    def _hold_note_load(self, problem: Any, now: datetime) -> None:
        """Remember the house load (kWh) of the current quarter while holding.

        Basis: the planner's load of step 0 as read in the hold round (a
        forecast, the last round of a quarter wins); not a measurement.
        """
        opened = self._hold_open
        if opened is None:
            return
        try:
            load = float(problem.load_kwh[0])
        except (AttributeError, IndexError, TypeError, ValueError):
            return
        if math.isfinite(load):
            opened.setdefault("loads", {})[_quarter_floor(now).isoformat()] = load

    def _hold_close(self, coordinator: Any, now: datetime) -> None:
        opened, self._hold_open = self._hold_open, None
        if opened is None:
            return
        read_soc = getattr(coordinator, "_read_soc_percent", None)
        decision = HoldDecision(
            start_quarter=opened["start"],
            end_quarter=_quarter_floor(now).isoformat(),
            soc_start_pct=opened["soc"],
            soc_end_pct=read_soc() if callable(read_soc) else None,
            hold_kwh=opened["kwh"],
            planned_end=opened.get("planned_end"),
        )
        prices = {
            start.isoformat(): exp
            for start, (_imp, exp) in self._quarter_prices(coordinator).items()
        }
        config = getattr(coordinator, "config", None)
        cap, cap_reason = dischargeable_cap_kwh(
            decision.start_quarter,
            decision.end_quarter,
            opened.get("loads") or {},
            getattr(config, "battery_max_discharge_kw", None),
            getattr(config, "max_export_kw", None),
        )
        #: Why the last closed hold was not capped (None: capped); diagnostics only.
        self.hold_cap_reason = cap_reason
        settlement = settle_hold(
            decision,
            prices,
            opened["wear"],
            getattr(config, "battery_round_trip_efficiency_percent", None),
            max_dischargeable_kwh=cap,
        )
        settlement = with_early_end(
            settlement,
            prices,
            opened["wear"],
            getattr(config, "battery_round_trip_efficiency_percent", None),
        )
        export = self._hold_export_prices(coordinator, prices)
        settlement = self._hold_with_leak(
            settlement,
            decision.start_quarter,
            decision.end_quarter,
            export,
            getattr(config, "battery_round_trip_efficiency_percent", None),
        )
        self._hold_write(coordinator, opened["day"], encode_settlement(settlement))
        if (
            settlement.leak_reason == REASON_WINDOW_UNRESOLVED
            and decision.end_quarter > decision.start_quarter
        ):
            pending = [*(self._hold_pending or ())][-(HOLD_PENDING_MAX - 1) :]
            pending.append(
                {
                    "day": opened["day"],
                    "settlement": settlement,
                    "prices": export,
                }
            )
            self._hold_pending = pending

    @staticmethod
    def _hold_export_prices(coordinator: Any, prices: dict[str, Any]) -> dict[str, Any]:
        """Export price per quarter keyed by the UTC ISO start of the quarter."""
        return {
            datetime.fromisoformat(k).astimezone(UTC).isoformat(): v
            for k, v in prices.items()
        }

    def _hold_with_leak(
        self,
        settlement: HoldSettlement,
        start: str,
        end: str,
        export: dict[str, Any],
        round_trip_percent: Any = None,
    ) -> HoldSettlement:
        window = self._hold_leak_window(start, end)
        if not window.complete:
            settlement = with_leak(settlement, None, export, window.reason)
        else:
            settlement = with_leak(settlement, window.quarters, export)
        return self._hold_with_missed(
            settlement, start, end, export, round_trip_percent
        )

    def _hold_leak_window(self, start: str, end: str) -> Any:
        """Leak window plus the commanded-discharge quarters of the same window.

        A hold quarter that discharged although a command was written is in the
        commanded record only (never in ``hold_leak``), so it is added here and
        a real loss is never settled as 0. Record-only.
        """
        window = self.plan_execution.window_leak(start, end)
        if not window.complete:
            return window
        commanded = self.plan_execution.window_commanded(start, end)
        if not commanded.complete:
            return WindowLeak((), 0.0, False, commanded.reason)
        merged = dict(window.quarters)
        for key, kwh, _price in commanded.quarters:
            merged[key] = merged.get(key, 0.0) + kwh
        return WindowLeak(
            tuple(sorted(merged.items())), window.excluded_kwh, True, None
        )

    def _hold_with_missed(
        self,
        settlement: HoldSettlement,
        start: str,
        end: str,
        export: dict[str, Any],
        round_trip_percent: Any,
    ) -> HoldSettlement:
        """Fill the missed-hold fields from the commanded-discharge record."""
        window = self.plan_execution.window_commanded(start, end)
        if not window.complete:
            return with_missed_hold(settlement, None, round_trip_percent, window.reason)
        try:
            end_key = datetime.fromisoformat(end).astimezone(UTC).isoformat()
        except (TypeError, ValueError):
            end_key = end
        recharge = export.get(end_key) if isinstance(export, dict) else None
        return with_missed_hold(
            settlement,
            window.quarters,
            round_trip_percent,
            recharge_price_eur_kwh=recharge,
        )

    def _hold_resolve_pending(self, coordinator: Any, now: datetime) -> None:
        """Fill the leak of closed holds whose window has resolved since."""
        if not self._hold_pending:
            return
        current = _quarter_floor(now)
        keep: list[dict[str, Any]] = []
        for record in self._hold_pending:
            settlement = record["settlement"]
            d = settlement.decision
            window = self._hold_leak_window(d.start_quarter, d.end_quarter)
            if window.complete:
                export = {
                    **record["prices"],
                    **self._hold_export_prices(
                        coordinator,
                        {
                            start.isoformat(): exp
                            for start, (_i, exp) in self._quarter_prices(
                                coordinator
                            ).items()
                        },
                    ),
                }
                filled = with_leak(settlement, window.quarters, export)
                config = getattr(coordinator, "config", None)
                filled = self._hold_with_missed(
                    filled,
                    d.start_quarter,
                    d.end_quarter,
                    export,
                    getattr(config, "battery_round_trip_efficiency_percent", None),
                )
                self._hold_write(
                    coordinator, record["day"], encode_settlement(filled), True
                )
                continue
            end = datetime.fromisoformat(d.end_quarter)
            if current - end > HOLD_PENDING_MAX_AGE:
                continue  # stays stored as window_unresolved
            keep.append(record)
        self._hold_pending = keep

    @staticmethod
    def _hold_write(
        coordinator: Any, day: str, entry: dict[str, Any], replace: bool = False
    ) -> None:
        store = getattr(coordinator, "decision_day_store", None)
        if store is None:
            return
        row = store.get_row(day) or {}
        merge = replace_hold if replace else append_hold
        store.put_holds(day, merge(row.get("holds"), entry))

    def _set_decision_explanation(
        self,
        coordinator: Any,
        inputs: Any,
        outcome: Any,
        recovery: RecoveryStep | None = None,
        now: datetime | None = None,
    ) -> None:
        """Set ``coordinator.decision_explanation`` for ``ng_decision_explanation``.

        Uses the stored tariff assessment; without one the tariffs count as
        unconfirmed, so no euro figure is ever shown by default.
        """
        problem = inputs.problem
        snapshot = coordinator.insight
        action = None if snapshot is None else snapshot.next_action
        if action is None or not outcome.plan.steps:
            return
        if recovery is None:
            # Same classification as ``ng_next_action``: the translated row.
            config = getattr(coordinator, "config", None)
            head = plan_to_quarter_rows(
                outcome.plan,
                dt_util.utcnow() if now is None else now,
                bool(getattr(config, "allow_grid_charging", True)),
                dwell_run_shift=bool(getattr(config, "dwell_run_shift", False)),
            )[0]
            action = Action(advice_action(head.action))
        self._track_floor_minutes(coordinator, now)
        ShadowRunner._track_hold(
            self,
            coordinator,
            problem,
            action,
            now,
            self._hold_capture_planned_end(coordinator, outcome.plan, now)
            if action is Action.HOLD
            else None,
        )
        assessment = self.tariff_assessment or TariffAssessment(False)
        held = getattr(coordinator, "battery_held_at_floor", None)
        if action in HELD_OVERRIDE_ACTIONS and callable(held) and held() is True:
            coordinator.decision_explanation = _with_reserve_attributes(
                coordinator,
                self._emergency.reserve_source,
                explain_held_at_reserve(
                    _next_executable_moment(coordinator, now),
                    tariffs_confirmed=assessment.confirmed,
                ),
            )
            return
        segments = problem.battery.discharge_segments(problem.step_h)
        eta = segments[0].eta_discharge if segments else 1.0
        explanation = explain_decision(
            action,
            outcome.plan.steps[0],
            assessment,
            soc0_kwh=problem.soc0_kwh,
            import_price=problem.import_price[0],
            export_price=problem.export_price[0],
            wear_eur_per_ac_kwh=_wear_eur_per_ac_kwh(problem),
            recovery=recovery,
        )
        if action is Action.HOLD:
            explanation = _hold_display(
                coordinator, explanation, outcome, problem, eta, now
            )
        gate = getattr(outcome.plan, "charge_gate", None)
        if gate is not None and gate.reason:
            explanation = append_note(explanation, gate.reason, gate.reason)
        explanation = _with_reserve_attributes(
            coordinator, self._emergency.reserve_source, explanation
        )
        coordinator.decision_explanation = explanation

    def feed_net_return(self, coordinator: Any, now: datetime, view: Any) -> None:
        """Add this refresh's metered flows to the accumulator; never raises.

        Called once per coordinator refresh, independent of the LP: the flows
        and the SoC are measured, the prices come from the price service
        (``coordinator.current_prices``) and the wear from the configuration.
        An interval without a price counts as incomplete minutes.
        """
        try:
            store = getattr(coordinator, "net_return_store", None)
            if not self.net_return.restored:
                self.net_return.restore(getattr(store, "loaded", None), now, view.tz)
            flows = coordinator.read_flows()
            try:
                soc_pct: float | None
                try:
                    soc_pct = coordinator.read_soc_percent()
                    soc_pct = (
                        float(soc_pct)
                        if soc_pct is not None and math.isfinite(float(soc_pct))
                        else None
                    )
                except Exception:
                    soc_pct = None
                closed = self.plan_execution.sample(
                    now,
                    getattr(flows, "battery_charge_w", None),
                    getattr(flows, "battery_discharge_w", None),
                    getattr(flows, "grid_import_w", None),
                    getattr(flows, "grid_export_w", None),
                    soc_pct=soc_pct,
                    reserve_pct=_write_floor_pct_of(coordinator),
                    hold_active=_hold_active_of(coordinator),
                )
                if closed is not None:
                    self.pending_quarters.append(closed)
                    # Caps the window totals of ``daily_not_executed``.
                    self.plan_execution.battery_spec = baseline_battery_spec(
                        coordinator, now
                    )
                # A quarter without a plan only feeds the wear exposure counter.
                unplanned = self.plan_execution.take_unplanned()
                if isinstance(unplanned, UnplannedQuarter):
                    self.pending_quarters.append(unplanned)
            except Exception:
                _LOGGER.debug("Plan-execution sample failed", exc_info=True)
            try:
                self._resolve_pending_quarters(coordinator, now, view.tz)
            except Exception:
                _LOGGER.debug("Quarter resolution failed", exc_info=True)
            quarter_prices = self._quarter_prices(coordinator)
            price = quarter_prices.get(_quarter_floor(now))
            meter = getattr(coordinator, "battery_flow_meter", None)
            wear_res = resolved_wear_dc(coordinator, apply_raise=WEAR_APPLY_RAISE)
            self.net_totals = self.net_return.add(
                now,
                flows,
                _measured_soc_kwh(coordinator),
                price,
                view.tz,
                wear_res.eur_per_dc_kwh,
                quarter_prices,
                lambda: baseline_battery_spec(coordinator, now),
                resolve_coordinator_efficiency(coordinator).value_pct,
                getattr(
                    getattr(coordinator, "insight", None),
                    "plan_terminal_slope_eur_kwh",
                    None,
                ),
                meter.closed_quarter if isinstance(meter, BatteryFlowMeter) else None,
                wear_inputs_record(wear_res),
            )
            if self.net_return.no_soc_source and not self.soc_source_warned:
                self.soc_source_warned = True
                _LOGGER.warning(
                    "Net return cannot start: the battery SoC or capacity is "
                    "unavailable, so no day is accounted"
                )
            if store is not None:
                store.schedule_save(self.net_return.to_dict(now, view.tz))
            self._feed_purchase_value(
                coordinator, now, flows, quarter_prices, meter, view.tz
            )
        except Exception:
            _LOGGER.debug("Net-return accounting failed", exc_info=True)
            self.net_totals = (None, None)
        try:
            _apply_totals(
                coordinator,
                *self.net_totals,
                self.net_return.incomplete_minutes(now, view.tz),
                self.net_return.snapshot_fields(),
            )
        except Exception:
            _LOGGER.debug("Net-return insight update failed", exc_info=True)

    def _feed_purchase_value(
        self,
        coordinator: Any,
        now: datetime,
        flows: Any,
        quarter_prices: dict[datetime, tuple[float, float]],
        meter: Any,
        tz: Any = None,
    ) -> None:
        """Book the closed quarters into the purchase-value inventory (display only).

        Read-only on the plan: uses the metered DC charge and discharge of the
        quarter and the quarter prices of ``feed_net_return``. Never raises.
        """
        try:
            store = getattr(coordinator, "purchase_value_store", None)
            if store is None or not isinstance(meter, BatteryFlowMeter):
                return
            current = _quarter_floor(now)
            self._accrue_allocation_export(now, flows)
            self._accrue_grid_charge(now, flows)
            if self._pv_first_quarter is None:
                self._pv_first_quarter = current
            soc_kwh = _measured_soc_kwh(coordinator)
            self._sample_allocation_soc(now, soc_kwh)
            capacity = getattr(
                getattr(coordinator, "config", None), "battery_capacity_kwh", None
            )
            step = timedelta(minutes=15)
            last = store.last_quarter
            newest = current - step
            start = (
                newest
                if last is None
                else datetime.fromisoformat(last).astimezone(UTC) + step
            )
            if not store.verify_soc(soc_kwh, capacity):
                # Record only: the store is untouched, the quarters get a reason.
                self._record_skipped(
                    coordinator, start, newest, tz, REASON_SOC_UNVERIFIED, meter
                )
                return
            quarter = max(start, newest - 4 * step)
            self._record_skipped(
                coordinator,
                start,
                quarter - step,
                tz,
                REASON_CATCHUP_WINDOW,
                meter,
                consume_share=True,
            )
            while quarter <= newest:
                key = quarter.astimezone(UTC).isoformat()
                measured = meter.closed_quarter(quarter.astimezone(UTC))
                fill = None
                if measured is None:
                    # Quarters before this run started cannot be metered; the
                    # SoC comparison covers that gap. Later ones lose flow data.
                    if quarter >= self._pv_first_quarter:
                        pre = store.buckets
                        fill = self._counter_fill(coordinator, quarter, None)
                        store.mark_unknown(key, "unknown_flow")
                        self._record_battery_allocation(
                            coordinator,
                            quarter,
                            tz,
                            pre,
                            None,
                            None,
                            None,
                            fill=fill,
                            **self._boundary_socs(quarter, step),
                        )
                else:
                    if measured.coverage < MIN_QUARTER_COVERAGE:
                        fill = self._counter_fill(coordinator, quarter, measured)
                    charged, share = self._take_grid_share(quarter, measured)
                    prices = quarter_prices.get(quarter)
                    pre = store.buckets
                    if fill is not None and _fill_has_numbers(fill):
                        # Record only: the store never receives fill values.
                        store.mark_unknown(key, "unknown_flow")
                        fed = True
                    else:
                        fed = store.feed_quarter(
                            key,
                            charged if measured.coverage > 0 else None,
                            measured.discharge_kwh,
                            None if prices is None else prices[0],
                            None if prices is None else prices[1],
                            share,
                            soc_kwh,
                        )
                    if fed:
                        self._record_battery_allocation(
                            coordinator,
                            quarter,
                            tz,
                            pre,
                            measured,
                            share,
                            prices,
                            fill=fill,
                            **self._boundary_socs(quarter, step),
                        )
                    else:
                        self._record_battery_allocation(
                            coordinator,
                            quarter,
                            tz,
                            pre,
                            None,
                            None,
                            None,
                            reason=REASON_NOT_FED,
                        )
                quarter += step
            self._backfill_counter_quarters(coordinator, now, tz)
        except Exception:
            _LOGGER.debug("Purchase value feed failed", exc_info=True)

    def _boundary_socs(self, quarter: datetime, step: timedelta) -> dict[str, Any]:
        """Keyword arguments with the SoC at both quarter boundaries."""
        start_soc = self._boundary_soc_source(quarter)
        end_soc = self._boundary_soc_source(quarter + step)
        return {
            "soc_start_kwh": start_soc[0],
            "soc_end_kwh": end_soc[0],
            "soc_start_source": start_soc[1],
            "soc_end_source": end_soc[1],
        }

    @staticmethod
    def _counter_fill(coordinator: Any, quarter: datetime, measured: Any) -> Any:
        """Counter-delta estimate of a quarter with lost meter coverage.

        Record only. ``None`` when the coordinator keeps no counter samples
        (or the fill fails). A direction whose samples do not reach the
        quarter end gets ``counter_pending``; one without a usable counter
        gets ``counter_unavailable``; never a value and a reason together.
        """
        try:
            buffer = getattr(coordinator, "counter_samples", None)
            if buffer is None:
                return None
            start = quarter.astimezone(UTC)
            end = start + timedelta(minutes=15)
            rows = [
                buffer.samples(SENSOR_BATTERY_TOTAL_CHARGE),
                buffer.samples(SENSOR_BATTERY_TOTAL_DISCHARGE),
            ]
            pending = [bool(r) and r[-1][0] < end for r in rows]
            metered_c = metered_d = None
            if measured is not None:
                metered_c = measured.charge_kwh if measured.coverage > 0 else None
                metered_d = measured.discharge_kwh
            fill = fill_quarter(
                rows[0],
                rows[1],
                start,
                end,
                metered_charge_kwh=metered_c,
                metered_discharge_kwh=metered_d,
            )
            values = [fill.charge_kwh, fill.discharge_kwh]
            reasons: list[str | None] = []
            for i, value in enumerate(values):
                if pending[i]:
                    values[i] = None
                    reasons.append(REASON_COUNTER_PENDING)
                elif value is None:
                    reasons.append(REASON_COUNTER_UNAVAILABLE)
                else:
                    reasons.append(None)
            return replace(
                fill,
                charge_kwh=values[0],
                discharge_kwh=values[1],
                charge_reason=reasons[0],
                discharge_reason=reasons[1],
                detail=fill.detail,
            )
        except Exception:
            _LOGGER.debug("Counter fill failed", exc_info=True)
            return None

    def _record_skipped(
        self,
        coordinator: Any,
        first: datetime,
        last: datetime,
        tz: Any,
        reason: str,
        meter: Any = None,
        *,
        consume_share: bool = False,
    ) -> None:
        """Allocation records for closed quarters ``first..last`` the store skipped.

        Record only. A quarter the meter still holds gets its metered charge
        and grid share (discharge stays unknown, with ``reason`` added), so the
        register keeps the grid-charged energy; any other quarter gets a
        reason-only record. The store is never fed. ``consume_share`` drops the
        grid-share estimate of a quarter that will never be booked. Quarters
        before this run started are left out, and at most one day of quarters
        is written per call. Never raises.
        """
        try:
            store = getattr(coordinator, "purchase_value_store", None)
            step = timedelta(minutes=15)
            quarter = max(first, last - 95 * step, self._pv_first_quarter or first)
            while quarter <= last:
                measured = None
                if isinstance(meter, BatteryFlowMeter):
                    measured = meter.closed_quarter(quarter.astimezone(UTC))
                share = None
                if measured is not None:
                    acc = (
                        self._pv_acc.pop(quarter, None)
                        if consume_share
                        else self._pv_acc.get(quarter)
                    )
                    share = (
                        1.0
                        if acc is None or acc[0] <= 0
                        else min(1.0, max(0.0, acc[1] / acc[0]))
                    )
                self._record_battery_allocation(
                    coordinator,
                    quarter,
                    tz,
                    getattr(store, "buckets", None),
                    measured,
                    share,
                    None,
                    reason=reason,
                    charge_only=measured is not None,
                )
                quarter += step
        except Exception:
            _LOGGER.debug("Skipped quarter record failed", exc_info=True)

    def _sample_allocation_soc(self, now: datetime, soc_kwh: float | None) -> None:
        """Keep the SoC of the first call inside each quarter (record only)."""
        try:
            if soc_kwh is None or not _finite(soc_kwh):
                return
            quarter = _quarter_floor(now)
            self._alloc_soc_samples.append((now, float(soc_kwh)))
            if quarter not in self._alloc_soc and (
                now - quarter <= _ALLOC_SOC_TOLERANCE
            ):
                self._alloc_soc[quarter] = float(soc_kwh)
            horizon = quarter - timedelta(hours=2)
            for old in [q for q in self._alloc_soc if q < horizon]:
                del self._alloc_soc[old]
            while self._alloc_soc_samples and self._alloc_soc_samples[0][0] < horizon:
                self._alloc_soc_samples.popleft()
        except Exception:
            _LOGGER.debug("Allocation SoC sampling failed", exc_info=True)

    def _boundary_soc(self, boundary: datetime) -> float | None:
        """The SoC sampled at a quarter boundary, ``None`` when none is fresh."""
        return self._boundary_soc_source(boundary)[0]

    def _boundary_soc_source(
        self, boundary: datetime
    ) -> tuple[float | None, str | None]:
        """The boundary SoC and its source (``boundary`` or ``nearest``).

        The first call inside the tolerance after the boundary wins. Without
        one, the nearest sample on either side within
        ``_ALLOC_SOC_NEAREST_BOUND`` is used; otherwise ``(None, None)``.
        """
        boundary = _quarter_floor(boundary)
        value = self._alloc_soc.get(boundary)
        if value is not None:
            return value, "boundary"
        best: tuple[timedelta, float] | None = None
        for at, soc in self._alloc_soc_samples:
            gap = abs(at - boundary)
            if gap <= _ALLOC_SOC_NEAREST_BOUND and (best is None or gap < best[0]):
                best = (gap, soc)
        return (None, None) if best is None else (best[1], "nearest")

    def _accrue_allocation_export(self, now: datetime, flows: Any) -> None:
        """Integrate the grid export per quarter for the allocation record.

        Record only; its own sample clock, so the grid-charge estimate is
        untouched. Never raises.
        """
        try:
            last, self._alloc_last_sample = self._alloc_last_sample, now
            if last is None or not timedelta(0) < now - last <= timedelta(minutes=15):
                return
            export_w = getattr(flows, "grid_export_w", None)
            if export_w is None or not _finite(export_w):
                return
            hours = (now - last).total_seconds() / 3600.0
            quarter = _quarter_floor(last)
            self._alloc_export[quarter] = (
                self._alloc_export.get(quarter, 0.0)
                + max(0.0, float(export_w)) * hours / 1000.0
            )
            horizon = _quarter_floor(now) - timedelta(hours=2)
            for old in [q for q in self._alloc_export if q < horizon]:
                del self._alloc_export[old]
        except Exception:
            _LOGGER.debug("Allocation export accrual failed", exc_info=True)

    def _record_battery_allocation(
        self,
        coordinator: Any,
        quarter: datetime,
        tz: Any,
        pre: Any,
        measured: Any,
        share: float | None,
        prices: tuple[float, float] | None,
        *,
        soc_start_kwh: float | None = None,
        soc_end_kwh: float | None = None,
        soc_start_source: str | None = None,
        soc_end_source: str | None = None,
        reason: str = REASON_UNKNOWN_FLOW,
        charge_only: bool = False,
        fill: Any = None,
    ) -> None:
        """Store the per-quarter battery flow allocation (record only, never raises).

        ``pre`` is the bucket state from before the quarter was applied.
        ``measured is None`` records an all-``None`` entry with ``reason``
        (default ``unknown_flow``). Nothing reads the entry back into planning
        or control. ``charge_only`` records the metered charge of a quarter the
        store skipped: discharge, export and SoC stay unknown and ``reason`` is
        prepended to the record's own reasons.
        """
        export = (
            self._alloc_export.get(quarter)
            if charge_only
            else self._alloc_export.pop(quarter, None)
        )
        try:
            evidence = getattr(coordinator, "evidence_store", None)
            if evidence is None:
                return
            start = quarter.astimezone(UTC)
            if fill is not None and _fill_has_numbers(fill):
                self._record_counter_fill(
                    evidence,
                    quarter,
                    tz,
                    pre,
                    measured,
                    fill,
                    export,
                    soc_start_kwh,
                    soc_end_kwh,
                    soc_start_source,
                    soc_end_source,
                )
                return
            fill_reasons = "" if fill is None else _fill_reasons(fill)
            if REASON_COUNTER_PENDING in fill_reasons:
                # Counter lag: no numbers yet, a later pass may complete it.
                measured = None
                reason, fill_reasons = fill_reasons, ""
            charge = None
            if measured is not None and measured.coverage > 0:
                charge = measured.charge_kwh
            record = build_allocation_record(
                start,
                charge,
                share,
                None if measured is None or charge_only else measured.discharge_kwh,
                pre,
                export if measured is not None and not charge_only else None,
                None if prices is None else prices[0],
                None if prices is None else prices[1],
                soc_start_kwh=soc_start_kwh if measured is not None else None,
                soc_end_kwh=soc_end_kwh if measured is not None else None,
                soc_start_source=soc_start_source,
                soc_end_source=soc_end_source,
                idle_noise_kwh=BATTERY_IDLE_QUARTER_NOISE_KWH,
            )
            if measured is None:
                record["reason"] = reason
            elif charge_only:
                record["reason"] = ",".join(
                    dict.fromkeys([reason, *(record["reason"] or "").split(",")])
                ).strip(",")
            if fill_reasons:
                record["reason"] = ",".join(
                    dict.fromkeys(
                        [*(record["reason"] or "").split(","), *fill_reasons.split(",")]
                    )
                ).strip(",")
            detail = None if fill is None else _counter_detail(fill)
            if detail:
                record["counter_detail"] = detail
            local = start.astimezone(tz if tz is not None else UTC)
            day, key = local.date().isoformat(), local.strftime("%H:%M")
            current = (evidence.get_day(day) or {}).get(SECTION_BATTERY_ALLOCATION)
            if charge_only:
                old = ((current or {}).get("quarters") or {}).get(key)
                if old is not None and not is_reason_only(old):
                    return  # a booked record is never replaced by a recovery
            evidence.merge_section(
                day,
                SECTION_BATTERY_ALLOCATION,
                merge_allocation_quarter(current, key, record),
            )
        except Exception:
            _LOGGER.debug("Battery allocation record failed", exc_info=True)

    def _backfill_counter_quarters(
        self, coordinator: Any, now: datetime, tz: Any
    ) -> None:
        """Complete ``counter_pending`` and ``counter_unavailable`` quarters.

        Record only, once per closed quarter. The pending quarters are the
        allocation records whose reason holds ``counter_pending`` or
        ``counter_unavailable``; the evidence store is the only state, so a
        restart loses nothing. A ``counter_unavailable`` record is retried only
        inside the window and is not rewritten when its reason is unchanged. A
        quarter within
        the last ``COUNTER_BACKFILL_WINDOW_QUARTERS`` is filled from the counter
        samples when they reach its end (a partly pending one stays
        replaceable); an older one still pending gets ``counter_unavailable``.
        A booked (meter) record is never replaced and the purchase value store
        is never fed. Never raises.
        """
        try:
            evidence = getattr(coordinator, "evidence_store", None)
            if evidence is None:
                return
            current = _quarter_floor(now)
            if self._backfill_last_quarter == current:
                return
            self._backfill_last_quarter = current
            step = timedelta(minutes=15)
            store = getattr(coordinator, "purchase_value_store", None)
            pre = getattr(store, "buckets", None)
            for age in range(1, 97):
                quarter = current - age * step
                local = quarter.astimezone(UTC).astimezone(
                    tz if tz is not None else UTC
                )
                day, key = local.date().isoformat(), local.strftime("%H:%M")
                section = (evidence.get_day(day) or {}).get(SECTION_BATTERY_ALLOCATION)
                old = ((section or {}).get("quarters") or {}).get(key)
                if not isinstance(old, dict):
                    continue
                tokens = str(old.get("reason") or "").split(",")
                pending = REASON_COUNTER_PENDING in tokens
                if not (pending or REASON_COUNTER_UNAVAILABLE in tokens):
                    continue
                if not (
                    is_reason_only(old) or old.get("source") == SOURCE_COUNTER_DELTA
                ):
                    continue  # a booked record is never replaced
                if age > COUNTER_BACKFILL_WINDOW_QUARTERS:
                    if not pending:
                        continue  # an expired record is left as it is
                    kept = [t for t in tokens if t and t != REASON_COUNTER_PENDING]
                    kept.append(REASON_COUNTER_UNAVAILABLE)
                    expired = {
                        **old,
                        "reason": ",".join(dict.fromkeys(kept)),
                    }
                    evidence.merge_section(
                        day,
                        SECTION_BATTERY_ALLOCATION,
                        merge_allocation_quarter(section, key, expired),
                    )
                    continue
                fill = self._counter_fill(coordinator, quarter, None)
                if fill is None:
                    continue
                if _fill_has_numbers(fill):
                    steps = self._boundary_socs(quarter, step)
                    self._record_counter_fill(
                        evidence,
                        quarter,
                        tz,
                        pre,
                        None,
                        fill,
                        None,
                        steps["soc_start_kwh"],
                        steps["soc_end_kwh"],
                        steps["soc_start_source"],
                        steps["soc_end_source"],
                    )
                elif REASON_COUNTER_PENDING not in _fill_reasons(
                    fill
                ) and _fill_reasons(fill) != old.get("reason"):
                    resolved = {**old, "reason": _fill_reasons(fill)}
                    detail = _counter_detail(fill)
                    if detail:
                        resolved["counter_detail"] = detail
                    else:
                        resolved.pop("counter_detail", None)
                    evidence.merge_section(
                        day,
                        SECTION_BATTERY_ALLOCATION,
                        merge_allocation_quarter(section, key, resolved),
                    )
        except Exception:
            _LOGGER.debug("Counter backfill failed", exc_info=True)

    def _record_counter_fill(
        self,
        evidence: Any,
        quarter: datetime,
        tz: Any,
        pre: Any,
        measured: Any,
        fill: Any,
        export: float | None,
        soc_start_kwh: float | None,
        soc_end_kwh: float | None,
        soc_start_source: str | None,
        soc_end_source: str | None,
    ) -> None:
        """Store a quarter whose register figures come from the counter delta.

        The metered part (when there is one) plus the fill give the quarter
        total per direction; a direction the counter could not fill stays
        unknown and keeps its reason. Record only: the purchase value store
        is never fed here.
        """
        start = quarter.astimezone(UTC)
        metered_c = metered_d = 0.0
        if measured is not None:
            metered_c = measured.charge_kwh if measured.coverage > 0 else 0.0
            metered_d = measured.discharge_kwh
        charge = None if fill.charge_kwh is None else metered_c + fill.charge_kwh
        discharge = (
            None if fill.discharge_kwh is None else metered_d + fill.discharge_kwh
        )
        acc = self._pv_acc.pop(quarter, None)
        share = (
            1.0 if acc is None or acc[0] <= 0 else min(1.0, max(0.0, acc[1] / acc[0]))
        )
        record = build_allocation_record(
            start,
            charge,
            share,
            discharge,
            pre,
            export,
            None,
            None,
            soc_start_kwh=soc_start_kwh,
            soc_end_kwh=soc_end_kwh,
            soc_start_source=soc_start_source,
            soc_end_source=soc_end_source,
            counter_charge_kwh=charge,
            counter_discharge_kwh=discharge,
            source=SOURCE_COUNTER_DELTA,
            idle_noise_kwh=BATTERY_IDLE_QUARTER_NOISE_KWH,
        )
        extra = _fill_reasons(fill)
        if extra:
            record["reason"] = ",".join(
                dict.fromkeys([*(record["reason"] or "").split(","), extra])
            ).strip(",")
        detail = _counter_detail(fill)
        if detail:
            record["counter_detail"] = detail
        local = start.astimezone(tz if tz is not None else UTC)
        day, key = local.date().isoformat(), local.strftime("%H:%M")
        current = (evidence.get_day(day) or {}).get(SECTION_BATTERY_ALLOCATION)
        evidence.merge_section(
            day,
            SECTION_BATTERY_ALLOCATION,
            merge_allocation_quarter(current, key, record),
        )

    def _accrue_grid_charge(self, now: datetime, flows: Any) -> None:
        """Estimate per quarter how much of the charge came from the grid.

        The same attribution as the grid-charge ceiling: production surplus
        first, the grid second. An estimate, not a meter reading.
        """
        last, self._pv_last_sample = self._pv_last_sample, now
        if last is None or not timedelta(0) < now - last <= timedelta(minutes=15):
            return
        charge_w = getattr(flows, "battery_charge_w", None)
        if charge_w is None or not _finite(charge_w):
            return
        pv_w = getattr(flows, "pv_w", None)
        house_w = getattr(flows, "house_load_w", None)
        surplus_w = (
            max(0.0, float(pv_w) - float(house_w))
            if pv_w is not None and house_w is not None
            else 0.0
        )
        hours = (now - last).total_seconds() / 3600.0
        acc = self._pv_acc.setdefault(_quarter_floor(last), [0.0, 0.0])
        acc[0] += max(0.0, float(charge_w)) * hours / 1000.0
        acc[1] += max(0.0, float(charge_w) - surplus_w) * hours / 1000.0
        for old in [
            q for q in self._pv_acc if q < _quarter_floor(now) - timedelta(hours=2)
        ]:
            del self._pv_acc[old]

    def _take_grid_share(self, quarter: datetime, measured: Any) -> tuple[float, float]:
        """The metered charge and the grid share (0..1) of that quarter."""
        acc = self._pv_acc.pop(quarter, None)
        charge = float(measured.charge_kwh)
        if acc is None or acc[0] <= 0:
            # No estimate: value at the import price (the conservative side).
            return charge, 1.0
        return charge, min(1.0, max(0.0, acc[1] / acc[0]))

    @staticmethod
    def _quarter_prices(coordinator: Any) -> dict[datetime, tuple[float, float]]:
        """All-in ``(import, export)`` per quarter start from the price service."""
        try:
            rows = coordinator.priced_quarters()
        except Exception:
            return {}
        return {
            start: (float(imp), float(exp))
            for start, _market, imp, exp in rows
            if imp is not None and exp is not None and _finite(imp) and _finite(exp)
        }

    @staticmethod
    def _plan_input_extras(
        coordinator: Any, snapshot: Any, now: datetime, steps: int
    ) -> dict[str, Any]:
        """Per-quarter extras of the plan-input record; never raises."""
        start = _quarter_floor(now).astimezone(UTC)
        extras: dict[str, Any] = {"start": start.isoformat()}
        try:
            flags = getattr(snapshot, "price_low_confidence", None)
            if flags:
                extras["price_estimated"] = [
                    bool(flags[i]) if i < len(flags) else None for i in range(steps)
                ]
        except Exception:
            _LOGGER.debug("Plan-input estimated flags failed", exc_info=True)
        try:
            market: dict[datetime, Any] = {}
            for q_start, q_market, _imp, _exp in coordinator.priced_quarters():
                market[q_start.astimezone(UTC)] = q_market
            step = timedelta(minutes=15)
            extras["market_price"] = [
                market.get(start + i * step) for i in range(steps)
            ]
        except Exception:
            _LOGGER.debug("Plan-input market price failed", exc_info=True)
        try:
            weather = getattr(coordinator, "weather", None)
            if weather is None:
                extras["temperature_reason"] = "no_weather"
            else:
                selection = select_weather(
                    start,
                    steps,
                    current_c=observed_outdoor_c(
                        coordinator, entry_options(coordinator)
                    ),
                    **select_inputs(coordinator, weather, start),
                )
                if selection is None:
                    extras["temperature_reason"] = "no_selection"
                elif len(selection.temperature_c) != steps:
                    extras["temperature_reason"] = "length_mismatch"
                else:
                    extras["temperature_c"] = list(selection.temperature_c)
                    extras["temperature_source"] = getattr(
                        getattr(selection, "status", None), "source", None
                    )
        except Exception:
            _LOGGER.debug("Plan-input temperature failed", exc_info=True)
        return extras

    def _record_plan_inputs(
        self,
        coordinator: Any,
        inputs: Any,
        outcome: Any,
        now: datetime,
        snapshot: Any = None,
    ) -> None:
        """Store one plan-input record per hour and on every price_set/season.

        Read-only on the plan; the caller wraps this in try/except.
        """
        store = getattr(coordinator, "evidence_store", None)
        if store is None:
            return
        hour = now.replace(minute=0, second=0, microsecond=0)
        if outcome.trigger not in (PRICE_SET, SEASON) and self._plan_input_hour == hour:
            return
        try:
            extras = self._plan_input_extras(
                coordinator, snapshot, now, len(outcome.plan.steps)
            )
        except Exception:
            _LOGGER.debug("Plan-input extras failed", exc_info=True)
            extras = None
        record = build_plan_input_record(
            inputs.problem, outcome.plan, outcome.trigger, now, extras
        )
        if store.append_plan_input(now.date().isoformat(), record):
            self._plan_input_hour = hour
            self.plan_inputs_written += 1
        else:
            self.plan_inputs_refused += 1

    def _record_committed(
        self,
        inputs: Any,
        lp_plan: Any,
        now: datetime,
        view: RefreshView,
        snapshot: Any = None,
    ) -> None:
        """Keep the committed-step samples of this run; never writes.

        Approximation: for slot 0 the measured ``soc0_kwh`` (taken mid-quarter)
        starts a full-quarter step; for slot 1 the start is the LP projection.
        With ``plan_quarter_start_soc_anchor`` on (and a usable anchor) the bridge
        sets ``soc0_kwh`` to the quarter-start SoC, so this approximation is gone.
        """
        problem = inputs.problem
        k = 1
        b = problem.battery
        band = b.bands[0]
        slot_start = _quarter_floor(now) + k * timedelta(hours=problem.step_h)
        netting, feed_in = _slot_netting(snapshot, slot_start)
        # Flexible loads of the booked slot only (never a window sum), so the
        # baseline covers the same load as the LP step below.
        flex_load_kwh = (
            sum(
                float(arr[k])
                for arr in (getattr(lp_plan, "loads", None) or {}).values()
            )
            * problem.step_h
        )
        committed = CommittedInputs(
            slot_start=slot_start,
            dt_h=problem.step_h,
            load_kwh=problem.load_kwh[k],
            pv_kwh=problem.pv_kwh[k],
            import_price_eur_kwh=problem.import_price[k],
            export_price_eur_kwh=problem.export_price[k],
            wear_eur_per_dc_kwh=b.wear_eur_per_dc_kwh,
            capacity_kwh=b.capacity_kwh,
            soc_min_kwh=b.capacity_kwh * b.min_soc_frac,
            soc_max_kwh=b.capacity_kwh * b.max_soc_frac,
            max_charge_kw=b.max_charge_kw,
            max_discharge_kw=b.max_discharge_kw,
            eta_charge=band.eta_charge,
            eta_discharge=band.eta_discharge,
            soc_start_kwh=problem.soc0_kwh if k == 0 else lp_plan.steps[k - 1].soc_kwh,
            soc_value_eur_per_kwh=lp_plan.steps[k].stored_energy_value_eur_kwh,
            netting=netting,
            feed_in_price_eur_kwh=feed_in,
            flex_load_kwh=flex_load_kwh,
        )
        new = committed_steps(
            committed,
            lp=window_summary(summary_from_plan(lp_plan), k, 1),
            sequence=self._sequence + 1,
        )
        merged = dedupe_samples(self.committed_samples + new)
        newest = max(x.sample.slot_start for x in merged)
        self.committed_samples = [
            x for x in merged if newest - x.sample.slot_start <= _SAMPLE_RETENTION
        ]
        self._sequence += 1

    @staticmethod
    def _learn_achievable_power(coordinator: Any, trace: Any, now: datetime) -> None:
        """Feed a closed quarter to the achievable-power learner (never raises)."""
        try:
            state = getattr(coordinator, "achievable_power", None)
            if state is None:
                return
            config = coordinator.config
            # Band by the SoC at quarter START; the close SoC only as fallback.
            start_soc = getattr(trace, "soc_start_pct", None)
            changed = state.record_quarter(
                start_soc if start_soc is not None else coordinator.read_soc_percent(),
                trace.commanded_battery_kw,
                trace.measured_battery_kw,
                getattr(config, "battery_max_charge_kw", None),
                getattr(config, "battery_max_discharge_kw", None),
                now,
            )
            store = getattr(coordinator, "runtime_store", None)
            guard_changed = state.pop_dirty()
            if (changed or guard_changed) and store is not None:
                store.set_section("achievable_power", state.to_dict())
        except Exception:
            _LOGGER.debug("Achievable-power learning failed", exc_info=True)

    def _resolve_pending_quarters(
        self, coordinator: Any, now: datetime, tz: Any
    ) -> None:
        """Resolve closed quarters from the flow meter, then feed the consumers.

        A closed quarter waits until ``battery_flow_meter`` holds it, so the
        result does not depend on whether this refresh runs before or after
        the meter's first sample of the next quarter. Without a meter it
        resolves at once (``no_meter``); a meter that still lacks the quarter
        ``MAX_SAMPLE_GAP_SECONDS`` after its end resolves it as ``no_samples``.
        Only a resolved quarter reaches the evidence store, the learners and
        wear exposure.
        """
        meter = getattr(coordinator, "battery_flow_meter", None)
        keep: list[Any] = []
        for entry in self.pending_quarters:
            source_info = None
            if not isinstance(meter, BatteryFlowMeter):
                measured = no_meter_measurement()
            else:
                source_info = meter.source()
                held = meter.closed_quarter(entry.slot_start)
                deadline = (
                    entry.slot_start
                    + _QUARTER
                    + timedelta(seconds=MAX_SAMPLE_GAP_SECONDS)
                )
                if held is None and now < deadline:
                    keep.append(entry)
                    continue
                measured = resolve_quarter_measurement(
                    held,
                    MIN_QUARTER_COVERAGE,
                    self._counter_delta(coordinator, entry.slot_start),
                )
            if isinstance(entry, UnplannedQuarter):
                resolved_unplanned = replace(
                    entry,
                    measured_battery_kw=measured.kw,
                    measured_reason=measured.reason,
                )
                self._record_wear_exposure(coordinator, resolved_unplanned, tz)
                self._record_unplanned_history(coordinator, resolved_unplanned, tz)
                continue
            trace = self.plan_execution.resolve(
                entry.slot_start,
                measured.kw,
                measured.kwh,
                measured.source,
                measured.reason,
                measured.coverage,
                measured.abs_kw,
                measured.counter_reason,
                source_info,
                self._raw_over_limit(coordinator, entry.slot_start),
            )
            if trace is None:
                continue
            self._record_closed_quarter(coordinator, trace, tz)
            self._learn_achievable_power(coordinator, trace, now)
            self._record_wear_exposure(coordinator, trace, tz)
            self._update_advice(coordinator, trace, tz, now)
            self._update_reserve_raise(coordinator, trace, tz, now)
        self.pending_quarters = keep[-_PENDING_KEEP:]

    @staticmethod
    def _counter_delta(coordinator: Any, slot_start: Any) -> Any:
        """Counter delta of a quarter; None unless both counters are configured."""
        config = getattr(coordinator, "config", None)
        counters = getattr(coordinator, "battery_quarter_counters", None)
        if counters is None or not (
            getattr(config, "battery_charge_energy_entity", None)
            and getattr(config, "battery_discharge_energy_entity", None)
        ):
            return None
        return counters.delta(slot_start)

    @staticmethod
    def _record_wear_exposure(coordinator: Any, trace: Any, tz: Any) -> None:
        """Add a closed quarter to the wear exposure counter (never raises).

        Power is the closed trace's meter-based battery power; a quarter without
        one counts as missing (no instant read). No temperature source is read
        today.
        """
        try:
            state = getattr(coordinator, "wear_exposure", None)
            if state is None:
                return
            config = coordinator.config
            # Only the meter-based value; never a live read of the power entity.
            power_kw = trace.measured_battery_kw
            day = trace.slot_start.astimezone(tz).date().isoformat()
            throughput_kwh = None
            meter = getattr(coordinator, "battery_flow_meter", None)
            if isinstance(meter, BatteryFlowMeter):
                measured = meter.closed_quarter(trace.slot_start)
                if measured is not None and measured.coverage >= MIN_QUARTER_COVERAGE:
                    throughput_kwh = measured.charge_kwh + measured.discharge_kwh
            state.record_quarter(
                day,
                coordinator.read_soc_percent(),
                power_kw,
                getattr(config, "battery_capacity_kwh", None),
                measured_throughput_kwh=throughput_kwh,
            )
            store = getattr(coordinator, "runtime_store", None)
            if store is not None:
                store.set_section("wear_exposure", state.to_dict())
            trend = getattr(coordinator, "capacity_trend", None)
            changed = isinstance(trend, CapacityTrendState) and trend.update(
                datetime.fromisoformat(day).date(),
                state.days,
                config.battery_capacity_kwh,
            )
            if changed and store is not None:
                store.set_section("capacity_trend", trend.to_dict())
        except Exception:
            _LOGGER.debug("Wear exposure record failed", exc_info=True)

    @staticmethod
    def _update_advice(coordinator: Any, trace: Any, tz: Any, now: datetime) -> None:
        """Advance the advice hysteresis once per day (never raises).

        Advice only: reads the regret split, the findings, the plan's write
        floor and the learned limits; writes nothing but its own state.
        """
        try:
            state = getattr(coordinator, "advice_state", None)
            evidence = getattr(coordinator, "evidence_store", None)
            if state is None or evidence is None:
                return
            options = entry_options(coordinator)
            plan_reserve = getattr(
                (coordinator.data or {}).get("battery_plan"), "reserve", None
            )
            cutoff = read_discharge_cutoff_percent(getattr(coordinator, "hass", None))
            protection = physical_floor_percent(
                coordinator.config.battery_min_soc_percent, options, cutoff
            )
            power = getattr(coordinator, "achievable_power", None)
            changed = update_advice(
                state,
                regret_days=evidence.section_payloads("regret"),
                finding_days=evidence.section_payloads("findings"),
                inputs=floor_inputs(plan_reserve, options, cutoff, protection),
                bands=None if power is None else power.diagnostics(now)["bands"],
                day=trace.slot_start.astimezone(tz).date().isoformat(),
                now=now,
            )
            store = getattr(coordinator, "runtime_store", None)
            if changed and store is not None:
                store.set_section("advice_state", state.to_dict())
        except Exception:
            _LOGGER.debug("Advice update failed", exc_info=True)

    @staticmethod
    def _update_reserve_raise(
        coordinator: Any, trace: Any, tz: Any, now: datetime
    ) -> None:
        """Advance the bounded reserve raise once per day (never raises).

        Reads the regret split and the findings; writes only its own state,
        which the volatile floor hold reads. The cutoff setting is not touched.
        """
        try:
            state = getattr(coordinator, "reserve_raise", None)
            evidence = getattr(coordinator, "evidence_store", None)
            if state is None or evidence is None:
                return
            warranted, days = reserve_raise_evidence(
                evidence.section_payloads("regret"),
                evidence.section_payloads("findings"),
            )
            changed = state.update(
                warranted,
                days,
                trace.slot_start.astimezone(tz).date().isoformat(),
                now,
            )
            store = getattr(coordinator, "runtime_store", None)
            if changed and store is not None:
                store.set_section("reserve_raise", state.to_dict())
        except Exception:
            _LOGGER.debug("Reserve raise update failed", exc_info=True)

    @staticmethod
    def _raw_flow(coordinator: Any, slot_start: Any) -> tuple[float, float] | None:
        """Unfloored (charge, discharge) kWh of a quarter; None below coverage."""
        meter = getattr(coordinator, "raw_battery_flow_meter", None)
        if not isinstance(meter, BatteryFlowMeter):
            return None
        measured = meter.closed_quarter(slot_start)
        if measured is None or measured.coverage < MIN_QUARTER_COVERAGE:
            return None
        return measured.charge_kwh, measured.discharge_kwh

    @staticmethod
    def _raw_over_limit(
        coordinator: Any, slot_start: Any
    ) -> tuple[int | None, float | None, float | None, float | None, str | None]:
        """Over-limit evidence of a quarter from the raw meter, or a reason.

        ``(samples, discharge_kwh, charge_kwh, peak_w, reason)``; the values are
        None with a reason code, never 0 for unknown. Same coverage test as
        ``_raw_flow``. Evidence only.
        """
        none = (None, None, None, None)
        meter = getattr(coordinator, "raw_battery_flow_meter", None)
        if not isinstance(meter, BatteryFlowMeter):
            return (*none, OVER_LIMIT_NO_RAW_METER)
        if meter.limits() is None:
            return (*none, OVER_LIMIT_NO_LIMITS)
        measured = meter.closed_quarter(slot_start)
        if measured is None or measured.coverage < MIN_QUARTER_COVERAGE:
            return (*none, OVER_LIMIT_LOW_COVERAGE)
        if measured.over_limit_samples is None:
            # The quarter closed before the limits were known.
            return (*none, OVER_LIMIT_NO_LIMITS)
        return (
            measured.over_limit_samples,
            measured.over_limit_discharge_kwh,
            measured.over_limit_charge_kwh,
            measured.peak_w,
            None,
        )

    def _record_closed_quarter(self, coordinator: Any, trace: Any, tz: Any) -> None:
        """Store the plan and execution of a closed quarter (never raises).

        In-memory merge with a delayed save; a read-only partition refuses the
        write quietly.
        """
        try:
            store = getattr(coordinator, "evidence_store", None)
            if store is None:
                return
            day, key = quarter_key(trace, tz)
            capacity_kwh = getattr(
                getattr(coordinator, "config", None), "battery_capacity_kwh", None
            )
            execution = execution_entry(trace)
            flagged = getattr(coordinator, "is_outage_quarter", None)
            if callable(flagged) and flagged(trace.slot_start) is True:
                execution["outage"] = True
            external = self._external_installation_quarter(coordinator, trace)
            if external:
                execution[EXTERNAL_INSTALLATION] = True
            basis = getattr(coordinator, "meter_basis_for", None)
            meter_basis = basis(trace.slot_start) if callable(basis) else (None, None)
            grid_p1_net = _grid_p1_net_of(coordinator, trace.slot_start)
            raw_flow = self._raw_flow(coordinator, trace.slot_start)
            entries = (
                (SECTION_PLANS, plan_entry(trace, self.committed_samples)),
                (SECTION_EXECUTION, execution),
                (
                    SECTION_QUARTER_HISTORY,
                    history_entry(
                        trace,
                        capacity_kwh,
                        meter_basis,
                        raw_flow,
                        self._history_prices(coordinator, trace, tz),
                        grid_p1_net,
                        self._counter_fill_of_quarter(store, day, key),
                    ),
                ),
            )
            for section, entry in entries:
                if external and section == SECTION_QUARTER_HISTORY:
                    entry = {**entry, EXTERNAL_INSTALLATION: True}
                current = (store.get_day(day) or {}).get(section)
                merged = merge_quarter(current, key, entry)
                if store.merge_section(day, section, merged):
                    self.evidence_sections_written += 1
            self.evidence_quarters_recorded += 1
            self._record_shadow_boiler_row(coordinator, trace, tz)
            self._record_shadow_climate_rows(coordinator, trace, tz)
            self._record_shadow_ev_rows(coordinator)
            self._fill_history_gaps(store, trace, day, tz)
        except Exception:
            _LOGGER.debug("Evidence quarter record failed", exc_info=True)

    @staticmethod
    def _counter_fill_of_quarter(
        store: Any, day: str, key: str
    ) -> tuple[float | None, float | None] | None:
        """Counter estimate (charge, discharge kWh) of the quarter's allocation record.

        None when there is no record or it holds no estimate. Read only.
        """
        section = (store.get_day(day) or {}).get(SECTION_BATTERY_ALLOCATION)
        record = ((section or {}).get("quarters") or {}).get(key)
        if not isinstance(record, dict):
            return None
        charge = record.get("counter_battery_charge_kwh")
        discharge = record.get("counter_battery_discharge_kwh")
        if charge is None and discharge is None:
            return None
        return charge, discharge

    def _external_installation_quarter(self, coordinator: Any, trace: Any) -> bool:
        """Whether a restart, install, update or reload disrupted this quarter.

        The window starts at the setup stamp of ``last_reload_reason`` and runs
        to the end of the open restart-gate recovery, if any. Record only;
        never raises.
        """
        try:
            reason = getattr(coordinator, "last_reload_reason", None)
            at = reason.get("at") if isinstance(reason, dict) else None
            if not isinstance(at, str):
                return False
            begin = datetime.fromisoformat(at)
            end = None
            chain = getattr(self.non_steerable_source, "chain", None)
            if getattr(chain, "recovery_started_at", None) is not None:
                end = getattr(chain, "recovery_deadline", None)
            return quarter_overlaps_restart(trace.slot_start, begin, end)
        except Exception:
            return False

    @staticmethod
    def _history_prices(
        coordinator: Any, trace: Any, tz: Any
    ) -> tuple[Any, Any, Any, Any]:
        """``(export, market, price_estimated, reason)`` of a closed quarter.

        Export and market price come from ``priced_quarters()`` by quarter
        start, the estimated flag from the plan-input archive of the quarter's
        day and the day before. A failing lookup leaves its values None.
        """
        export = market = estimated = reason = None
        try:
            priced = getattr(coordinator, "priced_quarters", None)
            for start, mkt, _imp, exp in priced() if callable(priced) else ():
                if start == trace.slot_start:
                    export, market = exp, mkt
                    break
        except Exception:
            _LOGGER.debug("Quarter price lookup failed", exc_info=True)
        try:
            store = getattr(coordinator, "evidence_store", None)
            day = trace.slot_start.astimezone(tz).date()
            records: list[Any] = []
            for d in (day - timedelta(days=1), day):
                section = (store.get_day(d.isoformat()) or {}).get(
                    SECTION_PLAN_INPUTS
                ) or {}
                records.extend(section.get("records") or ())
            estimated, reason = estimated_for(records, trace.slot_start)
        except Exception:
            _LOGGER.debug("Quarter estimated flag lookup failed", exc_info=True)
        return export, market, estimated, reason

    @staticmethod
    def _record_shadow_boiler_row(coordinator: Any, trace: Any, tz: Any) -> None:
        """Put the boiler shadow row of a closed quarter in the log (never raises).

        Plan and measurement come from the day record, the price from the day's
        price series; an unknown input stays ``None`` with a reason.
        """
        try:
            log = getattr(coordinator, "shadow_log_store", None)
            if log is None:
                return
            day = trace.slot_start.astimezone(tz).date()
            record = getattr(getattr(coordinator, "store", None), "days", {}).get(day)
            planned = measured = price = None
            ev_kwh = import_kwh = None
            if record is not None:
                index = index_for_start_utc(day, trace.slot_start, tz)

                def _at(series: Any) -> Any:
                    ok = isinstance(series, list) and 0 <= index < len(series)
                    return series[index] if ok else None

                planned = _at(record.boiler_planned_kwh)
                measured = _at((record.role_kwh or {}).get("boiler"))
                prices = coordinator._prices_for_day(day, record.interval_count)
                price = _at(prices[0]) if prices else None
                ev_kwh = _at(record.ev)
                import_kwh = _at(record.grid_import)
            log.put(
                build_shadow_row(
                    trace.slot_start,
                    COMPONENT_BOILER,
                    planned,
                    measured,
                    price,
                    simultaneity=ShadowRunner._shadow_simultaneity(
                        coordinator, trace, ev_kwh, import_kwh
                    ),
                )
            )
        except Exception:
            _LOGGER.debug("Shadow boiler row failed", exc_info=True)

    @staticmethod
    def _shadow_simultaneity(
        coordinator: Any, trace: Any, ev_kwh: Any, import_kwh: Any
    ) -> dict[str, Any]:
        """EV, battery grid-charge and connection-peak facts of a boiler row.

        Read-only evidence: derived from the day record and the closed quarter's
        trace. The connection limit comes from ``grid_connection_a_per_phase``
        (``None`` when unset), the same helper as the shadow joint solve.
        """
        has_ev = isinstance(ev_kwh, (int, float)) and not isinstance(ev_kwh, bool)
        has_import = isinstance(import_kwh, (int, float)) and not isinstance(
            import_kwh, bool
        )
        battery = getattr(trace, "measured_battery_kwh", None)
        has_battery = isinstance(battery, (int, float)) and not isinstance(
            battery, bool
        )
        grid_charge = None
        if has_battery and has_import:
            grid_charge = battery > 0 and import_kwh > 0
        phase = phase_limit_from_amps(
            ev_options(coordinator).get(CONF_GRID_CONNECTION_A_PER_PHASE)
        )
        return {
            "ev_charging": ev_kwh > 0 if has_ev else None,
            "battery_grid_charging": grid_charge,
            "grid_peak_kw": import_kwh * 4.0 if has_import else None,
            "connection_limit_kw": None if phase is None else sum(phase),
        }

    def _record_shadow_climate_rows(
        self, coordinator: Any, trace: Any, tz: Any
    ) -> None:
        """Put one climate shadow row per room for a closed quarter (never raises).

        Measured kWh is the delta of the room's cumulative energy meter since the
        previous quarter close (``None`` without a meter, on the first reading or
        after a reset). Planned kWh is the executed LP load of that quarter and
        exists only while planning was on. The price is the day's import price.
        Rooms sharing one meter each report that meter. Nothing is written to a
        climate entity.
        """
        try:
            log = getattr(coordinator, "shadow_log_store", None)
            if log is None:
                return
            options = ev_options(coordinator)
            day = trace.slot_start.astimezone(tz).date()
            record = getattr(getattr(coordinator, "store", None), "days", {}).get(day)
            price = None
            try:
                count = record.interval_count if record is not None else 96
                prices = coordinator._prices_for_day(day, count)
                series = prices[0] if prices else None
                index = index_for_start_utc(day, trace.slot_start, tz)
                if isinstance(series, list) and 0 <= index < len(series):
                    price = series[index]
            except Exception:
                price = None
            quarter = quarter_minutes(trace.slot_start)
            for room in read_rooms(options):
                if room.stage == ROOM_STAGE_OFF:
                    continue
                measured, meter_reason = self._room_meter_delta(coordinator, room)
                planned = self._room_planned_kwh.get(room.id, {}).get(quarter)
                reasons = {"ak": meter_reason}
                if planned is None:
                    reasons["wk"] = "planning_off"
                log.put(
                    build_shadow_row(
                        trace.slot_start,
                        COMPONENT_CLIMATE,
                        planned,
                        measured,
                        price,
                        reasons=reasons,
                        room=room.id,
                    )
                )
        except Exception:
            _LOGGER.debug("Shadow climate rows failed", exc_info=True)

    def _room_meter_delta(
        self, coordinator: Any, room: Room
    ) -> tuple[float | None, str]:
        """kWh used since the previous call from the room's energy meter."""
        if not room.energy_meter:
            return None, "no_energy_meter"
        value = None
        try:
            state = coordinator.hass.states.get(room.energy_meter)
            if state is not None:
                value = float(state.state)
                unit = (state.attributes or {}).get("unit_of_measurement")
                if unit == "Wh":
                    value /= 1000.0
                if not math.isfinite(value) or value < 0:
                    value = None
        except (AttributeError, TypeError, ValueError):
            value = None
        previous = self._room_meter_last.get(room.id)
        self._room_meter_last[room.id] = value
        if value is None or previous is None or value < previous:
            return None, "no_measured_series"
        return value - previous, "no_measured_series"

    @staticmethod
    def _record_shadow_ev_rows(coordinator: Any) -> None:
        """Put one planned-versus-measured EV row per closed session (never raises).

        Keyed by the quarter of the session start; a session already in the log
        is skipped, so repeated calls add no duplicate.
        """
        try:
            log = getattr(coordinator, "shadow_log_store", None)
            if log is None:
                return
            history = getattr(coordinator, "price_history", None)
            prices = history if isinstance(history, Mapping) else None
            known = {(r["q"], r["c"]) for r in log.rows}
            for session in getattr(coordinator, "ev_sessions", None) or []:
                start = getattr(session, "start", None)
                if not isinstance(start, datetime) or start.tzinfo is None:
                    continue
                if getattr(session, "run_end", None) is None:
                    continue
                slot = start.replace(
                    minute=start.minute - start.minute % 15, second=0, microsecond=0
                )
                if (quarter_minutes(slot), COMPONENT_EV) in known:
                    continue
                cost, basis = session_actual_cost(session, prices)
                row = ev_session_shadow_row(session, cost, basis)
                if row is not None and log.put(row):
                    known.add((row["q"], row["c"]))
            ShadowRunner._record_shadow_ev_quarter_rows(coordinator, log, known, prices)
        except Exception:
            _LOGGER.debug("Shadow EV rows failed", exc_info=True)

    @staticmethod
    def _record_shadow_ev_quarter_rows(
        coordinator: Any,
        log: Any,
        known: set[tuple[Any, Any]],
        prices: Mapping[Any, Any] | None,
    ) -> None:
        """One ``ev_q`` row per finished quarter of the open charge run.

        Measured kWh is the run's quarter kWh; planned kWh is the ``kwh`` of the
        ``start_plan`` entry for the same slot (the plan frozen at session start)
        and is ``None`` (``no_plan``) without a plan or a matching slot. A quarter
        already in ``known`` is skipped. Read-only for the EV; never raises.
        """
        try:
            accessor = getattr(coordinator, "ev_open_run", None)
            run = accessor() if callable(accessor) else None
            start = getattr(run, "start", None)
            if not isinstance(start, datetime) or start.tzinfo is None:
                return
            actual = getattr(run, "quarter_kwh", None) or ()
            plan = getattr(run, "plan", None)
            if not isinstance(plan, Mapping):
                snapshot = getattr(coordinator, "ev_start_plan_snapshot", None)
                plan = snapshot() if callable(snapshot) else None
            for index, kwh in enumerate(actual):
                moment = start + timedelta(minutes=15 * index)
                slot = moment.replace(
                    minute=moment.minute - moment.minute % 15,
                    second=0,
                    microsecond=0,
                )
                if (quarter_minutes(slot), COMPONENT_EV_QUARTER) in known:
                    continue
                price = prices.get(slot) if prices is not None else None
                row = ev_quarter_shadow_row(
                    slot,
                    start_plan_kwh(plan, slot),
                    kwh,
                    price,
                )
                if log.put(row):
                    known.add((row["q"], row["c"]))
        except Exception:
            _LOGGER.debug("Shadow EV quarter rows failed", exc_info=True)

    def _record_unplanned_history(self, coordinator: Any, entry: Any, tz: Any) -> None:
        """Give an unplanned quarter a ``no_plan`` history row (never raises).

        An existing row is kept; evidence never stops the run.
        """
        try:
            store = getattr(coordinator, "evidence_store", None)
            if store is None:
                return
            local = entry.slot_start.astimezone(tz)
            day, key = local.date().isoformat(), local.strftime("%H:%M")
            current = (store.get_day(day) or {}).get(SECTION_QUARTER_HISTORY)
            if key in ((current or {}).get("quarters") or {}):
                return
            row = no_plan_history_entry(
                entry.slot_start,
                entry.measured_battery_kw,
                entry.steering,
                entry.battery_held,
                _grid_p1_net_of(coordinator, entry.slot_start),
            )
            if store.merge_section(
                day, SECTION_QUARTER_HISTORY, merge_quarter(current, key, row)
            ):
                self.evidence_sections_written += 1
        except Exception:
            _LOGGER.debug("Evidence no-plan record failed", exc_info=True)

    def _fill_history_gaps(self, store: Any, trace: Any, day: str, tz: Any) -> None:
        """Give every elapsed quarter a history row; never overwrite one.

        Fills the quarters of ``day`` before this one and, when the previous
        day is in the store, the rest of that day (no-trace rows).
        """
        previous = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        targets = [(day, trace.slot_start)]
        if store.get_day(previous) is not None:
            targets.append((previous, None))
        for target, before in targets:
            current = (store.get_day(target) or {}).get(SECTION_QUARTER_HISTORY)
            rows = missing_history_rows(
                current, target, tz, before, self.plan_execution.steering_of
            )
            if not rows:
                continue
            merged = {"quarters": dict((current or {}).get("quarters") or {})}
            merged["quarters"].update(rows)
            merged["quarters"] = dict(sorted(merged["quarters"].items()))
            if store.merge_section(target, SECTION_QUARTER_HISTORY, merged):
                self.evidence_sections_written += 1
                self.evidence_quarters_filled += len(rows)

    def _note_would_write(
        self,
        coordinator: Any,
        device: str,
        planned: bool,
        blocked_reason: str | None = None,
    ) -> None:
        """Publish whether the cycle's plan holds a command for ``device``.

        ``blocked_reason`` is added only when a planned command was withheld.
        """
        entry: dict[str, Any] = {
            "would_write": bool(planned),
            "mode": getattr(coordinator, "control_mode", None),
        }
        if blocked_reason:
            entry["blocked_reason"] = blocked_reason
        self.would_write[device] = entry

    def _record_device_plans(
        self, coordinator: Any, now: datetime, outcome: Any
    ) -> None:
        """Plan the EV for this cycle (one plan); never raises, never writes."""
        self.would_write.clear()
        try:
            if not ev_options(coordinator).get("ev_planning_enabled"):
                self.ev_plan = None
                self._ev_intent = None
                self._ev_plan = None
                self._clear_ev_side_cache(persisted=True)
                self.ev_view = None
                return
            self._ev_cycles += 1
            plan = self._ev_device_plan(now, outcome)
            # An off intent is a command too while a limit is still in force.
            live = self.ev_write.last_written is not None or bool(
                self.ev_adapter.last_on
            )
            self.ev_plan = replace(plan, would_write=plan.intent.on or live)
            self._note_would_write(coordinator, "ev", self.ev_plan.would_write)
            self.ev_view = self._ev_plan_view(coordinator, now)
            self._note_ev_plan_snapshot(coordinator)
        except Exception:
            _LOGGER.debug("EV shadow failed", exc_info=True)
            self.ev_plan = None
            self.ev_view = None

    def _note_ev_plan_snapshot(self, coordinator: Any) -> None:
        """Hand the shadow side plan to the coordinator as a plan dict (shadow only).

        The coordinator keeps the first one per plug-in window. Never raises.
        """
        try:
            spec = self._ev_spec
            note = getattr(coordinator, "note_ev_plan", None)
            if (
                note is None
                or spec is None
                or self._ev_side is None
                or self._ev_plan is None
            ):
                return
            options = ev_options(coordinator)
            need = self._learned_kwh_per_pct(coordinator, options)
            source = "learned"
            if need is None:
                source = "model"
                battery = options.get(ev_c.CONF_EV_BATTERY_KWH)
                eff = options.get(ev_c.CONF_EV_CHARGE_EFFICIENCY)
                eff = ev_c.DEFAULT_EV_CHARGE_EFFICIENCY if eff is None else eff
                try:
                    need = float(battery) / 100.0 / float(eff)
                except (TypeError, ValueError, ZeroDivisionError):
                    need = None
            snapshot = plan_snapshot_from_side(
                self._ev_side[0],
                self._ev_side[1],
                self._ev_plan[0],
                need,
                source,
                spec.step_hours,
            )
            # Frozen per-quarter plan; the coordinator keeps only the first one.
            start_plan = start_plan_from_side(
                self._ev_side[0], self._ev_side[1], self._ev_plan[0], spec.step_hours
            )
            if start_plan:
                snapshot[START_PLAN_KEY] = start_plan
            note(snapshot)
        except Exception:
            _LOGGER.debug("EV plan snapshot failed", exc_info=True)

    def _ev_plan_view(self, coordinator: Any, now: datetime) -> EvPlanView | None:
        """The sensor view of this cycle's EV plan; never raises."""
        shadow = self.ev_plan
        if shadow is None:
            return None
        reason, detail = decision_reason(
            shadow.intent.on, shadow.reason_off, shadow.plan_reason
        )
        if self._ev_awaiting_authorization and self._ev_running_since is None:
            # Shadow plan made while the charger waits: the sensor keeps saying
            # awaiting_authorization (a soc_* detail stays).
            reason = REASON_AWAITING_AUTHORIZATION
            if not (isinstance(detail, str) and detail.startswith("soc_")):
                detail = REASON_AWAITING_AUTHORIZATION
        spec = self._ev_spec
        need_source = (
            None if spec is None else (self.ev_source or NEED_SOURCE_ENERGY_OPTION)
        )
        if spec is None or self._ev_plan is None:
            return EvPlanView(
                None,
                None,
                0.0,
                None,
                reason,
                detail,
                self._ev_soc_age_min,
                target_source=self._ev_target_source,
                car_limit_pct=self._ev_car_limit_pct,
                planned_target_pct=self._ev_planned_target_pct,
                plan_car_limit_pct=self._ev_plan_car_limit_pct,
                plan_target_source=self._ev_plan_target_source,
                need_source=need_source,
                soc_unchanged_min=self._ev_soc_unchanged_min,
                soc_source=self._ev_soc_source,
                soc_reason=self._ev_soc_reason,
            )
        at, kw = self._ev_plan
        index = max(0, int((now - at) / _STEP))
        battery = ev_options(coordinator).get("ev_battery_kwh")
        cost = None
        if self._ev_side is not None:
            cost = expected_cost_eur(
                kw[index:],
                self._ev_side[1][index:],
                spec.step_hours,
                spec.departure_step,
            )
        return replace(
            build_view(
                kw[index:],
                at + _STEP * index,
                spec.step_hours,
                spec.departure_step,
                spec.efficiency,
                battery,
                self._ev_soc,
                reason,
                detail,
                charging=self._ev_charging,
                running_since=self._ev_running_since,
            ),
            soc_age_min=self._ev_soc_age_min,
            expected_cost_eur=cost,
            target_source=self._ev_target_source,
            car_limit_pct=self._ev_car_limit_pct,
            planned_target_pct=self._ev_planned_target_pct,
            plan_car_limit_pct=self._ev_plan_car_limit_pct,
            plan_target_source=self._ev_plan_target_source,
            need_source=need_source,
            soc_unchanged_min=self._ev_soc_unchanged_min,
            soc_source=self._ev_soc_source,
            soc_reason=self._ev_soc_reason,
        )

    def _ev_readback(self, coordinator: Any) -> str | None:
        """Read-back status of the charger limit when the stage is live-eligible.

        ``None`` when it does not apply (stage not live, or the generic adapter
        verifies through its own entities).
        """
        try:
            options = ev_options(coordinator)
            if not ev_write_allowed(options):
                return None
            if choose_control(ev_capabilities(options)) != CONTROL_NONE:
                return None
            return ev_readback_status(_ev_limit_now(coordinator))
        except Exception:
            return None

    def ev_exit_check_inputs(self) -> tuple[dict[str, Any], str | None]:
        """Plain inputs of the shadow-exit checklist: persisted write state, outcome.

        Read-only: the same snapshot that is persisted, no write and no service call.
        """
        return self.ev_write.snapshot(), self._ev_plan_restore_outcome

    def _ev_exit_blocker(self, coordinator: Any, options: Any) -> str | None:
        """First non-green exit check, only with ``ev_require_exit_checks`` on."""
        try:
            if not options.get(CONF_EV_REQUIRE_EXIT_CHECKS, False):
                return None
            write_state, outcome = self.ev_exit_check_inputs()
            checks = build_shadow_exit_checks(
                write_state,
                outcome,
                options.get(ev_c.CONF_EV_GRID_IMPORT_LIMIT_KW),
            )
            return write_gate_blocker(checks)
        except Exception:
            return "checks_unavailable"

    def ev_shadow_diagnostics(self, coordinator: Any) -> dict[str, Any] | None:
        """The ``ev_shadow`` diagnostics block; unknown values are ``None``.

        Read-only: never a service call and never raises.
        """
        plan = self.ev_plan
        if plan is None:
            return None
        block = plan.diagnostics()
        try:
            stage = ev_options(coordinator).get(
                CONF_EV_CONTROL_STAGE, DEFAULT_EV_CONTROL_STAGE
            )
        except Exception:
            stage = None
        view = self.ev_view
        recon: Any = None
        reconcile = getattr(coordinator, "ev_counter_reconciliation", None)
        if callable(reconcile):
            try:
                recon = reconcile()
            except Exception:
                _LOGGER.debug("EV reconciliation failed", exc_info=True)
        if not isinstance(recon, Mapping):
            recon = {}
        car_limit_pct = getattr(view, "car_limit_pct", None)
        planned_target_pct = getattr(view, "planned_target_pct", None)
        mismatch, mismatch_reason = target_mismatch(car_limit_pct, planned_target_pct)
        block.update(
            {
                "car_limit_pct": car_limit_pct,
                "planned_target_pct": planned_target_pct,
                "target_mismatch": mismatch,
                "target_mismatch_reason": mismatch_reason,
                "shadow_note": (
                    "shadow_car_may_exceed_target"
                    if stage == "shadow" and mismatch_reason == "car_limit_above_plan"
                    else None
                ),
                "mode": stage if isinstance(stage, str) else None,
                "limit_readback": self._ev_readback(coordinator),
                "write_attempts_blocked": self.write_attempts_blocked,
                "planner_calls": self.ev_planner_calls,
                "last_replan": self.ev_last_replan,
                "plan_car_limit_pct": self._ev_plan_car_limit_pct,
                "plan_target_source": self._ev_plan_target_source,
                "plan_restore": self._ev_plan_restore_outcome,
                "session_kwh": self._ev_session_figure("session_kwh"),
                "session_cost_eur": self._ev_session_figure("session_cost_eur"),
                "session_coverage": self._ev_session_figure("coverage"),
                "soc_age_min": self._ev_soc_age_min,
                "soc_age_source": self._ev_soc_age_source,
                "soc_unchanged_min": self._ev_soc_unchanged_min,
                "soc_source": self._ev_soc_source,
                "soc_reason": self._ev_soc_reason,
                "soc_energy_entity": self._ev_soc_energy_entity,
                "power_cap_source": self._ev_power_cap_source,
                "power_cap_w": self._ev_power_cap_w,
                "window_source": self._ev_window_source,
                "need_kwh_per_pct": self._ev_need_kwh_per_pct,
                "connected_source": self._ev_connected_source,
                "connection_mismatch_s": self._ev_mismatch_s,
                "source_disagreement": self._ev_source_disagreement,
                "connection_disagreement_s": self._ev_mismatch_s,
                "connection_disagreement_flag": self._ev_disagreement_flag,
                "expected_cost_eur": getattr(view, "expected_cost_eur", None),
                "registered_kwh_today": recon.get("registered_kwh_today"),
                "counter_delta_kwh_today": recon.get("counter_delta_kwh_today"),
                "counter_delta_reason": recon.get("counter_delta_reason"),
            }
        )
        return block

    async def _write_ev(self, coordinator: Any) -> None:
        """Pass the cycle's EV intent to the gated write path; never raises."""
        if self.ev_takeover_failure == BLOCKER_MODE_TRIAL and (
            _ev_manual_mode_blocked(coordinator) is None
        ):
            self.ev_takeover_failure = None  # the Control Mode allows writes again
        self._ev_planned_release_clear_check(coordinator)
        if await self._write_ev_manual(coordinator):
            return
        shadow = self.ev_plan
        if shadow is None:
            return
        held = self._ev_session_note(datetime.now(UTC))
        readback = self._ev_readback(coordinator)
        if (
            readback == READBACK_UNAVAILABLE
            and ev_options(coordinator).get(CONF_EV_WRITE_WITHOUT_READBACK) is True
            and _ev_readback_none(coordinator)
        ):
            # Opt-in: a charger without any read-back source is written blind.
            readback = None
        if not ev_write_allowed(ev_options(coordinator), readback):
            self._note_would_write(coordinator, "ev", shadow.would_write)
            self.ev_write.last_result = WriteResult(SKIPPED, "ev_shadow")
            self._ev_planned_release_reset()
            self.write_attempts_blocked += 1
            # Shadow read test: one read of the charger limit, no service call.
            try:
                changed = record_shadow_readback(
                    self.ev_write,
                    shadow.intent,
                    ev_options(coordinator),
                    await _read_ev_limit(coordinator),
                )
            except Exception:
                changed = False
                _LOGGER.debug("EV shadow read test failed", exc_info=True)
            if changed:
                await self._persist_ev_write(coordinator)
                await self._persist_ev_plan(coordinator)
            # Shadow never writes the charger, so no write site persists the
            # side plan: save it here (dirty-gated) for a restart restore.
            await self._persist_ev_plan(coordinator)
            return
        if held and not self._ev_session_adopt(coordinator, shadow):
            self.ev_write.last_result = WriteResult(SKIPPED, "session_left_running")
            return
        await self._write_ev_gated(coordinator, shadow)
        if held and self._ev_holds_write():
            self._ev_session_set(SESSION_ADOPTED, datetime.now(UTC))
            result = self.ev_write.last_result
            if result is not None and not result.detail:
                self.ev_write.last_result = replace(result, detail="session_adopted")

    def _ev_planned_release_reset(self) -> None:
        """Clear the planned-release timer, confirmed flag and failure marker."""
        self._ev_planned_release_at = None
        self._ev_planned_release_confirmed = False
        self.ev_planned_release_failure = None

    def _ev_planned_release_clear_check(self, coordinator: Any) -> None:
        """Reset the planned-release check on unplug or when charge-now owns it."""
        if (
            self._ev_planned_release_at is None
            and self.ev_planned_release_failure is None
        ):
            return
        try:
            if getattr(coordinator, "ev_charge_now", False) is True or (
                self._ev_manual_active
            ):
                self._ev_planned_release_reset()
                return
            connected = read_ev_state(
                coordinator.hass, ev_options(coordinator), datetime.now(UTC)
            ).connected
            if connected is False:
                self._ev_planned_release_reset()
        except Exception:
            _LOGGER.debug("EV planned release clear failed", exc_info=True)

    def _ev_planned_release_check(
        self, coordinator: Any, options: Any, now: datetime
    ) -> None:
        """Confirm that a released planned quarter charges; never sends a command.

        Charging with power above 0 closes the check. After
        ``EV_TAKEOVER_CONFIRM_S`` a charger still ``awaiting_authorization``
        sets the persistent marker ``authorization_required``.
        """
        started = self._ev_planned_release_at
        if started is None:
            return
        status = read_easee_status(coordinator.hass, options)
        power = getattr(read_ev_state(coordinator.hass, options, now), "power_kw", None)
        if status == STATUS_CHARGING and isinstance(power, int | float) and power > 0:
            self._ev_planned_release_confirmed = True
            self._ev_planned_release_at = None
            return
        if (now - started).total_seconds() < EV_TAKEOVER_CONFIRM_S:
            return
        if status == EASEE_STATUS_AWAITING_AUTHORIZATION:
            self.ev_planned_release_failure = "authorization_required"
            self._ev_planned_release_at = None
            result = self.ev_write.last_result
            if result is not None and result.status in (WRITTEN, UNCHANGED):
                self.ev_write.last_result = replace(
                    result, detail="authorization_required"
                )

    async def _write_ev_manual(self, coordinator: Any) -> bool:
        """The manual "EV charge now" switch writes the charger limit; never raises.

        Independent of ``ev_plan``, of ``ev_planning_enabled`` and of the shadow
        stage (the only path that bypasses it). On writes the configured maximum
        current once the cable is connected; off (user, unplugged, target
        reached) writes limit 0. Returns True when this branch handled the cycle.
        """
        wants = bool(getattr(coordinator, "ev_charge_now", False))
        if not (wants or self._ev_manual_active or self._ev_manual_stop_pending):
            return False
        try:
            now = datetime.now(UTC)
            options = ev_options(coordinator)
            self._ev_session_note(now)
            unplugged = False
            if wants:
                if choose_control(ev_capabilities(options)) != CONTROL_NONE:
                    self.ev_write.last_result = WriteResult(
                        SKIPPED, "manual_unsupported"
                    )
                    return True
                connected = read_ev_state(coordinator.hass, options, now).connected
                restored = bool(getattr(coordinator, "ev_charge_now_restored", False))
                if connected is not None:
                    # Keep the restore marker until the cable state is known.
                    coordinator.ev_charge_now_restored = False
                if connected is False and (self._ev_manual_active or restored):
                    coordinator.ev_charge_now = False
                    wants = False
                    unplugged = True
                elif connected is not True:
                    self.ev_write.last_result = WriteResult(SKIPPED, "ev_not_connected")
                    return True
            if wants and (blocked := _ev_manual_mode_blocked(coordinator)):
                # Trial never writes: say why now instead of a late takeover_failed.
                coordinator.ev_charge_now = False
                self.ev_takeover_failure = blocked
                self.ev_write.last_result = WriteResult(SKIPPED, blocked)
                self._ev_takeover_at = None
                self._ev_takeover_confirmed = False
                self._ev_manual_active = False
                self._ev_manual_stop_pending = False
                return True
            failure = (
                self._ev_takeover_failure(coordinator, options, now) if wants else None
            )
            if failure is not None:
                coordinator.ev_charge_now = False
                wants = False
            if wants:
                if self._ev_takeover_at is None:
                    self._ev_takeover_at = now
                    self._ev_takeover_confirmed = False
                    self.ev_takeover_failure = None
                try:
                    amps = float(
                        options.get(CONF_EV_MAX_CURRENT_A, DEFAULT_EV_MAX_CURRENT_A)
                    )
                except (TypeError, ValueError):
                    amps = float(DEFAULT_EV_MAX_CURRENT_A)
                intent = EvIntent(True, amps * 690.0, amps, now)
                self._ev_manual_active = True
                self._ev_manual_stop_pending = False
            else:
                intent = EvIntent(False, 0.0, 0.0, now)
                self._ev_manual_stop_pending = True
            await self._write_ev_manual_call(coordinator, intent, options, now)
            result = self.ev_write.last_result
            if (
                wants
                and self.ev_write.resume_sent
                and (result is None or result.status in (FAILED, TIMEOUT))
            ):
                # The charger was resumed but the limit did not land: failed.
                failure = "takeover_failed"
                coordinator.ev_charge_now = False
                wants = False
                intent = EvIntent(False, 0.0, 0.0, now)
                self._ev_manual_stop_pending = True
                await self._write_ev_manual_call(coordinator, intent, options, now)
                result = self.ev_write.last_result
            if wants:
                if self._ev_holds_write():
                    self._ev_session_set(SESSION_ADOPTED, now)
            else:
                self._ev_takeover_at = None
                self._ev_takeover_confirmed = False
                self._ev_manual_active = False
                failed = result is None or (
                    result.status not in (WRITTEN, UNCHANGED, SKIPPED, INVALID)
                    or result.detail == "read_failed"
                )
                if not failed:
                    self._ev_manual_stop_pending = False
                if unplugged and result is not None and result.status == WRITTEN:
                    self.ev_write.last_result = replace(result, detail="ev_unplugged")
                if failure is not None:
                    self.ev_takeover_failure = failure
                    result = self.ev_write.last_result
                    if result is not None and result.status == WRITTEN:
                        self.ev_write.last_result = replace(result, detail=failure)
        except Exception:
            _LOGGER.debug("EV manual write failed", exc_info=True)
        return True

    def _ev_takeover_failure(
        self, coordinator: Any, options: Any, now: datetime
    ) -> str | None:
        """Confirm that a manual switch-on really charges; fail closed.

        Charging (status ``charging`` and power above 0) closes the check. At
        the deadline an unreadable status is ``status_unavailable``, a charger
        still ``awaiting_authorization`` is ``authorization_required`` (never
        earlier: the word can be transient after plug-in), anything else that is
        not charging ``takeover_failed``.
        """
        started = self._ev_takeover_at
        if started is None or self._ev_takeover_confirmed:
            return None
        status = read_easee_status(coordinator.hass, options)
        power = getattr(read_ev_state(coordinator.hass, options, now), "power_kw", None)
        if status == STATUS_CHARGING and isinstance(power, int | float) and power > 0:
            self._ev_takeover_confirmed = True
            return None
        if (now - started).total_seconds() < EV_TAKEOVER_CONFIRM_S:
            return None
        if status is None:
            return "status_unavailable"
        if status == EASEE_STATUS_AWAITING_AUTHORIZATION:
            return "authorization_required"
        return "takeover_failed"

    async def _write_ev_manual_call(
        self, coordinator: Any, intent: EvIntent, options: Any, now: datetime
    ) -> None:
        """The single ``manual=True`` call of the charger writer."""
        before = (self.ev_write.last_written, self.ev_write.written_at)
        owner_state = getattr(
            getattr(coordinator, "battery_owner", None), "state", None
        )
        try:
            await async_write_ev_limit(
                coordinator.hass,
                intent,
                options,
                control_mode=coordinator.control_mode,
                state=self.ev_write,
                context_registry=coordinator.own_contexts,
                owner_state=owner_state if isinstance(owner_state, str) else None,
                read_limit=lambda: _read_ev_limit(coordinator),
                now=now,
                manual=True,
                readback_none=_ev_readback_none(coordinator),
            )
        except Exception:
            _LOGGER.debug("EV manual write failed", exc_info=True)
            self.ev_write.last_result = WriteResult(FAILED, "write_error")
        if before != (self.ev_write.last_written, self.ev_write.written_at):
            await self._persist_ev_write(coordinator)
            await self._persist_ev_plan(coordinator)

    def _ev_holds_write(self) -> bool:
        """Whether the EMS has written a charger limit it still tracks."""
        return (
            self.ev_write.last_written is not None
            or self.ev_adapter.own_last_write() is not None
        )

    def _ev_session_set(self, decision: str, now: datetime) -> None:
        self.ev_write.session_decision = decision
        self.ev_write.session_since = None if decision == SESSION_NONE else now

    def _ev_session_note(self, now: datetime) -> bool:
        """Update the in-memory session decision; True while a session is left.

        A session already drawing power while the EMS holds no written limit is
        left running. A session the EMS started has a written limit, so it is
        never marked. The decision resets when the session ends.
        """
        state = self.ev_write
        if not self._ev_charging:
            if state.session_decision != SESSION_NONE:
                self._ev_session_set(SESSION_NONE, now)
            return False
        if self._ev_holds_write():
            return False
        if state.session_decision == SESSION_NONE:
            self._ev_session_set(SESSION_LEFT_RUNNING, now)
        return state.session_decision == SESSION_LEFT_RUNNING

    def _ev_session_adopt(self, coordinator: Any, shadow: EvDevicePlan) -> bool:
        """True when the plan wants a limit other than the running session's."""
        if not shadow.intent.on:
            return False
        read = _ev_limit_now(coordinator)
        if read is None:
            return False
        return abs(read - shadow.intent.limit_a) > EV_LIMIT_TOLERANCE_A

    async def _write_ev_gated(self, coordinator: Any, shadow: EvDevicePlan) -> None:
        """Pass the cycle's EV intent to the write paths; never raises."""
        before = (self.ev_write.last_written, self.ev_write.written_at)
        owner_state = getattr(
            getattr(coordinator, "battery_owner", None), "state", None
        )
        options = ev_options(coordinator)
        caps = ev_capabilities(options)
        if choose_control(caps) != CONTROL_NONE:
            await self._write_ev_generic(
                coordinator, shadow, options, caps, owner_state
            )
            return
        now = datetime.now(UTC)
        try:
            self._ev_planned_release_check(coordinator, options, now)
        except Exception:
            _LOGGER.debug("EV planned release check failed", exc_info=True)
        resume_before = self.ev_write.resume_sent
        try:
            await async_write_ev_limit(
                coordinator.hass,
                shadow.intent,
                ev_options(coordinator),
                control_mode=coordinator.control_mode,
                state=self.ev_write,
                context_registry=coordinator.own_contexts,
                owner_state=owner_state if isinstance(owner_state, str) else None,
                read_limit=lambda: _read_ev_limit(coordinator),
                now=datetime.now(UTC),
                exit_blocker=self._ev_exit_blocker(coordinator, options),
                readback_none=_ev_readback_none(coordinator),
            )
        except Exception:
            _LOGGER.debug("EV write failed", exc_info=True)
        result = self.ev_write.last_result
        if resume_before and not self.ev_write.resume_sent:
            self._ev_planned_release_reset()
        elif (
            self.ev_write.resume_sent
            and result is not None
            and result.status == WRITTEN
            and self._ev_planned_release_at is None
            and not self._ev_planned_release_confirmed
            and self.ev_planned_release_failure is None
        ):
            self._ev_planned_release_at = now
        if before != (self.ev_write.last_written, self.ev_write.written_at):
            await self._persist_ev_write(coordinator)
            await self._persist_ev_plan(coordinator)

    async def _write_ev_generic(
        self,
        coordinator: Any,
        shadow: EvDevicePlan,
        options: dict[str, Any],
        caps: Any,
        owner_state: Any,
    ) -> None:
        """Pass the intent to the generic entity-based adapter; never raises."""
        if not ev_write_allowed(options):
            return
        now = datetime.now(UTC)
        state = self.ev_adapter
        try:
            power_kw, _ = _read_entity(
                coordinator.hass, options, "ev_power_entity", "power", now
            )
            conflict = detect_conflict(
                shadow.planned_kw,
                None,
                power_kw,
                state.own_last_write(),
                now,
            )
            self.ev_plan = shadow = replace(shadow, conflict=conflict)
            await async_write_ev(
                coordinator.hass,
                caps,
                shadow.intent,
                state,
                options=options,
                control_mode=coordinator.control_mode,
                now=now,
                context_registry=coordinator.own_contexts,
                owner_state=owner_state if isinstance(owner_state, str) else None,
                conflict=conflict,
            )
        except Exception:
            _LOGGER.debug("EV write failed", exc_info=True)

    def _boiler_intent_for(
        self,
        now: datetime,
        outcome: Any,
        inputs: Any,
        comfort_c: float | None = None,
    ) -> BoilerIntent | None:
        """Intent for this quarter from the fresh plan's boiler row, or None."""
        boiler = _planned_boiler(inputs)
        plan = getattr(outcome, "plan", None)
        loads = getattr(plan, "loads", None)
        if (
            boiler is None
            or getattr(outcome, "status", None) != STATUS_OK
            or not isinstance(loads, Mapping)
            or "boiler_buffer" not in loads
            or not len(loads["boiler_buffer"])
        ):
            return None
        intent = boiler_intent(
            max(0.0, float(loads["boiler_buffer"][0])),
            self._boiler_intent,
            now=now,
            low_c=boiler.t_min_c,
            high_c=boiler.t_max_c,
            comfort_c=comfort_c,
        )
        self._boiler_intent = intent
        return intent

    async def _write_boiler(
        self,
        coordinator: Any,
        now: datetime,
        inputs: Any,
        outcome: Any,
        fallback_only: bool = False,
    ) -> None:
        """Pass the boiler intent to the gated write path; never raises.

        The asset trajectory is not part of the outcome, so ``check_boiler`` is
        not run and no violations are passed. The device ``temperature`` is read
        back (after the grace time following an own write) so another writer's
        change opens a yield window; the stored write is then cleared so the
        next write after the window is not seen as unchanged.

        ``fallback_only`` (LP suspended): no intent is computed or written; only
        the TTL fallback to the base setpoint can send, through the same gates.
        """
        before = (
            self.boiler_write.last_written_c,
            self.boiler_write.last_written_at,
            self.boiler_write.snapshot().get("yield_windows"),
        )
        try:
            await self._release_on_gate_close(coordinator, now)
            boiler = _planned_boiler(inputs)
            if boiler is None:
                return
            intent = (
                None
                if fallback_only
                else self._boiler_intent_for(
                    now,
                    outcome,
                    inputs,
                    _boiler_comfort_target(
                        ev_options(coordinator), boiler.t_min_c, boiler.t_max_c
                    ),
                )
            )
            self._boiler_base_c = boiler.t_min_c
            guard = self.input_guard
            modelled = (
                not fallback_only
                and guard is not None
                and _quarter_floor(now).astimezone(UTC) in guard.modelled_starts
            )
            if modelled:
                # Quarter priced by the local forecast: no new LP intent. The
                # hysteresis state above still followed the plan row; a setpoint
                # already written stays until the TTL fallback restores base.
                intent = None
            if not fallback_only:
                self._note_would_write(
                    coordinator,
                    "boiler",
                    intent is not None,
                    "modelled_price" if modelled else None,
                )
            written_at = self.boiler_write.last_written_at
            read_c = None
            if (
                written_at is None
                or (now - written_at).total_seconds() >= BOILER_READBACK_GRACE_S
            ):
                read_c = read_setpoint_c(
                    coordinator.hass,
                    resolve_boiler_entity(
                        coordinator.hass,
                        str(ev_options(coordinator).get(CONF_BOILER_DEVICE) or ""),
                    ),
                )
            previous = self.boiler_ownership
            decision, self.boiler_ownership = decide(
                previous,
                self.boiler_write.last_written_c,
                read_c,
                now,
                tolerance=VERIFY_TOLERANCE_C,
            )
            if decision is Decision.YIELD:
                self.boiler_write.last_written_c = None
                if previous.yield_until is None:
                    self.boiler_write.note_yield_open(now)
            elif previous.yield_until is not None:
                self.boiler_write.note_yield_close(previous.yield_until)
            await async_write_boiler_setpoint(
                coordinator.hass,
                None if intent is None else intent.setpoint_c,
                ev_options(coordinator),
                control_mode=coordinator.control_mode,
                ownership=decision,
                state=self.boiler_write,
                now=now,
                base_c=boiler.t_min_c,
                violations=(),
                legionella_run=_tracker(coordinator).run_open,
            )
        except Exception:
            _LOGGER.debug("Boiler write failed", exc_info=True)
        after = (
            self.boiler_write.last_written_c,
            self.boiler_write.last_written_at,
            self.boiler_write.snapshot().get("yield_windows"),
        )
        if before != after:
            await self._persist_boiler_write(coordinator)

    async def _release_on_gate_close(self, coordinator: Any, now: datetime) -> None:
        """Release to base once when permit_boiler goes from open to closed.

        Only with option ``boiler_release_on_gate_close`` (default off). The
        edge is remembered, so a repeated closed cycle sends nothing.
        """
        options = ev_options(coordinator)
        gate_open = options.get(CONF_PERMIT_BOILER) is True
        was_open = self._boiler_gate_open
        self._boiler_gate_open = gate_open
        if (
            was_open is not True
            or gate_open
            or options.get(CONF_BOILER_RELEASE_ON_GATE_CLOSE) is not True
        ):
            return
        await self.async_release_boiler_setpoint(
            coordinator, now, gate_close_release=True
        )

    async def async_release_boiler_setpoint(
        self, coordinator: Any, now: datetime, *, gate_close_release: bool = False
    ) -> None:
        """Send the base setpoint once when the EMS left a higher one; never raises.

        For a disabled entry, which never runs the TTL fallback again. Same
        gates as every boiler write; the yield window is honoured.
        """
        try:
            base_c = self._boiler_base_c
            written_c = self.boiler_write.last_written_c
            if base_c is None or written_c is None:
                return
            if gate_close_release and written_c <= base_c:
                return
            decision = (
                Decision.YIELD
                if self.boiler_ownership.yield_until is not None
                and now < self.boiler_ownership.yield_until
                else Decision.WRITE
            )
            await async_write_boiler_setpoint(
                coordinator.hass,
                None,
                ev_options(coordinator),
                control_mode=coordinator.control_mode,
                ownership=decision,
                state=self.boiler_write,
                now=now,
                base_c=base_c,
                violations=(),
                force=True,
                gate_close_release=gate_close_release,
            )
        except Exception:
            _LOGGER.debug("Boiler setpoint release failed", exc_info=True)

    def boiler_release_record(self, coordinator: Any, now: datetime) -> dict | None:
        """Minimal in-memory record for a later removal of the entry, or None.

        Only when the EMS last wrote a setpoint above base and the usual boiler
        gates allow a write now (permission is captured here); never raises.
        """
        try:
            base_c = self._boiler_base_c
            written_c = self.boiler_write.last_written_c
            if base_c is None or written_c is None or written_c <= base_c:
                return None
            options = ev_options(coordinator)
            decision = boiler_write_decision(
                base_c,
                options,
                control_mode=coordinator.control_mode,
                ownership=Decision.WRITE,
            )
            if decision.status != WRITE:
                return None
            entity = resolve_boiler_entity(
                coordinator.hass, options[CONF_BOILER_DEVICE]
            )
            if entity is None:
                return None
            return {
                "entity": entity,
                "base_c": base_c,
                "permitted": True,
                "written_c": written_c,
            }
        except Exception:
            _LOGGER.debug("Boiler release record failed", exc_info=True)
            return None

    def _airco_intent_for(
        self, now: datetime, outcome: Any, inputs: Any, room_id: str | None = None
    ) -> AircoIntent | None:
        """Intent for this quarter from the fresh plan's airco row, or None.

        The plan carries only the total electrical kW. The mode is derived with
        the same predicates the bridge uses for the LP gating (step 0): the
        total goes to the allowed mode, 0 to the other. Both or neither allowed
        gives an ``off`` intent. With ``room_id`` the room's own load and inputs
        are read (``airco_room_ids`` maps room to load name); without it the
        first airco load, as before.
        """
        views = _planned_aircos(inputs)
        if room_id is None:
            airco = views[0] if views else None
        else:
            airco = next((v for v in views if v.room_id == room_id), None)
        name = airco.name if airco is not None else "airco"
        plan = getattr(outcome, "plan", None)
        loads = getattr(plan, "loads", None)
        t_out = getattr(airco, "t_out_c", None)
        if (
            airco is None
            or not t_out
            or getattr(outcome, "status", None) != STATUS_OK
            or not isinstance(loads, Mapping)
            or name not in loads
            or not len(loads[name])
        ):
            return None
        heat_allowed = airco.heat_allowed
        cool_allowed = airco.cool_allowed
        kw = float(loads[name][0])
        intent = airco_intent(
            kw if heat_allowed else 0.0,
            kw if cool_allowed else 0.0,
            self._airco_room_intents.get(room_id)
            if room_id is not None
            else self._airco_intent,
            now=now,
            heat_allowed=heat_allowed,
            cool_allowed=cool_allowed,
        )
        if room_id is not None:
            self._airco_room_intents[room_id] = intent
        else:
            self._airco_intent = intent
        return intent

    async def _observe_rooms(self, coordinator: Any, now: datetime) -> None:
        """Turn manual airco changes seen in the HA state into room blocks.

        Reads only; the one write is the room control store. Never raises.
        """
        try:
            block_state = getattr(coordinator, "room_block_state", None)
            if not isinstance(block_state, RoomBlockState):
                return
            options = ev_options(coordinator)
            duration = override_duration(options.get(CONF_ROOM_OVERRIDE_MINUTES))
            state = block_state
            for room in read_rooms(options):
                if room.stage == ROOM_STAGE_OFF:
                    continue
                observed = _read_room_observation(coordinator.hass, room.airco_entity)
                unit = self.airco_units.get(room.airco_entity)
                written = None
                if unit is not None and unit.last_written is not None:
                    written = RoomWritten(*unit.last_written)
                verdict = detect_manual_change(
                    self._room_observed.get(room.id), observed, written
                )
                if observed.hvac_mode is not None:
                    self._room_observed[room.id] = observed
                state = apply_verdict(state, room.id, verdict, now, duration)
            if state is not block_state:
                coordinator.room_block_state = state
                await self._persist_room_control(coordinator, state)
        except Exception:
            _LOGGER.debug("Room observer failed", exc_info=True)

    def _room_plan_kw(self, inputs: Any, outcome: Any) -> dict[str, float]:
        """Executed airco kW of this quarter per room from the fresh plan."""
        plan = getattr(outcome, "plan", None)
        loads = getattr(plan, "loads", None)
        if getattr(outcome, "status", None) != STATUS_OK or not isinstance(
            loads, Mapping
        ):
            return {}
        out: dict[str, float] = {}
        for room_id, name in _planned_room_names(inputs).items():
            series = loads.get(name)
            if series is not None and len(series):
                kw = float(series[0])
                if math.isfinite(kw):
                    out[room_id] = kw
        return out

    def _compute_room_shadow(
        self,
        coordinator: Any,
        now: datetime,
        inputs: Any = None,
        outcome: Any = None,
    ) -> None:
        """Store the read-only per-room shadow values; never raises."""
        try:
            options = ev_options(coordinator)
            kw = (
                self._room_plan_kw(inputs, outcome)
                if options.get(CONF_AIRCO_PLANNING_ENABLED, False) is True
                else {}
            )
            quarter = quarter_minutes(_quarter_floor(now))
            for room_id, value in kw.items():
                per_room = self._room_planned_kwh.setdefault(room_id, {})
                per_room[quarter] = value * 0.25
                for old in [q for q in per_room if q <= quarter - 8 * 15]:
                    del per_room[old]
            self._room_shadow = airco_room_shadow(
                coordinator, options, now=now, planned_kw=kw
            )
        except Exception:
            _LOGGER.debug("Room shadow failed", exc_info=True)

    async def _persist_room_control(
        self, coordinator: Any, state: RoomBlockState
    ) -> None:
        """Store the room block state after a manual change; best effort."""
        store = getattr(coordinator, "room_control_store", None)
        if store is None:
            return
        try:
            await store.async_save(state)
        except Exception:
            _LOGGER.debug("Room control state not persisted", exc_info=True)

    async def _write_airco(
        self, coordinator: Any, now: datetime, inputs: Any, outcome: Any
    ) -> None:
        """Pass the airco intent to the gated write path; never raises.

        The asset ``AircoPlan`` is not part of the outcome, so ``check_airco``
        is not run and no violations are passed. No option holds the owner's
        base setpoint: the start temperature, clamped to the allowed range, is a
        stand-in until a real source is confirmed. There is no airco read-back,
        so a yield happens only while a yield window is open.
        """
        before = self._airco_marks()
        try:
            views = _planned_aircos(inputs)
            if not views:
                return
            airco = views[0]
            intent = self._airco_intent_for(now, outcome, inputs)
            self._note_would_write(
                coordinator,
                "airco",
                intent is not None
                and (intent.mode != "off" or bool(self._airco_marks())),
            )
            base_c = min(
                max(float(airco.start_temp_c), BASE_SETPOINT_MIN_C),
                BASE_SETPOINT_MAX_C,
            )
            options = ev_options(coordinator)
            for device in dict.fromkeys(read_airco_devices(options)):
                try:
                    await self._write_airco_unit(
                        coordinator, device, intent, options, now, base_c
                    )
                except Exception:
                    _LOGGER.debug("Airco unit write failed", exc_info=True)
        except Exception:
            _LOGGER.debug("Airco write failed", exc_info=True)
        if before != self._airco_marks():
            await self._persist_airco_write(coordinator)

    def _airco_marks(self) -> tuple[Any, ...]:
        return tuple(
            (d, s.last_written, s.last_written_at)
            for d, s in sorted(self.airco_units.items())
            if s.last_written is not None
        )

    async def _write_airco_unit(
        self,
        coordinator: Any,
        device: str,
        intent: AircoIntent | None,
        options: Any,
        now: datetime,
        base_c: float,
    ) -> None:
        """Write one unit with its own state, yield window and read-back."""
        hass = coordinator.hass
        room = next((r for r in read_rooms(options) if r.airco_entity == device), None)
        room_stage = room.stage if room is not None else ROOM_STAGE_SHADOW
        room_block = None
        if room is not None:
            block_state = getattr(coordinator, "room_block_state", None)
            if isinstance(block_state, RoomBlockState):
                room_block = block_reason(block_state, room.id, now)
        if device not in self.airco_units:
            if self._airco_primary is None:
                self._airco_primary = device
                self.airco_units[device] = self.airco_write
                self.airco_ownerships[device] = self.airco_ownership
            else:
                self.airco_units[device] = AircoWriteState()
        state = self.airco_units[device]
        ownership = self.airco_ownerships.get(device, OwnershipState())
        written = state.last_written[1] if state.last_written else None
        decision, ownership = decide(
            ownership,
            written,
            observed_setpoint(hass, device) if written is not None else None,
            now,
            tolerance=0.5,
        )
        self.airco_ownerships[device] = ownership
        if device == self._airco_primary:
            self.airco_ownership = ownership
        await async_write_airco_setpoint(
            hass,
            intent,
            options,
            control_mode=coordinator.control_mode,
            ownership=decision,
            state=state,
            now=now,
            base_c=base_c,
            violations=(),
            device=device,
            room_stage=room_stage,
            room_block=room_block,
        )

    async def _persist_boiler_write(self, coordinator: Any) -> None:
        """Store the last written boiler setpoint so a restart can clear it."""
        store = getattr(coordinator, "boiler_write_store", None)
        if store is None:
            return
        try:
            await store.async_save(self.boiler_write.snapshot())
        except Exception:
            _LOGGER.debug("Boiler write state not persisted", exc_info=True)

    async def _persist_airco_write(self, coordinator: Any) -> None:
        """Store the last written airco setpoint so a restart can clear it."""
        store = getattr(coordinator, "airco_write_store", None)
        if store is None:
            return
        try:
            await store.async_save(
                snapshot_airco_units(self.airco_units, self.airco_write)
            )
        except Exception:
            _LOGGER.debug("Airco write state not persisted", exc_info=True)

    async def _persist_ev_write(self, coordinator: Any) -> None:
        """Store the last written limit so a restart can still clear it."""
        store = getattr(coordinator, "ev_write_store", None)
        if store is None:
            return
        try:
            await store.async_save(self.ev_write.snapshot())
        except Exception:
            _LOGGER.debug("EV write state not persisted", exc_info=True)

    def restore_ev_plan(self, data: dict[str, Any]) -> None:
        """Keep the loaded EV plan dict; restoring it comes later."""
        self._ev_plan_stored = data
        session = data.get("session") if isinstance(data, dict) else None
        if isinstance(session, dict):
            self._ev_session_stored = session
            self._ev_session = session

    def _clear_ev_side_cache(self, persisted: bool) -> None:
        """Drop the side plan cache; mark the stored plan for removal.

        Dirty is set only when a cache existed, so a stored plan that is still
        waiting for its first restore attempt is never destroyed.
        """
        if self._ev_side_cache is not None and persisted:
            self._ev_plan_dirty = True
        self._ev_side_cache = None

    def _ev_plan_snapshot(self) -> dict[str, Any]:
        """The EV plan and session as stored; empty without either."""
        cache = self._ev_side_cache
        spec = self._ev_spec
        out: dict[str, Any] = {}
        if cache is not None and spec is not None:
            out = self._ev_plan_part(cache, spec)
        if self._ev_session:
            out["session"] = dict(self._ev_session)
        return out

    def _ev_session_figure(self, key: str) -> float | None:
        """A figure of the persisted running session; ``None`` without one."""
        value = (self._ev_session or {}).get(key)
        return value if isinstance(value, int | float) else None

    def _ev_plan_part(self, cache: tuple[Any, ...], spec: Any) -> dict[str, Any]:
        at, kw, sig, key, dep, delivered0, _need_total = cache
        return {
            "version": EV_PLAN_SNAPSHOT_VERSION,
            "at": at.isoformat(),
            "plan": [round(float(v), 6) for v in kw],
            "price_signature": list(sig),
            "key": [float(v) for v in key],
            "departure_step": int(dep),
            "delivered0": None if delivered0 is None else float(delivered0),
            "required_kwh": float(spec.required_kwh),
            "target_pct": _num(self._ev_planned_target_pct),
            "plan_car_limit_pct": _num(self._ev_plan_car_limit_pct),
            "plan_target_source": self._ev_plan_target_source,
            "need_total_kwh": float(_need_total),
        }

    def _restore_ev_session(self, state: Any, now: datetime) -> Any:
        """Apply the stored session once, after a restart in a running session.

        Only when the charger charges now, its fresh ``last_changed`` is later
        than the stored start and the stored data is well formed and recent.
        """
        stored, self._ev_session_stored = self._ev_session_stored, None
        if stored is None or not state.charging_now:
            return state
        fresh = state.running_since
        probe = RunningEnergy()
        since = probe.restore(stored, now)
        if since is None or fresh is None or not fresh > since:
            return state
        self._ev_energy = probe
        return replace(state, running_since=since)

    @staticmethod
    def _ev_session_price(coordinator: Any, now: datetime) -> float | None:
        """Price of the current quarter (the basis of the shadow cost) or ``None``."""
        history = getattr(coordinator, "price_history", None)
        if not isinstance(history, Mapping):
            return None
        price = history.get(_quarter_floor(now))
        if isinstance(price, bool) or not isinstance(price, int | float):
            return None
        return float(price) if _finite(price) else None

    def _note_ev_session(self, state: Any, now: datetime) -> None:
        """Keep the session part of the store current; mark dirty on change."""
        snap = self._ev_energy.snapshot() if state.charging_now else None
        old = self._ev_session
        if snap is None or state.running_since is None:
            if old is not None:
                self._ev_session = None
                self._ev_plan_dirty = True
            return
        since = state.running_since.isoformat()
        try:
            moved = (
                abs(float(snap["kwh"]) - float(old["kwh"])) >= 0.5  # type: ignore[index]
                or abs(
                    float(snap["session_kwh"]) - float(old.get("session_kwh", 0.0))  # type: ignore[union-attr]
                )
                >= 0.5
            )
            age = (now - datetime.fromisoformat(old["saved_at"])).total_seconds()  # type: ignore[index]
            fresh = (
                old["running_since"] == since
                and "session_kwh" in old  # an older record is rewritten once
                and not moved
                and 0 <= age < (EV_SESSION_SAVE_INTERVAL_S)
            )
        except (TypeError, KeyError, ValueError):
            fresh = False
        if fresh:
            return
        self._ev_session = {
            "running_since": since,
            **snap,
            "saved_at": now.isoformat(),
        }
        self._ev_plan_dirty = True

    def _log_ev_plan_rejected(self, stored: dict[str, Any], spec: Any, outcome: str):
        """One INFO line with the reason and the compared figures."""
        try:
            stored_need = _num(stored.get("required_kwh"))
            need_delta = (
                None
                if stored_need is None
                else round(float(spec.required_kwh) - stored_need, 3)
            )
            _LOGGER.info(
                "EV plan restore %s (stored departure step %s, current %s, "
                "need delta %s kWh, stored target %s, current target %s)",
                outcome,
                stored.get("departure_step"),
                spec.departure_step,
                need_delta,
                stored.get("target_pct"),
                self._ev_planned_target_pct,
            )
        except Exception:  # logging must never break the plan
            _LOGGER.info("EV plan restore %s", outcome)

    def _restore_ev_side_cache(
        self, stored: dict[str, Any], spec: Any, state: Any, now: datetime
    ) -> tuple[tuple[Any, ...] | None, str]:
        """Cache tuple from a stored snapshot plus the outcome.

        The outcome is ``restored`` or ``rejected:<reason>`` (``version``,
        ``malformed``, ``clock_back``, ``plan_exhausted``, ``key``,
        ``departure_step``, ``not_connected``, ``target_changed``,
        ``need_delta``); the cache is ``None`` when rejected.
        """
        try:
            if stored.get("version") != EV_PLAN_SNAPSHOT_VERSION:
                return None, "rejected:version"
            at = datetime.fromisoformat(stored["at"])
            if at.tzinfo is None:
                return None, "rejected:malformed"
            kw = tuple(float(v) for v in stored["plan"])
            sig = tuple(
                None if v is None else float(v) for v in stored["price_signature"]
            )
            key = tuple(float(v) for v in stored["key"])
            dep = int(stored["departure_step"])
            raw0 = stored["delivered0"]
            delivered0 = None if raw0 is None else float(raw0)
            need = float(stored["required_kwh"])
            elapsed = now - at
            if elapsed < timedelta(0):
                return None, "rejected:clock_back"
            index = int(elapsed / _STEP)
            if index >= len(kw):
                return None, "rejected:plan_exhausted"
            if key != tuple(
                float(v)
                for v in (spec.power_min_kw, spec.power_max_kw, spec.efficiency)
            ):
                return None, "rejected:key"
            if dep - index != spec.departure_step:
                return None, "rejected:departure_step"
            if getattr(state, "connected", None) is False:
                return None, "rejected:not_connected"
            stored_target = _num(stored.get("target_pct"))
            current_target = _num(self._ev_planned_target_pct)
            if stored_target is not None and current_target is not None:
                # The target does not move with the car SoC, the need does.
                if (
                    abs(current_target - stored_target)
                    > EV_PLAN_RESTORE_TARGET_TOLERANCE_PCT
                ):
                    return None, "rejected:target_changed"
            elif (
                abs(float(spec.required_kwh) - need)
                > EV_PLAN_RESTORE_NEED_TOLERANCE_KWH
            ):
                return None, "rejected:need_delta"
            # Same total-need figure as ``_ev_side_plan`` keeps in its cache. A
            # stored total keeps a moved need beyond ``REPLAN_NEED_KWH`` a
            # replan trigger; legacy snapshots start from the current need.
            need_total = _num(stored.get("need_total_kwh"))
            if need_total is None:
                raw_now = getattr(state, "delivered_kwh", None)
                need_total = float(spec.required_kwh) + max(
                    0.0, float(raw_now) if raw_now is not None else 0.0
                ) * float(spec.efficiency)
        except (KeyError, TypeError, ValueError, AttributeError):
            return None, "rejected:malformed"
        return (
            at,
            kw,
            sig,
            (spec.power_min_kw, spec.power_max_kw, spec.efficiency),
            dep,
            delivered0,
            need_total,
        ), "restored"

    async def _persist_ev_plan(self, coordinator: Any) -> None:
        """Save the EV plan snapshot when it changed; never raises."""
        if not self._ev_plan_dirty:
            return
        store = getattr(coordinator, "ev_plan_store", None)
        if store is None:
            return
        snapshot = self._ev_plan_snapshot()
        if snapshot == (self._ev_plan_saved or {}):
            self._ev_plan_dirty = False
            return
        try:
            await store.async_save(snapshot)
        except Exception:
            _LOGGER.debug("EV plan not persisted", exc_info=True)
            return
        self._ev_plan_saved = snapshot
        self._ev_plan_dirty = False

    def _ev_device_plan(self, now: datetime, outcome: Any) -> EvDevicePlan:
        spec = self._ev_spec
        if spec is None:
            self._ev_intent = None
            self._ev_plan = None
            reason = self.ev_reason or "state_unknown"
            off = EvIntent(False, 0.0, 0.0, now)
            return EvDevicePlan(
                off, 0.0, None, reason, self._ev_cycles, self.ev_reason, self.ev_source
            )
        loads = getattr(getattr(outcome, "plan", None), "loads", None)
        if self._ev_side is not None:
            self._ev_plan = (now, self._ev_side[0])
            self._ev_live_delivered0 = None
        elif isinstance(loads, Mapping) and spec.name in loads:
            self._ev_plan = (now, tuple(float(v) for v in loads[spec.name]))
            self._ev_live_delivered0 = self._ev_delivered_kwh
        planned = 0.0
        if self._ev_plan is not None:
            at, kw = self._ev_plan
            index = max(0, int((now - at) / _STEP))
            planned = kw[index] if index < len(kw) else 0.0
        intent = ev_intent(
            planned,
            self._ev_intent,
            now=now,
            min_kw=max(spec.power_min_kw, 1e-9),
            max_kw=max(spec.power_max_kw, spec.power_min_kw, 1e-9),
            step_minutes=spec.step_hours * 60.0,
        )
        self._ev_intent = intent
        reason = None
        if not intent.on:
            reason = "after_departure" if spec.departure_step == 0 else "below_min"
        limit = intent.limit_w if intent.on else None
        return EvDevicePlan(
            intent,
            planned,
            limit,
            reason,
            self._ev_cycles,
            self.ev_reason,
            self.ev_source,
        )

    def _ev_side_plan(
        self, spec: Any, prices: tuple[float, ...], state: Any, now: datetime
    ) -> tuple[float, ...]:
        """Side plan kW per quarter from ``now``; replans only on a trigger.

        Triggers: no plan yet, a changed price series, a changed charger spec
        or departure, a total energy need that moved by more than
        ``REPLAN_NEED_KWH`` (new SoC or target), an exhausted plan, or planned
        versus delivered energy deviating beyond ``REPLAN_DEVIATION_KWH``.
        Otherwise the cached plan is reused from the current quarter on.
        """
        if self._ev_side_cache is None and self._ev_plan_stored is not None:
            stored, self._ev_plan_stored = self._ev_plan_stored, None
            session_only = (
                isinstance(stored, dict)
                and "version" not in stored
                and "plan" not in stored
                and "session" in stored
            )
            if isinstance(stored, dict) and stored and not session_only:
                restored, outcome = self._restore_ev_side_cache(
                    stored, spec, state, now
                )
            else:
                restored, outcome = None, "empty"
            self._ev_plan_restore_outcome = outcome
            if session_only:
                pass  # only the session part was stored: nothing to restore or clean
            elif restored is not None:
                self._ev_side_cache = restored
                self._ev_plan_target_pct = _num(stored.get("target_pct"))
                # The limit and source the stored plan was made with, not the
                # current ones; legacy snapshots without them stay unknown.
                self._ev_plan_car_limit_pct = _num(stored.get("plan_car_limit_pct"))
                source = stored.get("plan_target_source")
                self._ev_plan_target_source = (
                    source if isinstance(source, str) else None
                )
                self._ev_plan_saved = stored
            else:
                self._ev_plan_dirty = True  # no stale plan stays on disk
                if outcome != "empty":
                    self._log_ev_plan_rejected(stored, spec, outcome)
        elif self._ev_plan_restore_outcome is None:
            self._ev_plan_restore_outcome = "empty"
        raw = getattr(state, "delivered_kwh", None)
        delivered = (
            float(raw)
            if isinstance(raw, int | float) and not isinstance(raw, bool)
            else None
        )
        signature = price_signature(prices)
        key = (spec.power_min_kw, spec.power_max_kw, spec.efficiency)
        # Total need incl. what the session delivered already (``required_kwh``
        # subtracts it), so delivery alone never counts as a changed need.
        need_total = spec.required_kwh + max(0.0, delivered or 0.0) * spec.efficiency
        need_changed = False
        target_changed = False
        cache = self._ev_side_cache
        planned = 0.0
        index = 0
        spec_changed = False
        prices_changed = False
        exhausted = False
        if cache is not None:
            at, kw, old_sig, old_key, old_dep, delivered0, old_need = cache
            need_changed = abs(need_total - old_need) > REPLAN_NEED_KWH
            # A car-limit move of a point or two stays below REPLAN_NEED_KWH;
            # the planned target itself carries the limit into the reuse check.
            planned_target = _num(self._ev_planned_target_pct)
            target_changed = (
                planned_target is not None
                and self._ev_plan_target_pct is not None
                and abs(planned_target - self._ev_plan_target_pct) > 1e-6
            )
            index = max(0, int((now - at) / _STEP))
            prices_changed = _prices_changed(old_sig, signature, index)
            spec_changed = old_key != key or old_dep != spec.departure_step + index
            exhausted = index >= len(kw)
            if delivered is not None and delivered0 is not None:
                if delivered < delivered0:
                    spec_changed = True  # a new session restarted the counter
                    delivered = None
                else:
                    delivered -= delivered0
            else:
                delivered = None
            planned = planned_kwh_since(kw, at, now, _STEP.total_seconds())
        reason = replan_reason(
            have_plan=cache is not None,
            prices_changed=prices_changed,
            spec_changed=spec_changed,
            exhausted=exhausted,
            planned_kwh=planned,
            delivered_kwh=delivered,
            need_changed=need_changed,
            target_changed=target_changed,
        )
        if reason == REPLAN_NONE and cache is not None:
            return cache[1][index:]
        self.ev_planner_calls += 1
        self.ev_last_replan = reason
        self._ev_plan_target_pct = _num(self._ev_planned_target_pct)
        self._ev_plan_car_limit_pct = self._ev_car_limit_pct
        self._ev_plan_target_source = self._ev_target_source
        plan = shadow_side_plan(spec, prices)
        self._ev_side_cache = (
            now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0),
            plan,
            signature,
            key,
            spec.departure_step,
            getattr(state, "delivered_kwh", None),
            need_total,
        )
        self._ev_plan_dirty = True
        return plan

    def _ev_power_median(self, state: Any, options: Mapping[str, Any]) -> float | None:
        """Median of the last ``EV_POWER_SAMPLES`` running-session powers (kW).

        ``None`` until the buffer is full. The buffer is cleared when the car is
        not connected or the power is missing, unhealthy or below the minimum.
        """
        samples = self._ev_power_samples
        try:
            p_min_w = float(options.get("ev_power_min_w"))
            power = state.power_kw
            usable = (
                state.connected is not False
                and state.power_health == HEALTH_OK
                and power is not None
                and power * 1000.0 >= p_min_w
            )
        except (TypeError, ValueError):
            usable = False
        if not usable:
            samples.clear()
            return None
        samples.append(float(power))
        if len(samples) < EV_POWER_SAMPLES:
            return None
        return float(statistics.median(samples))

    def _ev_limit_lowered_by_ems(self, options: Mapping[str, Any]) -> bool:
        """The last limit the EMS wrote is below the configured maximum current.

        Read from the write state, which is restored after a restart.
        """
        written = self.ev_write.last_written
        if written is None:
            return False
        try:
            max_a = float(options.get(CONF_EV_MAX_CURRENT_A, DEFAULT_EV_MAX_CURRENT_A))
        except (TypeError, ValueError):
            return False
        return written < max_a

    def _observe_plug(self, state: Any, options: Any, now: datetime) -> None:
        """Compare the charger and the car plug state; informational only."""
        # ``connection_disagree`` is set only when both readings are known and
        # differ, so a plug-only verdict (charger unknown) counts as agreement.
        disagree = state is not None and state.connection_disagree
        seconds = self._ev_agreement.observe_disagree(now, disagree)
        if not options.get("ev_plug_entity"):
            self._ev_mismatch_s = None
            self._ev_source_disagreement = None
            self._ev_disagreement_flag = None
            return
        self._ev_mismatch_s = seconds
        self._ev_source_disagreement = seconds > 0
        self._ev_disagreement_flag = seconds > DISAGREEMENT_FLAG_S

    def _with_ev(self, coordinator: Any, now: datetime, inputs: Any) -> Any:
        """Stage the EV, then cap the executed problems at the effective limit.

        The cap applies in every stage (off, shadow, live), with or without an EV
        spec and during an outage. Never raises, never writes.
        """
        result = self._with_ev_stage(coordinator, now, inputs)
        try:
            limit = effective_grid_import_limit_kw(ev_options(coordinator))
            if limit is None:
                return result
            # The car is outside the LP in off and shadow: leave it room.
            limit = max(0.0, limit - self._ev_import_deduct_kw)
            problem = result.problem
            fallback = result.fallback_problem
            new_problem = (
                replace(problem, max_import_kw=limit)
                if problem.max_import_kw is None
                else problem
            )
            new_fallback = (
                replace(fallback, max_import_kw=limit)
                if fallback is not None and fallback.max_import_kw is None
                else fallback
            )
            if new_problem is problem and new_fallback is fallback:
                return result
            return replace(result, problem=new_problem, fallback_problem=new_fallback)
        except Exception:
            _LOGGER.debug("import limit cap failed", exc_info=True)
            return result

    def _with_ev_stage(self, coordinator: Any, now: datetime, inputs: Any) -> Any:
        """Add the EV to the problem when planned; never raises, never writes."""
        self._ev_build_failed = False
        self._ev_import_deduct_kw = 0.0
        try:
            if not ev_allowed_by_outage(_outage_state_of(coordinator)):
                # Outage management has priority: no EV load, intent stays off.
                self.ev_reason = REASON_OUTAGE
                self.ev_source = None
                self._ev_target_source = None
                self._ev_car_limit_pct = None
                self._ev_planned_target_pct = None
                self._ev_spec = None
                self._ev_awaiting_authorization = False
                self._ev_need_kwh_per_pct = None
                self._ev_side = None
                return inputs
            options = ev_options(coordinator)
            state = (
                read_ev_state(coordinator.hass, options, now)
                if options.get("ev_planning_enabled")
                else None
            )
            if state is not None:
                record = getattr(coordinator, "record_ev_connection", None)
                healthy_power = (
                    state.power_kw if state.power_health == HEALTH_OK else None
                )
                try:
                    self.plan_execution.ev_sample(now, healthy_power)
                except Exception:
                    _LOGGER.debug("EV charger power sample failed", exc_info=True)
                if record is not None:
                    healthy_soc = (
                        state.soc if state.soc_health in (None, HEALTH_OK) else None
                    )
                    record(now, state.connected, healthy_power, healthy_soc)
                if state.connected is False:
                    coordinator.ev_charge_now = False
                lowered = self._ev_limit_lowered_by_ems(options)
                if lowered:
                    # Our own lower limit shapes the measured power: forget it so
                    # the median is measured afresh once the limit is raised.
                    self._ev_power_samples.clear()
                if state.connected is True:
                    if self._ev_connected_since is None:
                        self._ev_connected_since = now
                elif state.connected is False:
                    self._ev_connected_since = None
                state = self._restore_ev_session(state, now)
                delivered = self._ev_energy.update(
                    now,
                    state.running_since if state.charging_now else None,
                    state.power_kw,
                    state.soc_age_min,
                    self._ev_session_price(coordinator, now),
                )
                state = replace(
                    state,
                    connected_since=self._ev_connected_since,
                    charge_now=bool(getattr(coordinator, "ev_charge_now", False)),
                    limit_lowered_by_ems=lowered,
                    power_median_kw=(
                        None if lowered else self._ev_power_median(state, options)
                    ),
                    delivered_kwh=delivered,
                )
                self._note_ev_session(state, now)
                state = self._with_soc_estimate(state, options, now)
            raw_delivered = getattr(state, "delivered_kwh", None)
            self._ev_delivered_kwh = (
                float(raw_delivered)
                if isinstance(raw_delivered, int | float)
                and not isinstance(raw_delivered, bool)
                else None
            )
            self._ev_charging = state is not None and state.charging_now
            self._ev_import_deduct_kw = _ev_import_deduction_kw(options, state)
            self._ev_running_since = state.running_since if self._ev_charging else None
            self._ev_connected_source = (
                state.connected_source if state is not None else None
            )
            self._observe_plug(state, options, now)
            problem = inputs.problem
            plan_awaiting = not ev_write_allowed(options)
            ev = ev_spec_from_state(
                options,
                state,
                now,
                steps=problem.steps,
                step_hours=problem.step_h,
                plan_while_awaiting_authorization=plan_awaiting,
            )
            if not ev_write_allowed(options):
                # Shadow only: the learned efficiency never reaches the LP.
                learned = self._learned_kwh_per_pct(coordinator, options)
                if learned is not None:
                    ev = ev_spec_from_state(
                        options,
                        state,
                        now,
                        steps=problem.steps,
                        step_hours=problem.step_h,
                        learned_kwh_per_pct=learned,
                        plan_while_awaiting_authorization=plan_awaiting,
                    )
            if state is not None and (
                ev.reason == REASON_ALREADY_AT_TARGET
                or (ev.spec is not None and ev.spec.required_kwh <= 1e-6)
            ):
                # Target reached: nothing left to charge now.
                coordinator.ev_charge_now = False
        except Exception:
            _LOGGER.debug("EV inputs failed", exc_info=True)
            self.ev_reason = "state_unknown"
            self._ev_target_source = None
            self._ev_car_limit_pct = None
            self._ev_planned_target_pct = None
            self._ev_spec = None
            self._ev_awaiting_authorization = False
            self._ev_need_kwh_per_pct = None
            self._ev_side = None
            return inputs
        self._ev_side = None
        self._ev_power_cap_source = ev.power_cap_source
        self._ev_power_cap_w = ev.power_cap_w
        self._ev_window_source = ev.window_source
        self._ev_need_kwh_per_pct = ev.need_kwh_per_pct
        self.ev_reason = ev.reason
        self._ev_awaiting_authorization = bool(
            getattr(ev, "awaiting_authorization", False)
        )
        self.ev_source = ev.source
        self._ev_target_source = ev.target_source
        self._ev_car_limit_pct = getattr(ev, "car_limit_pct", None)
        self._ev_planned_target_pct = getattr(ev, "planned_target_pct", None)
        self._ev_spec = ev.spec
        self._ev_soc = _soc_fraction(options, state)[0] if state is not None else None
        self._record_ev_inputs(coordinator, options, state, ev, now)
        self._ev_soc_age_min = (
            state.soc_age_min
            if state is not None and self._ev_soc is not None
            else None
        )
        self._ev_soc_unchanged_min = (
            state.soc_unchanged_min if state is not None else None
        )
        self._ev_soc_energy_entity = usable_ev_energy_entity(
            getattr(coordinator, "hass", None), options.get("ev_energy_added_entity")
        )
        self._ev_soc_age_source = (
            state.soc_age_source
            if state is not None and self._ev_soc is not None
            else None
        )
        self._ev_soc_source = (
            soc_source_of(options, state) if state is not None else None
        )
        self._ev_soc_reason = (
            soc_reason_of(options, state) if state is not None else None
        )
        if ev.spec is None:
            # Unplugged clears the stored plan too; an unknown car state only
            # drops the memory copy and keeps the disk copy.
            self._clear_ev_side_cache(
                persisted=state is not None and state.connected is False
            )
            return inputs
        if not ev_write_allowed(options):
            # Shadow is LP-neutral (D-0435): plan beside the LP from a copy of
            # the prices, never add the EV load to the problem.
            try:
                prices = tuple(float(v) for v in problem.import_price)
                plan = self._ev_side_plan(ev.spec, prices, state, now)
                self._ev_side = (plan, prices)
            except Exception:
                _LOGGER.debug("EV side plan failed", exc_info=True)
            return inputs
        limit = effective_grid_import_limit_kw(options)
        if limit is not None:
            problem = replace(problem, max_import_kw=limit)
        ev_rows = ev_phase_indices(ev_phase_count(options))
        try:
            problem = (
                JointProblemBuilder(problem).add_ev(ev.spec, phases=ev_rows).build()
            )
            fallback = inputs.fallback_problem
            if fallback is not None:
                try:
                    short = ev_spec_from_state(
                        options,
                        state,
                        now,
                        steps=fallback.steps,
                        step_hours=fallback.step_h,
                    ).spec
                except Exception:
                    short = None
                # Without a matching EV spec the fallback would plan another problem.
                fallback = (
                    JointProblemBuilder(fallback).add_ev(short, phases=ev_rows).build()
                    if short is not None
                    else None
                )
                if fallback is not None and limit is not None:
                    fallback = replace(fallback, max_import_kw=limit)
            return replace(
                inputs,
                problem=problem,
                fallback_problem=fallback,
            )
        except Exception as err:
            # A fault while joining the EV load: plan without the EV.
            _LOGGER.warning("EV load left out of the plan: %s", type(err).__name__)
            self._ev_build_failed = True
            return inputs

    def note_price_event(self, at: datetime) -> None:
        """Remember when a changed price signature was seen (first one wins)."""
        if self._price_event_at is None:
            self._price_event_at = at

    def _record_replan(self, outcome: Any, now: datetime) -> None:
        """Keep trigger, reason, time and price-event latency of this replan."""
        seconds: float | None = None
        if outcome.trigger == "price_set" and self._price_event_at is not None:
            seconds = max(0.0, (now - self._price_event_at).total_seconds())
            self._price_event_at = None
        self.last_replan = {
            "trigger": outcome.trigger,
            "reason": outcome.trigger,
            "at": now.isoformat(),
            "price_event_to_replan_seconds": seconds,
        }

    def _recognition_checks_block(self) -> dict[str, Any]:
        """Which recognition checks failed, for a ``not_recognised`` verdict.

        Names and count-only details (no entity id). Before the first recognition
        run the flag is false and there is no failure list.
        """
        report = self.recognition_report
        checks = getattr(report, "checks", None)
        if checks is None:
            return {"recognition_evaluated": False}
        return {
            "recognition_evaluated": True,
            "recognition_failed_checks": [
                {"name": check.name, "detail": check.detail}
                for check in checks
                if not check.ok
            ],
        }

    def diagnostics(self) -> dict[str, Any] | None:
        """Numbers and closed-enum strings only; ``None`` before any run."""
        outcome = self.last_outcome
        if outcome is None:
            if self.last_failure is None:
                return None
            return {
                "last_status": None,
                "last_input_reason": self.last_reason,
                "last_failure": self.last_failure,
            }
        return {
            "shadow_evidence": {
                **self.shadow_evidence.as_dict(),
                **self._recognition_checks_block(),
            },
            "shadow_value": self.shadow_value,
            "timings": self.timings.summary(),
            "last_status": outcome.status,
            "last_trigger": self.last_trigger,
            "last_replan": self.last_replan
            or {
                "trigger": None,
                "reason": None,
                "at": None,
                "price_event_to_replan_seconds": None,
            },
            "last_input_reason": self.last_reason,
            "last_failure": self.last_failure,
            "plan_execution": self.plan_execution.summary(),
            "non_steerable": self._non_steerable_block(),
            "own_mode_far_row_guard": self._own_mode_far_row_guard_block(),
            "reserve_recovery": (
                self.recovery_status
                if self.recovery_plan is None or self.recovery_status is None
                else {**self.recovery_status, **self.recovery_plan}
            ),
            "purchase_class_counts": self._purchase_class_counts(),
            "reserve_source": self._emergency.reserve_source,
            "restart_gate": self._restart_gate_block(),
            "net_return_restore": getattr(self.net_return, "restore_info", None),
            "net_return_last_seal": self.net_return.last_seal()
            if hasattr(self.net_return, "last_seal")
            else None,
        }

    def _restart_gate_block(self) -> dict[str, Any] | None:
        """First-action gate of the last evaluation (booleans only); never raises."""
        live = self.non_steerable_source
        gate = getattr(live, "gate", None)
        if not isinstance(gate, FirstActionGate):
            # Armed but not yet evaluated (a cold start still counting its
            # streak): show the guards as not passed. Never armed: nothing.
            if not isinstance(live, LiveSelector) or not live.gate_pending:
                return None
            gate = FirstActionGate()
        return {
            **gate.as_dict(),
            "marker_honoured": bool(getattr(live, "marker_honoured", False)),
            "marker_present": bool(
                getattr(live, "marker_honoured", False)
                or getattr(live, "marker_present", False)
            ),
            "marker_invalid_reason": getattr(live, "marker_invalid_reason", None),
            "pending": bool(getattr(live, "gate_pending", False)),
            "ok_streak": int(live.chain.ok_streak),
            "recovery_cycles": RECOVERY_CYCLES,
            "restart_source": str(live.restart_source),
            "plan_restored": live._restored is not None,
            "plan_age_minutes": live.restored_plan_age_minutes(dt_util.utcnow()),
            **self._recovery_block(live.chain),
            "steering_gap": live.steering_gap(dt_util.utcnow()),
        }

    @staticmethod
    def _recovery_block(chain: Any) -> dict[str, Any]:
        """Open recovery: start, deadline and cause counters; nulls when closed."""
        empty: dict[str, Any] = {
            "recovery_started_at": None,
            "recovery_deadline": None,
            "recovery_cause": None,
        }
        try:
            started = chain.recovery_started_at
            if started is None:
                return empty
            deadline = chain.recovery_deadline
            cause = chain.cause
            return {
                "recovery_started_at": started.isoformat(),
                "recovery_deadline": None if deadline is None else deadline.isoformat(),
                "recovery_cause": (
                    None
                    if cause is None
                    else {
                        "ok_solves": int(cause.ok_solves),
                        "reloads": int(cause.reloads),
                        "last_failure": cause.last_failure,
                    }
                ),
            }
        except Exception:
            return empty

    async def _async_shadow_pv_only(
        self, coordinator: Any, problem: Any, live_plan: Any = None
    ) -> None:
        """Second solve with ``pv_only_charge`` forced on; evidence only.

        Skipped while recognition fails (CPU) and while the flag is open (the live
        problem then has the intent itself). The result goes to the counter and
        nowhere else: no actuator, plan view, sensor or dispatch sees it. A failed
        solve leaves the counter as it was.
        """
        if not self.recognition_ok:
            return
        if self.extended_dispatch_open:
            self.shadow_evidence.note_skipped(VERDICT_SKIPPED_GATE_OPEN)
            return
        try:
            floor_pct = coordinator.shadow_evidence_floor_percent()
            shadow = shadow_pv_only_problem(problem)
            plan = await coordinator.hass.async_add_executor_job(
                lambda: solve_joint(shadow, time_limit_s=10.0)
            )
            capability = ActuatorCapability.from_specs(
                problem.battery, problem.inverter, problem.max_export_kw
            )
            verdict = judge_shadow_plan(
                plan,
                max_charge_kw=capability.max_charge_kw,
                floor_kwh_value=floor_kwh(floor_pct, problem.battery.capacity_kwh),
                min_command_kw=capability.min_command_kw,
                max_power_kw=capability.max_power_kw,
            )
        except Exception:  # evidence must never stop the planning run
            _LOGGER.debug("shadow pv_only_charge solve failed", exc_info=True)
            return
        self.shadow_evidence.observe(verdict)
        self.shadow_value = self._shadow_value(problem, plan, live_plan)

    def _session_energy_kwh(self, state: Any) -> float | None:
        """The energy counter of the running session, else ``None``.

        The counter counts only when it changed no earlier than a minute before
        ``running_since`` (else it still holds the previous session). A drop
        beyond the tolerance inside one ``running_since`` is a counter reset
        and suppresses the estimate for the rest of that session.
        """
        since = state.running_since if state.charging_now else None
        if since is None:
            self._ev_energy_last = self._ev_energy_session = None
            self._ev_energy_reset = False
            return None
        if self._ev_energy_session != since:
            self._ev_energy_session = since
            self._ev_energy_last = None
            self._ev_energy_reset = False
        kwh = state.energy_kwh
        if kwh is not None and state.energy_health == HEALTH_OK:
            last = self._ev_energy_last
            if last is not None and kwh < last - ev_c.ENERGY_DROP_TOLERANCE_KWH:
                self._ev_energy_reset = True
            self._ev_energy_last = kwh
        else:
            kwh = None
        if self._ev_energy_reset or kwh is None:
            return None
        changed = state.energy_changed_at
        try:
            if changed is None or changed < since - timedelta(seconds=60):
                return None
        except TypeError:
            return None
        return kwh

    def _with_soc_estimate(
        self, state: Any, options: Mapping[str, Any], now: datetime
    ) -> Any:
        """Plan input: the estimated SoC of a frozen car SoC; never raises."""
        soc = state.soc if state.soc_health in (None, HEALTH_OK) else state.soc_raw
        if soc is None or not options.get(ev_c.CONF_EV_SOC_ENTITY):
            return state
        since = state.running_since if state.charging_now else None
        eff = options.get(ev_c.CONF_EV_CHARGE_EFFICIENCY)
        est = estimate_frozen_soc(
            soc_pct=soc,
            soc_changed_at=state.soc_changed_at,
            running_since=since,
            now=now,
            session_kwh=self._session_energy_kwh(state),
            battery_kwh=options.get(ev_c.CONF_EV_BATTERY_KWH),
            efficiency=ev_c.DEFAULT_EV_CHARGE_EFFICIENCY if eff is None else eff,
        )
        if est.source != ev_c.SOC_SOURCE_ESTIMATED or est.soc_pct is None:
            return replace(state, soc_reason=est.reason)
        # The estimate already holds the session energy: do not count it twice.
        return replace(
            state,
            soc_estimated_pct=est.soc_pct,
            soc_reason=est.reason,
            delivered_kwh=0.0,
        )

    @staticmethod
    def _learned_kwh_per_pct(
        coordinator: Any, options: Mapping[str, Any]
    ) -> float | None:
        """Learned grid kWh per SoC point (shadow need only); ``None`` if unknown."""
        try:
            eff = options.get(ev_c.CONF_EV_CHARGE_EFFICIENCY)
            return learned_kwh_per_pct(
                getattr(coordinator, "ev_sessions", None),
                options.get(ev_c.CONF_EV_BATTERY_KWH),
                ev_c.DEFAULT_EV_CHARGE_EFFICIENCY if eff is None else eff,
            )
        except Exception:
            return None

    def _record_ev_inputs(
        self, coordinator: Any, options: Any, state: Any, ev: Any, now: datetime
    ) -> None:
        """Record this day's EV plan inputs for diagnostics; never raises, no effect."""
        try:
            from .ems.ev import input_record as ir
            from .ems.planner import ev_inputs as evi

            spec = ev.spec
            soc = evi._soc_fraction(options, state)[0] if state is not None else None
            wanted_source = ev.target_source
            wanted_reason = None
            if state is not None and spec is not None:
                _t, wanted_source, wanted_reason = evi.resolve_target_soc(
                    options, state
                )
            learned = self._learned_ev_kwh(coordinator, now)
            sessions = getattr(coordinator, "ev_sessions", None)
            record = ir.build_ev_input_record(
                soc_pct=None if soc is None else soc * 100.0,
                soc_source=(
                    evi.soc_source_of(options, state) if state is not None else None
                ),
                soc_reason=(
                    evi.soc_reason_of(options, state) if state is not None else None
                ),
                soc_configured=bool(options.get(ev_c.CONF_EV_SOC_ENTITY)),
                plugged_in=None if state is None else state.connected,
                plug_source=(
                    None
                    if state is None
                    else (getattr(state, "connected_source", None) or "charger")
                ),
                wanted_soc_pct=ev.planned_target_pct,
                wanted_source=wanted_source,
                wanted_reason=wanted_reason,
                available_min=(
                    None
                    if spec is None
                    else spec.departure_step * spec.step_hours * 60.0
                ),
                available_source=ir.SOURCE_PLAN,
                plan_reason=ev.reason,
                learned_avg_kwh=learned if learned > 0.0 and sessions else None,
            )
            self.ev_input_days[now.date().isoformat()] = record
            ir.keep_recent(self.ev_input_days, now.date())
        except Exception:
            _LOGGER.debug("EV input record failed", exc_info=True)

    @staticmethod
    def _learned_ev_kwh(coordinator: Any, now: datetime) -> float:
        """Learned EV kWh expected today from the charge sessions; 0 when unknown."""
        try:
            sessions = getattr(coordinator, "ev_sessions", None)
            kwh = session_expectation(sessions, now.date(), now.date()).kwh
            return float(kwh) if math.isfinite(kwh) and kwh > 0.0 else 0.0
        except Exception:
            return 0.0

    def _shadow_joint_spec(
        self, coordinator: Any, now: datetime, problem: Any
    ) -> tuple[Any, tuple[int, ...], float | None, str, str | None]:
        """Shadow EV spec for the joint solve, the source of its need and ``ev.reason``.

        Sets no executed EV state: ``ev_reason``, ``_ev_spec`` and
        ``ev_charge_now`` stay untouched. With a departure spec the hard
        ``min_kwh`` is never changed; the learned expectation may only raise the
        soft target. Without a plugged-in session the learned expectation is the
        soft target over the whole horizon. A SoC problem (``soc_*``, #3517)
        keeps the departure behaviour: the expectation does not override it.
        """
        options = ev_options(coordinator)
        state = read_ev_state(coordinator.hass, options, now)
        ev = ev_spec_from_state(
            options,
            state,
            now,
            steps=problem.steps,
            step_hours=problem.step_h,
            learned_kwh_per_pct=self._learned_kwh_per_pct(coordinator, options),
            plan_while_awaiting_authorization=True,
        )
        phases = ev_phase_count(options)
        rows = ev_phase_indices(phases)
        limit = import_limit_kw(options)
        spec = ev.spec
        source = sj.NEED_SOURCE_NONE
        soc_problem = str(ev.reason or "").startswith("soc_")
        learned = 0.0
        if not soc_problem and (spec is not None or ev.reason == REASON_NOT_CONNECTED):
            learned = self._learned_ev_kwh(coordinator, now)
        if spec is not None:
            source = (
                ev_c.SOURCE_LEARNED_EFFICIENCY
                if ev.source == ev_c.SOURCE_LEARNED_EFFICIENCY
                else sj.NEED_SOURCE_DEPARTURE
            )
            soft = spec.soft_target_kwh
            if soft is not None and learned > soft:
                spec = replace(spec, soft_target_kwh=learned, required_kwh=learned)
                source = sj.NEED_SOURCE_LEARNED
        elif learned > 0.0:
            spec = self._learned_only_spec(options, problem, learned, limit)
            if spec is not None:
                source = sj.NEED_SOURCE_LEARNED
        if spec is not None:
            try:
                amps = float(options.get("ev_min_current_a", DEFAULT_MIN_CURRENT_A))
            except (TypeError, ValueError):
                amps = DEFAULT_MIN_CURRENT_A
            min_kw = min(charger_power_kw(amps, phases), spec.power_max_kw)
            spec = replace(spec, power_min_kw=min_kw)
        return spec, rows, limit, source, ev.reason

    @staticmethod
    def _learned_only_spec(
        options: Mapping[str, Any], problem: Any, learned: float, limit: float | None
    ) -> Any:
        """Soft-only EV (no hard minimum) over the horizon; ``None`` if unusable."""
        try:
            p_min = float(options[KEY_POWER_MIN_W]) / 1000.0
            p_max = float(options[KEY_POWER_MAX_W]) / 1000.0
            eff = float(
                options.get(
                    ev_c.CONF_EV_CHARGE_EFFICIENCY, ev_c.DEFAULT_EV_CHARGE_EFFICIENCY
                )
            )
            deliverable = max_deliverable_kwh(
                p_max, problem.steps, problem.step_h, eff, limit
            )
            soft = min(learned, deliverable)
            if not (soft > 0.0 and 0.0 <= p_min <= p_max):
                return None
            return EvCharger(
                steps=problem.steps,
                plugged_in=True,
                departure_step=problem.steps,
                required_kwh=soft,
                power_min_kw=p_min,
                power_max_kw=p_max,
                efficiency=eff,
                step_hours=problem.step_h,
                min_kwh=0.0,
                soft_target_kwh=soft,
                shortfall_cost_eur_per_kwh=ev_c.DEFAULT_EV_SHORTFALL_EUR_PER_KWH,
            )
        except (KeyError, TypeError, ValueError):
            return None

    def _shadow_all_in_prices(
        self, coordinator: Any, now: datetime, problem: Any
    ) -> tuple[float, ...]:
        """All-in import price per plan step for the joint exclusivity rule.

        Taken from the price service (``coordinator.priced_quarters``, the pair
        the LP is priced with); the regime (netting or not) is already inside
        those prices, which come from the tariff rules. A step the service does
        not cover keeps the problem's own import price (all-in as well), so a
        missing quarter never lifts the ban. The bare market price is never used.
        """
        priced = self._quarter_prices(coordinator)
        first = _quarter_floor(now)
        out: list[float] = []
        for t in range(problem.steps):
            row = priced.get(first + timedelta(minutes=15 * t))
            out.append(
                float(row[0]) if row is not None else float(problem.import_price[t])
            )
        return tuple(out)

    @staticmethod
    def _effective_element_peak_kw(coordinator: Any) -> float | None:
        """Learned element peak that counts for planning (above the heat-pump level)."""
        peak = _learned_element_peak_kw(coordinator)
        hp_kw = _learned_heat_pump_kw(coordinator)
        if peak is None or (hp_kw is not None and peak <= hp_kw):
            return None
        return peak

    @staticmethod
    def _boiler_ordering_extra(problem: Any, ordered_plan: Any) -> float | None:
        """Cost of the ordered plan minus the same problem without the ordering.

        One counterfactual solve; ``None`` without an ordering, or when that solve
        fails or times out (never an error). Runs in the executor job.
        """
        if not getattr(problem, "boiler_before_ev", False):
            return None
        try:
            free = solve_joint(
                replace(problem, boiler_before_ev=False), time_limit_s=10.0
            )
            return float(ordered_plan.objective_eur) - float(free.objective_eur)
        except Exception:  # a diagnostic never stops planning (incl. SolveTimeout)
            _LOGGER.debug("boiler ordering counterfactual failed", exc_info=True)
            return None

    async def _async_shadow_joint(
        self, coordinator: Any, now: datetime, base: Any
    ) -> None:
        """Separate joint solve (EV-free base plus shadow EV); memory only.

        Starts from the EV-free ``base`` problem and builds its own problem, so
        only the recognition guard applies (also while the extended dispatch gate
        is open). The executed run never sees it: a failure is kept as
        ``status=failed`` on ``shadow_joint`` and nothing else.
        """
        if not self.recognition_ok:
            self.shadow_joint = replace(
                sj.skipped(sj.REASON_RECOGNITION_NOT_OK),
                actual=self._skipped_actual(
                    coordinator, now, ACTUAL_RECOGNITION_NOT_OK
                ),
            )
            return
        try:
            spec, rows, limit, source, ev_reason = self._shadow_joint_spec(
                coordinator, now, base
            )
            if spec is None:
                self.shadow_joint = replace(
                    sj.skipped(sj.REASON_NO_EV_SPEC),
                    ev_reason=ev_reason or None,
                    import_limit_kw=limit,
                    import_limit_source=sj.limit_source(limit),
                    actual=self._skipped_actual(coordinator, now, ACTUAL_NO_EV_SPEC),
                )
                return
            phase_limit = phase_limit_from_amps(
                ev_options(coordinator).get(CONF_GRID_CONNECTION_A_PER_PHASE)
            )
            problem = shadow_joint_problem(
                base,
                spec,
                rows,
                limit,
                phase_limit,
                self._shadow_all_in_prices(coordinator, now, base),
                boiler_before_ev=True,
                element_peak_kw=self._effective_element_peak_kw(coordinator),
            )

            def _solve() -> tuple[Any, float | None]:
                solved = solve_joint(problem, time_limit_s=10.0)
                return solved, self._boiler_ordering_extra(problem, solved)

            plan, extra_eur = await coordinator.hass.async_add_executor_job(_solve)
            ordered = bool(getattr(problem, "boiler_before_ev", False))
            self.shadow_joint = replace(
                sj.from_plan(plan, problem.step_h, spec.power_min_kw, problem.load_kwh),
                boiler_ordering_extra_eur=extra_eur,
                boiler_ordering_relaxed=(
                    bool(getattr(plan.raw, "ordering_relaxed", False))
                    if ordered
                    else None
                ),
                need_source=source,
                **self._shadow_stop(coordinator, now, spec),
                import_limit_kw=limit,
                import_limit_source=sj.limit_source(limit),
                **self._shadow_comparison(plan, problem, spec),
                **self._shadow_peak_sum(plan, problem, limit),
                **self._shadow_phase_binding(plan, problem),
                **self._shadow_negative_price(coordinator, now, plan, problem),
                **self._surplus_routing(coordinator, now, plan, problem, spec),
                actual=self._shadow_actual(coordinator, now),
            )
        except Exception as exc:  # evidence must never stop the planning run
            _LOGGER.debug("shadow joint solve failed", exc_info=True)
            self.shadow_joint = sj.failed(exc)

    def _note_executed_import(
        self, coordinator: Any, inputs: Any, outcome: Any
    ) -> None:
        """Diagnostic: does the executed plan exceed the import limit? Never raises."""
        self.executed_import = None
        if outcome.status != STATUS_OK or outcome.plan is None:
            return
        try:
            options = ev_options(coordinator)
            if not options.get("ev_shadow_joint_enabled"):
                cause = sj.CAUSE_OPTION_OFF
            elif not self.recognition_ok:
                cause = sj.CAUSE_RECOGNITION_NOT_OK
            elif (
                getattr(self.shadow_joint, "status", None) == sj.STATUS_SKIPPED
                and getattr(self.shadow_joint, "reason", None) == sj.REASON_NO_EV_SPEC
            ):
                cause = sj.CAUSE_NO_EV_SPEC
            else:
                cause = None
            self.executed_import = sj.executed_import_check(
                outcome.plan,
                inputs.problem,
                effective_grid_import_limit_kw(options),
                self.shadow_joint,
                cause,
                ev_load_deducted_kw=self._ev_import_deduct_kw,
                cap_dropped="import_limit"
                in (getattr(outcome, "dropped_devices", None) or ()),
            )
        except Exception:  # a diagnostic never stops planning
            _LOGGER.debug("executed import check failed", exc_info=True)

    def _skipped_actual(
        self, coordinator: Any, now: datetime, skip_reason: str
    ) -> dict[str, Any]:
        """Measured charge for a skipped joint; the skip reason when unreadable."""
        return self._shadow_actual(coordinator, now) or {"unknown_reason": skip_reason}

    @staticmethod
    def _shadow_actual(coordinator: Any, now: datetime) -> dict[str, Any]:
        """Actual charge of the running run, else the last recorded session.

        Read-only, never raises.
        """
        try:
            sessions = [
                s
                for s in getattr(coordinator, "ev_sessions", None) or []
                if isinstance(getattr(s, "start", None), datetime)
            ]
            session = max(sessions, key=lambda s: s.start, default=None)
            open_run = None
            accessor = getattr(coordinator, "ev_open_run", None)
            if callable(accessor):
                try:
                    open_run = accessor()
                except Exception:  # fall back to the newest closed session
                    _LOGGER.debug("open EV run unreadable", exc_info=True)
            if isinstance(getattr(open_run, "start", None), datetime):
                session = open_run
            state = read_ev_state(coordinator.hass, ev_options(coordinator), now)
            history = getattr(coordinator, "price_history", None)
            kwh, cost, quarters, reason, basis = actual_session_charge_basis(
                session,
                getattr(state, "energy_kwh", None),
                getattr(state, "power_health", None),
                history if isinstance(history, Mapping) else None,
            )
            return {
                "kwh": kwh,
                "cost_eur": cost,
                "quarters": quarters,
                "unknown_reason": reason,
                "cost_basis": basis,
                **newest_session_power_profile(sessions),
            }
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("shadow actual charge failed", exc_info=True)
            return {}

    @staticmethod
    def _surplus_routing(
        coordinator: Any, now: datetime, plan: Any, problem: Any, spec: Any
    ) -> dict[str, Any]:
        """Shadow what-if routing of the surplus; memory only, never raises.

        Surplus per quarter is what the joint plan exports plus what it already
        gave the boiler and the car (the export without those loads).
        """
        try:
            intents = [
                i
                for i in plan.intents.values()
                if getattr(i, "kind", None) in ("boiler", "ev")
            ]
            surplus = [float(s.export_kwh) for s in plan.steps]
            for i in intents:
                for n, kw in enumerate(i.kw[: len(surplus)]):
                    surplus[n] += float(kw) * problem.step_h
            specs = {x.spec.name: x.spec for x in problem.loads}
            room = [0.0] * len(surplus)
            for i in intents:
                lspec = specs.get(i.name)
                if i.kind != "boiler" or lspec is None:
                    continue
                for n in range(len(room)):
                    ok = lspec.allowed is None or lspec.allowed[n]
                    room[n] += lspec.power_max_kw * problem.step_h if ok else 0.0
            options = ev_options(coordinator)
            connected = read_ev_state(coordinator.hass, options, now).connected is True
            try:
                amps = float(options.get("ev_min_current_a", DEFAULT_MIN_CURRENT_A))
            except (TypeError, ValueError):
                amps = DEFAULT_MIN_CURRENT_A
            routed = route_surplus(
                surplus,
                room,
                step_h=problem.step_h,
                car_connected=connected,
                ev_min_current_a=amps,
                ev_phases=ev_phase_count(options),
                ev_max_kw=getattr(spec, "power_max_kw", None),
            )
            if routed is None:
                return {}
            return {
                "surplus_routed_kwh": routed.routed_kwh,
                "surplus_export_after_kwh": routed.export_after_kwh,
            }
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("surplus routing failed", exc_info=True)
            return {}

    def _shadow_negative_price(
        self, coordinator: Any, now: datetime, plan: Any, problem: Any
    ) -> dict[str, Any]:
        """Negative bare / all-in quarter counters; diagnostics only, never raises."""
        try:
            first = _quarter_floor(now)
            market: dict[datetime, Any] = {}
            for start, bare, _imp, _exp in coordinator.priced_quarters():
                market[start] = bare
            bare = [
                market.get(first + timedelta(minutes=15 * t))
                for t in range(problem.steps)
            ]
            return sj.negative_price_counts(plan, problem, bare)
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("shadow negative price counters failed", exc_info=True)
            return {}

    @staticmethod
    def _shadow_phase_binding(plan: Any, problem: Any) -> dict[str, Any]:
        """Quarters with a binding phase row; diagnostics only, never raises."""
        try:
            return sj.phase_limit_binding(plan, problem)
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("shadow phase binding failed", exc_info=True)
            return {}

    @staticmethod
    def _shadow_peak_sum(
        plan: Any, problem: Any, limit: float | None
    ) -> dict[str, Any]:
        """Shadow peak of car + battery + house; diagnostics only, never raises."""
        try:
            return sj.peak_sum(plan, problem, limit)
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("shadow peak sum failed", exc_info=True)
            return {}

    @staticmethod
    def _shadow_stop(coordinator: Any, now: datetime, spec: Any) -> dict[str, Any]:
        """Charge stop time and the kWh it costs for the joint diagnostics."""
        try:
            options = ev_options(coordinator)
            stop = charge_stop_time(options)
            if stop is None:
                return {}
            return {
                "stop_time_local": stop.strftime("%H:%M"),
                "stop_shortfall_kwh": stop_shortfall_kwh(options, spec, now),
            }
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("shadow stop summary failed", exc_info=True)
            return {}

    @staticmethod
    def _shadow_comparison(plan: Any, problem: Any, spec: Any) -> dict[str, Any]:
        """Joint and side plan priced on one price series, horizon and step."""
        try:
            prices = tuple(problem.import_price)
            joint_kw = sj.joint_ev_kw(plan)
            side_kw = shadow_side_plan(spec, prices)
            n = min(len(prices), problem.steps, len(side_kw))
            if joint_kw is not None:
                n = min(n, len(joint_kw))
            step_h = problem.step_h
            return {
                "joint": price_plan_kw(
                    None if joint_kw is None else joint_kw[:n], prices[:n], step_h
                ),
                "side": price_plan_kw(side_kw[:n], prices[:n], step_h),
                "assumptions": sj.comparison_assumptions(
                    problem, getattr(spec, "efficiency", None)
                ),
            }
        except Exception:  # a diagnostic must never stop the planning run
            _LOGGER.debug("shadow comparison failed", exc_info=True)
            return {}

    @staticmethod
    def _shadow_value(problem: Any, shadow_plan: Any, live_plan: Any) -> Any:
        """Estimate block for a shadow/live pair of the same horizon; else ``None``.

        Pure arithmetic on the two plans; never raises and calls no service.
        """
        try:
            prices = tuple(problem.export_price)
            if live_plan is None or len(live_plan.steps) != len(prices):
                return None
            return shadow_value_estimate(
                shadow_objective_eur=shadow_plan.objective_eur,
                live_objective_eur=live_plan.objective_eur,
                shadow_end_soc_kwh=shadow_plan.end_soc_kwh,
                live_end_soc_kwh=live_plan.end_soc_kwh,
                export_prices=prices,
            )
        except Exception:  # an estimate must never stop the planning run
            return None

    def _share_keep_option(self, options: Mapping[str, Any]) -> None:
        """Hand the keep-charging option to the selector; never raises."""
        try:
            target = self.non_steerable_source
            if target is None:
                return
            raw = options.get(
                CONF_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
                DEFAULT_PLAN_CHARGE_KEEP_MIN_PRICE_ADVANTAGE,
            )
            value = float(raw) if not isinstance(raw, bool) else 0.0
            target.keep_min_price_advantage = (
                value if math.isfinite(value) and value > 0 else 0.0
            )
        except Exception:  # pragma: no cover - a bad option means off
            _LOGGER.debug("keep charging option unreadable", exc_info=True)

    def _share_plan_limits(self, problem: Any) -> None:
        """Hand the limits of this run's problem to the shadow count; never raises."""
        try:
            target = self.non_steerable_source
            if target is not None:
                capability = ActuatorCapability.from_specs(
                    problem.battery,
                    problem.inverter,
                    problem.max_export_kw,
                    extended_dispatch_open=self.extended_dispatch_open,
                    pv_switch_open=self.pv_switch_open,
                )
                target.capability = capability
                target.problem = problem
                target.plan_limits = capability.plan_limits()
        except Exception:  # pragma: no cover - measurement must not affect the run
            _LOGGER.debug("plan limits for the shadow count failed", exc_info=True)

    def _purchase_class_counts(self) -> dict[str, int] | None:
        counts = getattr(self.non_steerable_source, "purchase_class_counts", None)
        if counts is None:
            return None
        merged: dict[str, int] = {}
        for name, count in counts.items():
            key = canonical_reserve_reason(str(name))
            merged[key] = merged.get(key, 0) + int(count)
        return merged

    def _non_steerable_block(self) -> dict[str, Any] | None:
        stats = getattr(self.non_steerable_source, "non_steerable", None)
        return stats.as_dict() if stats is not None else None

    def _own_mode_far_row_guard_block(self) -> dict[str, Any]:
        guard = getattr(self.non_steerable_source, "last_own_mode_guard", None)
        return dict(guard) if guard else dict(_GUARD_IDLE)


SOURCE_LP = "lp"
#: Same intent the legacy publication uses for a grid charge.
LP_INTENT = "grid_charge"
LP_STALE_MINUTES = 30
#: ``PlannerOutcome.trigger`` of a plan restored from the stored snapshot.
RESTORED_TRIGGER = "restored"


def plan_snapshot_columns(
    plan: PlanResult, count: int
) -> tuple[list[float], list[float]]:
    """Per-quarter battery (charge - discharge) and grid (import - export) kWh."""
    steps = plan.steps[:count]
    return (
        [s.charge_ac_kwh - s.discharge_ac_kwh for s in steps],
        [s.import_kwh - s.export_kwh for s in steps],
    )


def _plan_from_snapshot(
    raw: Mapping[str, Any], now: datetime, soc_kwh: float
) -> PlanResult | None:
    """Rebuild the remaining quarters from ``now`` out of a valid snapshot.

    Step 0 is the quarter holding ``now``. The snapshot keeps only net battery
    and grid energy, so the part of a charge that is not covered by the grid
    import counts as PV. The SoC path starts at the measured ``soc_kwh`` and adds
    the net battery energy per quarter (no conversion losses), so the purchase
    class sees a real start SoC. The live guards apply as usual.
    """
    anchor = datetime.fromisoformat(raw["plan_anchor"])
    skip = max(0, int((now - anchor) / PLAN_SLOT))
    battery, grid = raw["battery_kwh"][skip:], raw["grid_kwh"][skip:]
    if not battery:
        return None
    zero = ObjectiveBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    steps = []
    soc = soc_kwh
    for i, (b, g) in enumerate(zip(battery, grid, strict=True)):
        soc = max(0.0, soc + b)
        charge, discharge = max(b, 0.0), max(-b, 0.0)
        imp, exp = max(g, 0.0), max(-g, 0.0)
        steps.append(
            StepPlan(
                step=i,
                import_kwh=imp,
                export_kwh=exp,
                charge_ac_kwh=charge,
                discharge_ac_kwh=discharge,
                pv_used_kwh=max(0.0, charge - imp),
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=soc,
                stored_energy_value_eur_kwh=0.0,
            )
        )
    return PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=zero,
        steps=tuple(steps),
        end_soc_kwh=soc,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )


def _lp_plan_id(window_start: datetime, intent: str = LP_INTENT) -> str:
    """Plan id of a window; the grid-charge digest input stays ``lp|<start>``."""
    key = f"lp|{window_start.isoformat()}"
    if intent != LP_INTENT:
        key = f"lp|{intent}|{window_start.isoformat()}"
    digest = hashlib.sha256(key.encode()).hexdigest()
    return digest[:16]


def lp_campaign_id(window_start: datetime, intent: str = LP_INTENT) -> str:
    """Return the deterministic campaign id of an LP charge campaign.

    Derived from the first steered quarter and the intent only, so a re-plan that
    keeps the steered window keeps the id and opens no second campaign.
    """
    digest = hashlib.sha256(
        f"lp-campaign|{intent}|{window_start.isoformat()}".encode()
    ).hexdigest()
    return digest[:16]


EV_UNLOAD_CLEAR_TIMEOUT_S = 5.0


async def async_clear_ev_limit_on_unload(coordinator: Any) -> None:
    """Best effort: clear the Easee limit the EMS last wrote; never raises.

    Reuses ``async_write_ev_limit`` with an off intent, so every gate (stage,
    enabled, active mode, owner, yield) still applies and no new service call
    site exists. Easee path only; the generic adapter path is left alone.
    """
    try:
        async with asyncio.timeout(EV_UNLOAD_CLEAR_TIMEOUT_S):
            runner = coordinator.ems_shadow
            state = runner.ev_write
            if state.last_written is None:
                return
            options = ev_options(coordinator)
            if choose_control(ev_capabilities(options)) != CONTROL_NONE:
                return
            owner_state = getattr(
                getattr(coordinator, "battery_owner", None), "state", None
            )
            now = datetime.now(UTC)
            before = (state.last_written, state.written_at)
            await async_write_ev_limit(
                coordinator.hass,
                EvIntent(False, 0.0, 0.0, now),
                options,
                control_mode=coordinator.control_mode,
                state=state,
                context_registry=coordinator.own_contexts,
                owner_state=owner_state if isinstance(owner_state, str) else None,
                read_limit=lambda: _read_ev_limit(coordinator),
                now=now,
                readback_none=_ev_readback_none(coordinator),
            )
            if before != (state.last_written, state.written_at):
                await runner._persist_ev_write(coordinator)
                await runner._persist_ev_plan(coordinator)
    except Exception:
        _LOGGER.debug("EV limit not cleared on unload", exc_info=True)


@dataclass(frozen=True)
class InputGuard:
    """What the live selector needs to judge the inputs of the last LP plan."""

    prices_updated_at: datetime | None = None
    pv_updated_at: datetime | None = None
    #: UTC starts of the quarters priced by the local forecast, not the supplier.
    modelled_starts: frozenset[datetime] = frozenset()
    #: UTC start and length of the price series the bridge plans on; the quarter
    #: of price ``i`` starts at ``prices_start + i * 15 min``. Unknown: ``None``/0.
    prices_start: datetime | None = None
    prices_count: int = 0


def input_guard(snapshot: BridgeSnapshot) -> InputGuard:
    """The guard for ``snapshot``; the quarter of price ``i`` starts at start + i."""
    start = snapshot.prices_start
    modelled = (
        frozenset(
            start + i * _STEP
            for i, low in enumerate(snapshot.price_low_confidence)
            if low
        )
        if start is not None
        else frozenset()
    )
    pv_stamp = snapshot.pv_updated_at
    if pv_stamp is None and snapshot.pv_forecast is not None:
        issued = snapshot.pv_forecast.issued_at
        pv_stamp = issued if issued.tzinfo is not None else None
    final = snapshot.import_prices is not None and snapshot.export_prices is not None
    series = snapshot.import_prices if final else snapshot.market_prices
    return InputGuard(
        snapshot.prices_updated_at,
        pv_stamp,
        modelled,
        start,
        len(series or ()),
    )


def prices_cover_horizon(guard: InputGuard, now: datetime) -> bool | None:
    """Whether priced quarters cover ``now`` and at least ``MIN_STEPS`` from it on.

    ``now`` is the selection time. ``None`` when the coverage is unknown.
    """
    if guard.prices_start is None or guard.prices_count <= 0:
        return None
    offset = (_quarter_floor(now) - guard.prices_start.astimezone(UTC)) // _STEP
    return offset >= 0 and guard.prices_count - offset >= MIN_STEPS


def stale_input_reason(guard: InputGuard | None, now: datetime) -> str | None:
    """``stale_prices`` / ``stale_pv_forecast`` when an input is too old, else ``None``.

    An unknown timestamp is not refused: only a known old one is. Prices are
    judged by coverage of the planned quarters when known; their fetch age is only
    a sanity cap (day-ahead data is fetched once or twice a day).
    """
    if guard is None:
        return None
    if prices_cover_horizon(guard, now) is False:
        return "stale_prices"
    for stamp, limit, reason in (
        (guard.prices_updated_at, EMS_MAX_PRICE_AGE_MINUTES, "stale_prices"),
        (guard.pv_updated_at, EMS_MAX_PV_FORECAST_AGE_MINUTES, "stale_pv_forecast"),
    ):
        if stamp is not None and now - stamp > timedelta(minutes=limit):
            return reason
    return None


def mark_modelled_rows(
    rows: Iterable[RowSpec],
    modelled_starts: frozenset[datetime],
    actions: Collection[str] = (ACTION_CHARGE,),
) -> tuple[tuple[RowSpec, ...], int]:
    """Mark executable rows of ``actions`` in modelled-price quarters as not executable.

    Returns the rows and how many were marked. The plan itself is untouched: the
    rows stay in the schedule, they only never become commands.
    """
    out: list[RowSpec] = []
    skipped = 0
    for r in rows:
        if r.action in actions and not r.not_executable and r.start in modelled_starts:
            r = replace(r, not_executable="modelled_price")
            skipped += 1
        out.append(r)
    return tuple(out), skipped


def _held_row(row: RowSpec, reason: str, discharging: bool = False) -> RowSpec:
    """``row`` carrying the hold ``reason``.

    A hold the executor cannot write is modelled as self-consumption in the
    rounded plan. ``discharging`` says whether the battery really discharges in
    that quarter (the floor does not hold it); the row then states the
    executable action ``self_consume`` (#3276) and keeps ``not_executable``,
    because the planned hold is genuinely not executed. When the floor already
    holds the battery the quarter is physically the hold the LP planned: the
    row is ``hold`` with the cause in ``hold_reason`` only, so it does not count
    as not executable (#2738, #3276). The cause is always in ``hold_reason``.
    """
    if reason != HOLD_NOT_EXECUTABLE:
        return replace(row, not_executable=reason)
    if discharging or row.action not in (ACTION_HOLD, ACTION_SELF_CONSUME):
        return replace(row, not_executable=reason, hold_reason=reason)
    return replace(row, action=ACTION_HOLD, not_executable=None, hold_reason=reason)


def _rows_from(now: datetime, rows: Iterable[RowSpec]) -> tuple[RowSpec, ...]:
    """Drop the rows that already ended, so a reused plan keeps a stable window."""
    return tuple(r for r in rows if r.end > now)


def _has_reason(target: Mapping[str, Any]) -> bool:
    """A grid-charge target is published only with a canonical reason."""
    if target.get("intent") != LP_INTENT:
        return True
    return target.get("reason") in RESERVE_REASONS


#: Re-solves that pin no-command quarters to the natural self-consumption.
_NATURAL_MAX_RESOLVES = 2
_NATURAL_SOLVE_LIMIT_S = 10.0
_NATURAL_TOL_KWH = 1e-5


def _natural_floor_kwh(problem: Any, step: int) -> float:
    """SoC floor (kWh) of a step: the LP/writer floor, or the emergency floor above it.

    Never ``effective_min_soc_percent``: ``problem.battery.min_soc_frac`` is the
    floor the bridge feeds from the write floor, and the per-step emergency floor
    (capped at the ceiling) is the one the LP enforces on top of it.
    """
    b = problem.battery
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    frac = problem.emergency_floor_frac
    if frac is None:
        return lo
    return max(lo, min(max(float(frac[step]), 0.0) * b.capacity_kwh, hi))


def _empty_purchase_counts() -> dict[str, int]:
    """Zeroed per-class counters (diagnostics only)."""
    return {str(c): 0 for c in PurchaseClass}


def lp_target(
    rows: Iterable[RowSpec],
    now: datetime,
    reserve_floor_kwh: float,
    start_soc_kwh: float | None = None,
) -> dict[str, Any] | None:
    """Return a published-target dict from the executable charge rows, or ``None``.

    The dict has the shape ``execution.parse_target`` reads, so the unchanged
    admission path and safety layers see it like any legacy target. Rows that are
    not executable stay in the schedule marked as such and never become commands.
    It carries ``purchase_class``; a ``precautionary_blocked`` target is ``None``.
    """
    return lp_target_classified(rows, now, reserve_floor_kwh, start_soc_kwh)[0]


def _shortfall(floor_kwh: float, soc_kwh: float, capacity_kwh: float | None) -> float:
    """Reserve shortfall; with a capacity, a gap inside the tolerance is 0."""
    if capacity_kwh is None:
        return max(0.0, floor_kwh - soc_kwh)
    return reserve_shortfall_kwh(floor_kwh, soc_kwh, capacity_kwh)


def _leading_run(executable: list[RowSpec], rows: Iterable[RowSpec]) -> list[RowSpec]:
    """Return the executable rows up to the first gap in the planned timeline.

    A gap is a stretch with no row at all. Rows of another action between two
    executable rows are no gap: they stay in the schedule, marked as such. Rows
    after the first gap are left for a later planning cycle.
    """
    end_by_start = {r.start: r.end for r in rows}
    run = executable[:1]
    for row in executable[1:]:
        cursor = run[-1].end
        while cursor < row.start and cursor in end_by_start:
            cursor = end_by_start[cursor]
        if cursor != row.start:
            break
        run.append(row)
    return run


def export_campaign_min(raw: Any) -> float:
    """Clean ``export_campaign_min_kwh``: finite and above 0, else 0 (off)."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) and value > 0 else 0.0


def _first_run_reaching(
    executable: list[RowSpec], min_kwh: float
) -> list[RowSpec] | None:
    """First run of rows adjacent in time whose battery kWh reaches ``min_kwh``."""
    runs: list[list[RowSpec]] = []
    for row in sorted(executable, key=lambda r: r.start):
        if runs and runs[-1][-1].end == row.start:
            runs[-1].append(row)
        else:
            runs.append([row])
    return next((r for r in runs if sum(x.battery_kwh for x in r) >= min_kwh), None)


def lp_target_classified(
    rows: Iterable[RowSpec],
    now: datetime,
    reserve_floor_kwh: float,
    start_soc_kwh: float | None = None,
    *,
    klass: str | None = None,
    trade_market: PurchaseMarket | None = None,
    capacity_kwh: float | None = None,
) -> tuple[dict[str, Any] | None, PurchaseClass | None]:
    """``lp_target`` plus the purchase class (``None`` when there is no charge row).

    A charge row whose frozen decision refused it (no financial or recovery
    reason) is not part of the target; if every row is refused the class is
    ``precautionary_buy_blocked`` and nothing is published.

    Rows marked ``recovery`` and the other (trade) rows never share a target.
    ``klass`` picks one side: ``"recovery"`` (always ``reserve_recovery_buy``,
    cut to the shortfall) or ``"trade"`` (judged against ``trade_market``'s
    break-even, never as recovery). Without ``klass`` the recovery side is
    returned when there is one, else the trade side; rows without any mark keep
    the legacy single-target rule.
    """
    rows = tuple(rows)
    charging = [r for r in rows if r.action == ACTION_CHARGE and not r.not_executable]
    executable = [r for r in charging if not (r.decision and r.decision.refusal)]
    marked = any(r.recovery for r in executable)
    if marked:
        if klass is None:
            klass = "recovery"
        executable = [r for r in executable if r.recovery == (klass == "recovery")]
        charging = [r for r in charging if r.recovery == (klass == "recovery")]
    if not executable:
        return (None, PurchaseClass.PRECAUTIONARY_BLOCKED) if charging else (None, None)
    # The window ends at the first gap; the purchase is classified on that run.
    executable = _leading_run(executable, rows)
    energy = sum(r.battery_kwh for r in executable)
    trading = any(
        r.grid_export_target_kwh > 0 or r.grid_export_caused_kwh > 0 for r in executable
    )
    if marked and klass == "recovery":
        shortfall = (
            _shortfall(reserve_floor_kwh, start_soc_kwh, capacity_kwh)
            if start_soc_kwh is not None and math.isfinite(start_soc_kwh)
            else energy
        )
        verdict = recovery_verdict(energy, shortfall)
        purchase_class, kept_kwh = verdict.purchase_class, verdict.kept_kwh
    elif marked:
        purchase_class, kept_kwh = classify_purchase(
            None, reserve_floor_kwh, energy, trade_market, trading=trading
        )
    else:
        purchase_class, kept_kwh = classify_purchase(
            start_soc_kwh,
            reserve_floor_kwh,
            energy,
            trading=trading,
            capacity_kwh=capacity_kwh,
        )
    if purchase_class is PurchaseClass.PRECAUTIONARY_BLOCKED:
        return None, purchase_class
    start, end = executable[0].start, executable[-1].end
    schedule = [
        r.as_dict() for r in rows_for_intent(rows, LP_INTENT) if start <= r.start < end
    ]
    hours = (end - start).total_seconds() / 3600.0
    first = executable[0]
    target = {
        "plan_id": _lp_plan_id(start),
        "campaign_id": lp_campaign_id(start),
        "campaign_end": end.isoformat(),
        "intent": LP_INTENT,
        "purpose": LP_INTENT,
        "compelled_kwh": None,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "issued_at": now.isoformat(),
        "stale_after": (now + timedelta(minutes=LP_STALE_MINUTES)).isoformat(),
        "battery_target_kwh": round(kept_kwh, 3),
        "grid_target_kwh": None,
        "battery_target_basis": "battery_ac_charge_energy",
        "grid_target_basis": "net_meter_import_energy",
        "desired_grid_kw": round(first.desired_grid_kw, 3),
        "average_power_kw": round(energy / hours, 3) if hours > 0 else 0.0,
        "first_power_kw": round(first.battery_kwh / 0.25, 3),
        "reserve_floor_kwh": max(0.0, reserve_floor_kwh),
        "charge_source": "grid",
        "quarter_schedule": schedule,
        "plan_source": SOURCE_LP,
        "purchase_class": str(purchase_class),
        "reason": str(purchase_class),
    }
    return target, purchase_class


def lp_export_target(
    rows: Iterable[RowSpec],
    now: datetime,
    reserve_floor_kwh: float,
    modelled_starts: frozenset[datetime] = frozenset(),
    *,
    min_campaign_kwh: float = 0.0,
) -> dict[str, Any] | None:
    """Return a ``net_export`` published-target dict from the export rows, or ``None``.

    Mirrors ``lp_target``: only executable export rows count, and export rows in
    modelled-price quarters are not steered. ``grid_target_kwh`` is the meter
    export energy (battery - house + PV, limited by the AC limit),
    ``battery_target_kwh`` the battery AC discharge energy (the ceiling); the
    ``*_basis`` keys name both. The live selector
    calls it in every planning cycle next to ``lp_target``; an LP export quarter
    with an actual price becomes a published ``net_export`` target.

    ``min_campaign_kwh`` (battery AC kWh, option ``export_campaign_min_kwh``):
    0 keeps the leading run. Above 0 the executable rows are split into runs
    adjacent in time (a row of another action ends a run) and the first run
    that reaches the minimum is published; none gives ``None``.
    """
    rows, _ = mark_modelled_rows(rows, modelled_starts, (ACTION_EXPORT,))
    executable = [r for r in rows if r.action == ACTION_EXPORT and not r.not_executable]
    if not executable:
        return None
    if min_campaign_kwh > 0:
        run = _first_run_reaching(executable, min_campaign_kwh)
        if run is None:
            return None
        executable = run
    else:
        executable = _leading_run(executable, rows)
    intent = EXECUTION_INTENT_NET_EXPORT
    start, end = executable[0].start, executable[-1].end
    schedule = [
        r.as_dict() for r in rows_for_intent(rows, intent) if start <= r.start < end
    ]
    energy = sum(r.battery_kwh for r in executable)
    hours = (end - start).total_seconds() / 3600.0
    first = executable[0]
    return {
        "plan_id": _lp_plan_id(start, intent),
        "campaign_id": lp_campaign_id(start, intent),
        "campaign_end": end.isoformat(),
        "intent": intent,
        "purpose": intent,
        "compelled_kwh": None,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "issued_at": now.isoformat(),
        "stale_after": (now + timedelta(minutes=LP_STALE_MINUTES)).isoformat(),
        "battery_target_kwh": round(energy, 3),
        "grid_target_kwh": round(sum(r.grid_export_target_kwh for r in executable), 3),
        "battery_target_basis": "battery_ac_discharge_energy",
        "grid_target_basis": "net_meter_export_energy",
        "desired_grid_kw": round(first.desired_grid_kw, 3),
        "average_power_kw": round(energy / hours, 3) if hours > 0 else 0.0,
        "first_power_kw": round(first.battery_kwh / 0.25, 3),
        "reserve_floor_kwh": max(0.0, reserve_floor_kwh),
        "charge_source": None,
        "quarter_schedule": schedule,
        "plan_source": SOURCE_LP,
    }


#: ``row_class`` values of ``export_row_trace`` (one set for code, diagnostics, tests).
ROW_CLASS_ABSENT = "absent"
ROW_CLASS_MODELLED_PRICE = "modelled_price"
ROW_CLASS_LEADING_RUN = "leading_run"
ROW_CLASS_NOT_EXECUTABLE = "not_executable"
ROW_CLASS_NONE = "none"
EXPORT_ROW_CLASSES: Final = (
    ROW_CLASS_ABSENT,
    ROW_CLASS_MODELLED_PRICE,
    ROW_CLASS_LEADING_RUN,
    ROW_CLASS_NOT_EXECUTABLE,
    ROW_CLASS_NONE,
)


def export_row_trace(
    rows: Iterable[RowSpec],
    now: datetime,
    modelled_starts: frozenset[datetime] = frozenset(),
    commanded_battery_kw: float | None = None,
) -> dict[str, Any]:
    """Classify the running quarter's row as ``lp_export_target`` sees it.

    Shadow only: reads, never mutates, feeds nothing but diagnostics. The caller
    uses it when the plan step of the running quarter exports. ``row_class``:
    ``absent`` (no row), ``modelled_price`` (marked), ``leading_run`` (executable
    export row cut by ``_leading_run``), ``not_executable`` (another reason, see
    ``hold_reason``) or ``none`` (published as an executable export row).
    """
    rows = tuple(rows)
    rows, _ = mark_modelled_rows(rows, modelled_starts, (ACTION_EXPORT,))
    row = next((r for r in rows if r.start <= now < r.end), None)
    record: dict[str, Any] = {
        "row_class": ROW_CLASS_ABSENT,
        "not_executable": None,
        "hold_reason": None,
        "quarter_decision": None,
        "commanded_battery_kw": commanded_battery_kw,
        "quarter_start": _quarter_floor(now).isoformat(),
    }
    if row is None:
        return record
    decision = row.decision
    record["not_executable"] = row.not_executable
    record["hold_reason"] = row.hold_reason or (
        decision.hold_reason if decision is not None else None
    )
    record["quarter_decision"] = decision.reason if decision is not None else None
    record["quarter_start"] = row.start.isoformat()
    if row.not_executable == "modelled_price":
        record["row_class"] = ROW_CLASS_MODELLED_PRICE
    elif row.not_executable or row.action != ACTION_EXPORT:
        record["row_class"] = ROW_CLASS_NOT_EXECUTABLE
    else:
        executable = [
            r for r in rows if r.action == ACTION_EXPORT and not r.not_executable
        ]
        in_run = row in _leading_run(executable, rows)
        record["row_class"] = ROW_CLASS_NONE if in_run else ROW_CLASS_LEADING_RUN
    return record


#: Healthy cycles of LP steering before a fallback repair issue is deleted.
NOTICE_CLEAR_CYCLES = 3
#: Consecutive ``lp_recovering`` or ``lp_missing`` cycles (one shared count)
#: before the repair issue is raised. A normal cold start reports ``lp_missing``
#: first and needs ``RECOVERY_CYCLES`` (3) cycles; only a stall is news.
RECOVERY_STALL_CYCLES = 10
_STALL_REASONS = frozenset({"lp_recovering", "lp_missing"})
SOURCE_OWN = "alphaess_own"


class FallbackNotices:
    """Pure bookkeeping for the fallback repair issues (data in, data out).

    ``update`` returns the reasons to raise and the reasons to delete. A reason is
    raised once however many cycles it lasts and all are deleted after the LP has
    steered for ``NOTICE_CLEAR_CYCLES`` consecutive cycles.

    When the own-mode reason changes while another reason is raised, the old
    notice is replaced by the new one so one state shows one notice. The change
    is held for one cycle: a different reason must be seen on two consecutive
    cycles before it replaces the raised one, so two reasons that alternate
    every cycle keep the first notice and never clear and re-raise.
    """

    def __init__(self) -> None:
        self.raised: set[str] = set()
        self._lp_cycles = 0
        #: A reason seen for the first cycle that differs from the raised one.
        self._pending: str | None = None
        #: Consecutive own-mode cycles whose reason is ``lp_recovering`` or
        #: ``lp_missing`` (shared count).
        self._stall_cycles = 0

    def update(
        self,
        own_mode: bool,
        reason: str | None,
        lp_steering: bool,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        create: tuple[str, ...] = ()
        delete: tuple[str, ...] = ()
        if own_mode and reason == LP_GATE_PENDING:
            # The gate resolves itself once the reserve is ready and a stuck gate
            # is bounded by the chain's recovery deadline (``recovery_timeout``,
            # raised below as any other reason). Its cycles therefore neither
            # count towards the stall nor raise a notice: the stall counter stays
            # a backstop for ``lp_recovering`` and ``lp_missing`` only.
            self._stall_cycles = 0
            self._lp_cycles = 0
            self._pending = None
            return create, delete
        stalling = own_mode and reason in _STALL_REASONS
        if stalling:
            self._stall_cycles += 1
        else:
            self._stall_cycles = 0
        if (
            stalling
            and self._stall_cycles < RECOVERY_STALL_CYCLES
            and reason not in self.raised
        ):
            # Expected cold-start recovery or missing plan: raised only on a stall.
            self._lp_cycles = 0
            self._pending = None
        elif own_mode and reason:
            self._lp_cycles = 0
            if reason in self.raised:
                self._pending = None
            elif not self.raised or self._pending == reason:
                delete = tuple(sorted(self.raised))
                self.raised = {reason}
                self._pending = None
                create = (reason,)
            else:
                self._pending = reason
        else:
            self._pending = None
            if lp_steering:
                self._lp_cycles += 1
                if self._lp_cycles >= NOTICE_CLEAR_CYCLES and self.raised:
                    delete = tuple(sorted(self.raised))
                    self.raised.clear()
            else:
                self._lp_cycles = 0
        return create, delete


def _live_steering(coordinator: Any) -> str:
    """Who steers the battery now, from the live selector (never raises)."""
    live = getattr(coordinator, "ems_live", None)
    if getattr(live, "own_mode_active", False) is not True:
        return STEERING_LP
    reason = str(getattr(live, "reason", None))
    if reason in _RECOVERY_GATE_REASONS:
        return STEERING_RECOVERY_GATE
    return STEERING_OWN_MODE


def _reserve_held_now(coordinator: Any) -> bool | None:
    """Fresh read-back verdict of the managed reserve (``reserve_holds_soc``)."""
    read_soc = getattr(coordinator, "read_soc_percent", None)
    soc = read_soc() if callable(read_soc) else None
    if soc is not None:
        soc = float(soc)
        if not math.isfinite(soc):
            soc = None
    return reserve_holds_soc(getattr(coordinator, "backup_reserve", None), soc)


def _plan_exports(plan: Any, anchor: datetime, now: datetime) -> bool:
    """Does the plan step covering ``now`` export to the grid? Never raises."""
    try:
        index = int((now - anchor) / timedelta(minutes=15))
        return float(plan.steps[index].export_kwh) > 1e-9
    except Exception:
        return False


def _commanded_kw(plan: Any, anchor: datetime, now: datetime) -> float | None:
    """Battery AC power (kW, charge positive) of the plan step covering ``now``."""
    try:
        index = int((now - anchor) / timedelta(minutes=15))
        step = plan.steps[index]
        return (step.charge_ac_kwh - step.discharge_ac_kwh) * 4.0
    except Exception:
        return None


_GUARD_IDLE: dict[str, Any] = {
    "engaged": False,
    "reason": None,
    "nearest_blocked_offset_quarters": None,
    "status": "idle",
}


def own_mode_far_row_guard(
    rows: Iterable[RowSpec], now: datetime, engaged: bool, reason: str | None
) -> dict[str, Any]:
    """Diagnostic only: was own mode engaged for a blocked row far ahead?

    ``nearest_blocked_offset_quarters`` is the offset (0 = current quarter) of
    the nearest blocked modelled-price charge or export row. ``status``:
    ``idle`` (no such row), ``violated`` (engaged for ``modelled_prices_only``
    while every blocked row is two or more quarters ahead), else ``ok``.
    """
    current = _quarter_floor(now)
    offsets = [
        max(0, int((r.start - current) / timedelta(minutes=15)))
        for r in rows
        if r.not_executable == "modelled_price"
        and r.action in (ACTION_CHARGE, ACTION_EXPORT)
        and r.end > now
    ]
    nearest = min(offsets) if offsets else None
    if nearest is None:
        status = "idle"
    elif engaged and reason == "modelled_prices_only" and nearest >= 2:
        status = "violated"
    else:
        status = "ok"
    return {
        "engaged": engaged,
        "reason": reason if engaged else None,
        "nearest_blocked_offset_quarters": nearest,
        "status": status,
    }


def _row_at(rows: Iterable[RowSpec], now: datetime) -> tuple[str | None, Any]:
    """Return ``(action, start)`` of the row covering ``now``, else ``(None, None)``."""
    for row in rows:
        if row.start <= now < row.end:
            return row.action, row.start
    return None, None


def _blocked_modelled_row_near(rows: Iterable[RowSpec], now: datetime) -> bool:
    """A blocked modelled-price charge or export row in this or the next quarter.

    Rows further ahead never decide the selector mode: the unpriced day behind
    the rollover is full of them and must not turn the LP off.
    """
    horizon = _quarter_floor(now) + 2 * _QUARTER
    return any(
        r.not_executable == "modelled_price"
        and r.action in (ACTION_CHARGE, ACTION_EXPORT)
        and r.end > now
        and r.start < horizon
        for r in rows
    )


def _row_reason_at(rows: Iterable[RowSpec], now: datetime) -> str | None:
    """Decision reason of the row covering ``now``, else ``None``."""
    for row in rows:
        if row.start <= now < row.end and row.decision is not None:
            return row.decision.reason
    return None


def _executed_kw(rows: Iterable[RowSpec], now: datetime) -> float | None:
    """Battery power (kW, unsigned) the decision of the quarter at ``now`` executes.

    Read from the frozen quarter decision, not the raw LP step: a step that is
    not executable (below the minimum delivery, a refused or blocked charge, a
    hold below the reserve) executes ``0.0`` whatever the LP power was. ``None``
    when no row with a decision covers ``now``.
    """
    for row in rows:
        if row.start <= now < row.end and row.decision is not None:
            return row.decision.power_kw
    return None


def _first_charge_start_soc(
    plan: Any,
    rows: Iterable[RowSpec],
    anchor: datetime,
    measured_soc_kwh: float | None = None,
) -> float | None:
    """Start SoC (kWh) of the first executable charge row, ``None`` if unknown.

    ``StepPlan.soc_kwh`` is the SoC at the end of the step, so the start of step
    ``i`` is the previous step's value. For the very first step the start is
    the end SoC less the AC energy charged: an underestimate (conversion losses),
    which can only enlarge the shortfall and so never blocks a needed buy.
    ``measured_soc_kwh`` is the SoC before the LP clamped it into its window; for
    the very first step it replaces the derived start when it is lower, so a pack
    below the minimum keeps its real shortfall.
    """
    try:
        first = next(
            r for r in rows if r.action == ACTION_CHARGE and not r.not_executable
        )
        index = int((first.start - anchor) / timedelta(minutes=15))
        if index < 0:
            return None
        step = plan.steps[index]
        if index > 0:
            return float(plan.steps[index - 1].soc_kwh)
        derived = float(step.soc_kwh - step.charge_ac_kwh + step.discharge_ac_kwh)
        if measured_soc_kwh is not None and math.isfinite(measured_soc_kwh):
            return min(derived, float(measured_soc_kwh))
        return derived
    except Exception:
        return None


def _write_floor_pct_of(coordinator: Any) -> float | None:
    """The plan's write floor (percent), never the policy floor; None if unknown."""
    try:
        plan = (getattr(coordinator, "data", None) or {}).get("battery_plan")
        floor = float(plan.reserve.write_floor_percent)
        return floor if math.isfinite(floor) else None
    except Exception:
        return None


def _grid_p1_net_of(coordinator: Any, slot_start: datetime) -> float | None:
    """The accepted P1 net kWh of a closed quarter; None when unknown.

    Never raises: a coordinator without the lookup (or whose lookup fails)
    gives None, so the history row is still written (never 0).
    """
    try:
        lookup = getattr(coordinator, "grid_p1_net_for", None)
        return lookup(slot_start) if callable(lookup) else None
    except Exception:
        return None


def _hold_active_of(coordinator: Any) -> bool | None:
    """True while the backup reserve writer holds a raised level; None if unknown."""
    try:
        writer = coordinator.backup_reserve
        return writer.financial_raised_level is not None
    except Exception:
        return None


def _hold_executable_of(coordinator: Any, now: datetime) -> bool:
    """The coordinator's executable-hold flag; False when it cannot say."""
    check = getattr(coordinator, "hold_executable", None)
    if not callable(check):
        return False
    try:
        return check(now) is True
    except Exception:
        return False


class LiveSelector:
    """Chooses between the LP's targets and the native mode, never sends anything.

    Only data goes in and out: the result is fed by the coordinator to the same
    publication and admission path the legacy plan uses.
    """

    def __init__(self) -> None:
        self.chain = FallbackChain()
        self.source: str = SOURCE_OWN
        self.reason: str | None = None
        #: The chain's own choice (``lp`` or ``alphaess_own``) of the last
        #: ``select``. Read by the insight snapshot.
        self.chosen: str = SOURCE_OWN
        #: ``chosen`` as of the last logged (or first stored) ``select``.
        self._logged_choice: str | None = None
        #: Read-only for the publish site: True while the chosen strategy is
        #: ``alphaess_own``, when no new plan or target may be admitted.
        self.own_mode_active: bool = False
        #: Set while the last ``select`` refused on unconfirmed tariffs, with the
        #: names (reason codes, no amounts) of the missing items.
        self.blocked_reason: str | None = None
        self.blocked_missing: tuple[str, ...] = ()
        #: Charge rows of the last ``select`` left out of the steered target
        #: because their quarter is priced by the local forecast.
        self.skipped_modelled_quarters: int = 0
        #: Curtail rows of the last selected plan: quarter start -> the export
        #: value (EUR/kWh) and the PV surplus (kW) the LP curtails there. Empty
        #: whenever the plan is not the LP's. Read by the PV-switch step only.
        self.curtail_rows: dict[datetime, tuple[float, float]] = {}
        #: Hysteresis state of the near-full charge-row suppression (P-2531).
        self.near_full_suppressed: bool = False
        #: Shadow of an export limit (evidence only, nothing is written): the
        #: current verdict and the counters of the current day.
        self.export_limit_shadow = ExportLimitShadowTally()
        #: One frozen decision per quarter of the last selected plan.
        self.quarter_decisions: tuple[QuarterDecision, ...] = ()
        #: Grid-charge targets of the last ``select`` withheld as a tiny
        #: precautionary buy with the reserve already met.
        self.precautionary_blocked_count: int = 0
        #: Grid-charge selections of the last ``select`` by purchase class.
        self.purchase_class_counts: dict[str, int] = _empty_purchase_counts()
        #: Battery power (kW, charge positive) of the LP step of the last
        #: ``select``; ``None`` unless the LP was chosen. Diagnostics only.
        self.commanded_battery_kw: float | None = None
        #: Shadow record of the running quarter's export row (``export_row_trace``),
        #: set when the plan step exports; ``None`` otherwise. Diagnostics only.
        self.export_row_trace: dict[str, Any] | None = None
        #: Battery power (kW, unsigned) the frozen decision of the quarter
        #: covering ``now`` executes: ``0.0`` when that quarter executes nothing
        #: (a hold, or a step below the minimum delivery); ``None`` when no
        #: decision covers ``now``. Read by the floor-hold decision.
        self.executed_step_kw: float | None = None
        #: Action and start of the plan row covering ``now`` (``None`` when no
        #: row covers it). Read by the explicit-hold execution.
        self.current_row_action: str | None = None
        self.current_row_start: datetime | None = None
        #: Value (EUR) of keeping the energy when that row is a plain hold.
        self.current_row_hold_value_eur: float | None = None
        #: Decision reason of that row (``None`` without a decision).
        self.current_row_reason: str | None = None
        #: Last ``ok`` outcome with its solve time, reused on idle cycles.
        self._last_ok: tuple[PlannerOutcome, datetime] | None = None
        #: Shadow count of the non-steerable quarters of the last LP plan.
        self.non_steerable: NonSteerableStats | None = None
        #: Diagnostic record of ``own_mode_far_row_guard`` (no steering effect).
        self.last_own_mode_guard: dict[str, Any] | None = None
        #: Limits for ``check_plan`` in the shadow count; ``None`` skips it.
        self.plan_limits: PlanLimits | None = None
        #: Control-path limits and the problem of the last solve; both ``None``
        #: until the shadow runner shares them (then no rounding happens).
        self.capability: ActuatorCapability | None = None
        self.problem: Any = None
        #: (raw plan, rounded plan, reasons by step) of the last fresh solve.
        self._held: (
            tuple[PlanResult, PlanResult, dict[int, str], float, bool] | None
        ) = None
        #: Quarter starts that grid-charged in the previous fresh plan (the
        #: hysteresis input of the charge-campaign minimum).
        self._prev_charge_starts: frozenset[datetime] = frozenset()
        #: Grid-charge kWh per quarter start of the previous fresh plan (shadow
        #: input of ``flap_watch``; never read by the plan).
        self._prev_charge_kwh: dict[datetime, float] = {}
        #: Price advantage (EUR/kWh) below which a quarter that charged in the
        #: previous plan keeps its charge; 0.0 (default) is off. Set by the runner.
        self.keep_min_price_advantage: float = 0.0
        #: Count of swaps applied by that option (diagnostics only).
        self.kept_charge_quarters: int = 0
        #: Shadow record of charge quarters that hopped to a cheaper quarter.
        self.planner_flaps: list[dict[str, Any]] = []
        #: Re-solves of the last fresh plan that pinned no-command quarters to
        #: the inverter's natural self-consumption (a count only).
        self.natural_replans: int = 0
        #: Restart gate: pending until the four guards passed once after a
        #: start. ``gate`` is the diagnostics-visible result of the last
        #: evaluation. Not armed (False) outside production wiring.
        self.gate_pending: bool = False
        self.gate: FirstActionGate | None = None
        self.marker_honoured: bool = False
        #: Stored plan snapshot and its marker keys, used until a fresh solve.
        self._restored: tuple[dict[str, Any], tuple[Any, Any, Any]] | None = None
        #: Where the start state came from: ``cold``, ``marker`` or ``plan``.
        self.restart_source: str = "cold"
        #: A restart marker existed at arming but was not valid (expired or
        #: its keys changed); False when there was none at all.
        self.marker_present: bool = False
        #: Why the marker was not honoured (``absent``, ``options_hash_mismatch``,
        #: ``profile_mismatch``, ``expired``, ``malformed``); None when honoured
        #: or when the caller gave no reason.
        self.marker_invalid_reason: str | None = None
        #: When the gate was armed (the gap start when no recovery is open).
        self.armed_at: datetime | None = None

    def restore_plan(self, raw: Any, keys: tuple[Any, Any, Any]) -> None:
        """Keep a snapshot that passed ``plan_snapshot_valid`` for the first rounds."""
        self._restored = (dict(raw), keys)
        self.restart_source = "plan"

    def restored_plan_age_minutes(self, now: datetime) -> int | None:
        """Whole minutes since the held restored plan was last solved; never raises."""
        try:
            if self._restored is None:
                return None
            stamp = datetime.fromisoformat(self._restored[0]["last_ok_at"])
            return max(0, int((now - stamp).total_seconds() // 60))
        except Exception:
            return None

    def restored_outcome(
        self,
        outcome: PlannerOutcome | None,
        now: datetime,
        measured_soc_kwh: float | None = None,
    ) -> PlannerOutcome | None:
        """The outcome to select from: the restored plan while no solve exists.

        Used only while no fresh solve holds a plan: the planner gave nothing, was
        idle, or its fresh solve failed (timeout, infeasible, error). The
        first fresh ok solve ends the restored plan for good; an
        expired or invalid snapshot is dropped and the outcome returned as is.
        Without a measured SoC the plan is not offered (its SoC path starts
        there) but kept for a later round. Never raises.
        """
        try:
            if self._restored is None:
                return outcome
            status = getattr(outcome, "status", None)
            if status == "ok":
                self._restored = None
                return outcome
            if outcome is not None and self._last_ok is not None:
                return outcome
            raw, keys = self._restored
            max_age = timedelta(minutes=LP_STALE_MINUTES)
            if not plan_snapshot_valid(raw, now, *keys, max_age):
                self._restored = None
                return outcome
            if measured_soc_kwh is None or not plan_snapshot_valid(
                raw, now, *keys, max_age, measured_soc_kwh
            ):
                return outcome
            plan = _plan_from_snapshot(raw, now, float(measured_soc_kwh))
            if plan is None:
                self._restored = None
                return outcome
            return PlannerOutcome(
                plan=plan, status="ok", solve_ms=0.0, trigger=RESTORED_TRIGGER
            )
        except Exception:
            _LOGGER.debug("restored plan unusable", exc_info=True)
            self._restored = None
            return outcome

    def fresh_solve(self) -> tuple[PlannerOutcome, datetime] | None:
        """The last fresh (not restored) ok solve and when it was made."""
        if self._last_ok is None:
            return None
        return self._last_ok

    @property
    def recovery_cause(self) -> Any:
        """The chain's open-recovery cause (``None`` when no recovery is open)."""
        return self.chain.cause

    def arm_restart(
        self,
        marker_valid: bool,
        recovery: tuple[datetime, int] | None = None,
        marker_present: bool = False,
        restored_streak: int = 0,
        marker_invalid_reason: str | None = None,
    ) -> None:
        """Arm the first-action gate; no valid marker means a cold start.

        ``recovery`` is a restored (start, reloads) of a recovery that was
        already open: the new chain keeps the start and counts this reload.
        """
        started, reloads = (None, 0) if recovery is None else recovery
        self.chain = FallbackChain(
            resumed=marker_valid,
            cycle_minutes=PLAN_CYCLE_MINUTES,
            recovery_started_at=started,
            reloads=0 if started is None else reloads + 1,
            restored_streak=restored_streak,
        )
        self.marker_honoured = marker_valid
        self.restart_source = "marker" if marker_valid else "cold"
        self.marker_present = marker_present
        self.marker_invalid_reason = None if marker_valid else marker_invalid_reason
        self.armed_at = dt_util.utcnow()
        self.gate_pending = True
        self.gate = None

    def steering_gap(self, now: datetime) -> dict[str, Any]:
        """Start, length and cause of a steering gap after a restart; never raises.

        The start is the chain's recovery start (persisted in the recovery
        record, so it survives repeated restarts) or, without an open
        recovery, the arming time. All three are ``None`` without a gap.
        """
        empty: dict[str, Any] = {
            "started_at": None,
            "duration_minutes": None,
            "cause": None,
        }
        try:
            chain = self.chain
            started = chain.recovery_started_at
            if started is None and self.gate_pending:
                started = self.armed_at
            if started is None:
                return empty
            streak = int(chain.ok_streak)
            cause_state = chain.cause
            failure = None if cause_state is None else cause_state.last_failure
            cause: str | None = None
            if self.gate_pending and self.gate is not None and not self.gate.passed:
                guards = self.gate.as_dict()
                name = next(
                    (k for k in _GATE_GUARD_ORDER if not guards.get(k)),
                    _GATE_GUARD_ORDER[-1],
                )
                cause = f"gate_guard_{name}"
            elif streak < RECOVERY_CYCLES and failure is not None and streak == 0:
                cause = f"lp_failure_{failure}"
            elif (
                streak < RECOVERY_CYCLES
                and self.restart_source == "cold"
                and streak == 0
            ):
                cause = (
                    "marker_expired" if self.marker_present else "cold_start_no_marker"
                )
            elif streak < RECOVERY_CYCLES:
                cause = f"ok_streak_below_{RECOVERY_CYCLES}"
            if cause is None:
                return empty
            minutes = max(0, int((now - started).total_seconds() // 60))
            return {
                "started_at": started.isoformat(),
                "duration_minutes": minutes,
                "cause": cause,
            }
        except Exception:
            return empty

    def discard_plan(self) -> None:
        """Forget the held plan so the next ``select`` starts from a fresh solve."""
        self._last_ok = None
        self._held = None
        self.natural_replans = 0
        self._prev_charge_starts = frozenset()
        self._prev_charge_kwh = {}
        self.commanded_battery_kw = None
        self.export_row_trace = None
        self.executed_step_kw = None
        self.current_row_action = None
        self.current_row_start = None
        self.current_row_hold_value_eur = None
        self.current_row_reason = None

    def _curtail_rows_of(
        self, plan: PlanResult, rows: tuple[RowSpec, ...]
    ) -> dict[datetime, tuple[float, float]]:
        """The LP's own curtail rows with their export value and PV surplus."""
        problem = self.problem
        out: dict[datetime, tuple[float, float]] = {}
        if problem is None:
            return out
        for step, row in zip(plan.steps, rows, strict=True):
            if not row.pv_off or step.step >= len(problem.export_price):
                continue
            out[row.start] = (
                float(problem.export_price[step.step]),
                step.curtailed_kwh / STEP_H,
            )
        return out

    def _record_export_limit_shadow(
        self, plan: PlanResult, rows: tuple[RowSpec, ...]
    ) -> None:
        """Evaluate the export-limit shadow for the current quarter. Never raises.

        Reads the problem's export price and PV surplus; the battery cannot
        absorb when the step ends at its maximum SoC. Records evidence only.
        """
        problem = self.problem
        if problem is None or not plan.steps or not rows:
            return
        try:
            step = plan.steps[0]
            t = step.step
            value = float(problem.export_price[t])
            surplus_kwh = max(
                0.0, float(problem.pv_kwh[t]) - float(problem.load_kwh[t])
            )
            decision = export_limit_decision(
                value, surplus_kwh / STEP_H, "soc_max" not in step.binding
            )
            self.export_limit_shadow.record(
                rows[0].start, decision, surplus_kwh, -value * surplus_kwh
            )
        except Exception:  # pragma: no cover - evidence must not affect steering
            _LOGGER.debug("export-limit shadow failed", exc_info=True)

    def _own_mode(self, reason: str) -> None:
        """Hand the battery to the native AlphaESS mode for this cycle."""
        self.own_mode_active = True
        self.curtail_rows = {}
        self.source, self.reason = SOURCE_OWN, reason
        self.chosen = SOURCE_OWN

    def _measure_non_steerable(
        self, plan: PlanResult, rows: tuple[RowSpec, ...], anchor: datetime
    ) -> None:
        """Measurement only: never raises, never changes plan, rows or targets."""
        try:
            self.non_steerable = count_non_steerable(
                plan, rows, self.plan_limits, anchor
            )
        except Exception:  # pragma: no cover - measurement must not affect steering
            _LOGGER.debug("non-steerable measurement failed", exc_info=True)

    def _purchase_markets(self, anchor: datetime) -> dict[datetime, PurchaseMarket]:
        """Prices and losses per quarter start, from this solve's own problem.

        Uses the LP's parameters (eta, wear, hurdle). The best later price is the
        highest import or export price of a later step. Empty without a problem
        (restored plan): the legacy SoC-only rule then applies. Never raises.
        """
        problem = self.problem
        if problem is None:
            return {}
        anchor = _quarter_floor(anchor)
        try:
            battery = problem.battery
            step_h = problem.step_h
            eta_c = battery.charge_segments(step_h)[0].eta_charge
            eta_d = battery.discharge_segments(step_h)[0].eta_discharge
            wear = float(battery.wear_eur_per_dc_kwh)
            hurdle = float(problem.hurdle_eur_kwh)
            later = [
                max(float(i), float(e))
                for i, e in zip(
                    problem.import_price, problem.export_price, strict=False
                )
            ]
            out: dict[datetime, PurchaseMarket] = {}
            best: float | None = None
            for k in range(len(later) - 1, -1, -1):
                out[anchor + k * _STEP] = PurchaseMarket(
                    float(problem.import_price[k]), best, eta_c, eta_d, wear, hurdle
                )
                best = later[k] if best is None else max(best, later[k])
            return out
        except Exception:  # pragma: no cover - falls back to the legacy rule
            _LOGGER.debug("purchase markets failed", exc_info=True)
            return {}

    def _charge_targets(
        self,
        rows: tuple[RowSpec, ...],
        now: datetime,
        reserve_floor_kwh: float,
        start_soc: float | None,
        anchor: datetime | None,
    ) -> list[tuple[dict[str, Any] | None, PurchaseClass | None]]:
        """One ``(target, class)`` per class: recovery first, then trade.

        Without a recovery row there is a single entry (the legacy shape). A side
        with no charge row is left out.
        """
        if not any(r.recovery for r in rows):
            pair = lp_target_classified(
                rows,
                now,
                reserve_floor_kwh,
                start_soc,
                capacity_kwh=self._capacity_kwh(),
            )
            return [] if pair[1] is None else [pair]
        markets = self._purchase_markets(anchor) if anchor is not None else {}
        first_trade = next(
            (
                r
                for r in rows
                if r.action == ACTION_CHARGE and not r.not_executable and not r.recovery
            ),
            None,
        )
        out = []
        for klass in ("recovery", "trade"):
            pair = lp_target_classified(
                rows,
                now,
                reserve_floor_kwh,
                start_soc,
                klass=klass,
                capacity_kwh=self._capacity_kwh(),
                trade_market=None
                if first_trade is None
                else markets.get(first_trade.start),
            )
            if pair[1] is not None:
                out.append(pair)
        return out

    @staticmethod
    def _gate_purchase_block(
        rows: tuple[RowSpec, ...],
        now: datetime,
        charge_classes: list[PurchaseClass | None],
    ) -> dict[str, Any] | None:
        """First refused charge row of a blocked side that starts near ``now``.

        Only the restart gate uses this: a refused row beyond the window
        (``RESTART_GATE_PURCHASE_WINDOW_QUARTERS``) does not hold it. The rows
        themselves stay refused and counted.
        """
        horizon = now + RESTART_GATE_PURCHASE_WINDOW_QUARTERS * timedelta(
            minutes=QUARTER_MINUTES
        )
        charging = [
            r for r in rows if r.action == ACTION_CHARGE and not r.not_executable
        ]
        if any(r.recovery for r in rows):
            sides = [
                [r for r in charging if r.recovery == recovery]
                for recovery in (True, False)
            ]
            sides = [side for side in sides if side]
        else:
            sides = [charging] if charging else []
        for side, charge_class in zip(sides, charge_classes, strict=False):
            if charge_class is not PurchaseClass.PRECAUTIONARY_BLOCKED:
                continue
            near = next((r for r in side if r.start < horizon), None)
            if near is not None:
                return {
                    "start": near.start.isoformat(),
                    "kwh": round(near.battery_kwh, 3),
                    "class": str(charge_class),
                }
        return None

    def _hold_value_at(
        self, plan: Any, anchor: datetime, now: datetime
    ) -> float | None:
        """Hold value of the plan step covering ``now``; ``None`` when unknown."""
        if self.problem is None:
            return None
        try:
            k = int((now - anchor) / timedelta(minutes=15))
            return hold_value_eur(self.problem, plan, k)
        except Exception:
            _LOGGER.debug("hold value failed", exc_info=True)
            return None

    def _capacity_kwh(self) -> float | None:
        """Battery capacity of the current problem (for the shortfall tolerance)."""
        problem = self.problem
        if problem is None:
            return None
        cap = getattr(getattr(problem, "battery", None), "capacity_kwh", None)
        return float(cap) if cap is not None and math.isfinite(cap) else None

    def _hold_rounded(
        self,
        outcome: PlannerOutcome,
        plan: PlanResult,
        anchor: datetime | None = None,
        recovery_kwh: float = 0.0,
        allow_grid_charging: bool = True,
        hold_executable: bool = False,
    ) -> tuple[PlanResult, dict[int, str]]:
        """The plan with sub-minimum quarters rounded to hold, and the reasons.

        Rounded once per fresh solve against that solve's problem; an idle
        cycle reuses it. Without capability or problem the plan is unchanged.
        Charge runs below ``MIN_CHARGE_CAMPAIGN_KWH`` are held too, with
        hysteresis for runs that already charged in the previous fresh plan
        (matched by quarter start, so it needs ``anchor``). ``recovery_kwh`` is
        the reserve shortfall: recovery charges are exempt from the minimums.
        The memo is keyed on the plan, the shortfall (to 0.01 kWh) and
        ``hold_executable``: with it a plain hold is kept at 0 kW (the executor
        writes the explicit hold); without it the quarter is modelled as
        self-consumption and carries ``HOLD_NOT_EXECUTABLE`` in the reasons.
        Quarters that carry no battery command are then planned as the
        inverter's natural self-consumption (``_natural_plan``).
        """
        recovery_kwh = (
            round(max(0.0, recovery_kwh), 2) if math.isfinite(recovery_kwh) else 0.0
        )
        if (
            self._held is not None
            and self._held[0] is plan
            and self._held[3] == recovery_kwh
            and self._held[4] == hold_executable
        ):
            return self._held[1], self._held[2]
        if (
            outcome.status != "ok"
            or outcome.trigger == RESTORED_TRIGGER
            or self.capability is None
            or self.problem is None
        ):
            return plan, {}
        previous = (
            {
                st.step
                for st in plan.steps
                if anchor + st.step * _STEP in self._prev_charge_starts
            }
            if anchor is not None
            else set()
        )
        rounded, reasons = round_to_hold(
            plan,
            self.capability,
            self.problem,
            min_campaign_kwh=MIN_CHARGE_CAMPAIGN_KWH,
            hysteresis_kwh=CHARGE_CAMPAIGN_HYSTERESIS_KWH,
            previous_charging=previous,
            recovery_kwh=recovery_kwh,
        )
        held_steps = rounded
        rounded, reasons = self._natural_plan(
            rounded,
            reasons,
            anchor,
            previous,
            recovery_kwh,
            allow_grid_charging,
            hold_executable,
        )
        if not hold_executable:
            reasons = self._mark_unexecutable_holds(held_steps, reasons, anchor)
        if anchor is not None:
            rounded = self._keep_charging(rounded, anchor, hold_executable)
            self._watch_flaps(rounded, anchor)
            self._prev_charge_starts = frozenset(
                anchor + st.step * _STEP
                for st in rounded.steps
                if st.charge_ac_kwh - st.pv_used_kwh > 1e-6
            )
        self._held = (plan, rounded, reasons, recovery_kwh, hold_executable)
        return rounded, reasons

    def _keep_charging(
        self, rounded: PlanResult, anchor: datetime, hold_executable: bool
    ) -> PlanResult:
        """Keep a quarter that charged before when moving it gains too little.

        Only with ``plan_charge_keep_min_price_advantage`` above 0 (default off:
        the plan comes back as it is). Any failure keeps the plan unchanged.
        """
        threshold = self.keep_min_price_advantage
        problem, capability = self.problem, self.capability
        if not threshold > 0 or problem is None or capability is None:
            return rounded
        try:
            bat = problem.battery
            h = float(problem.step_h)
            if bat.charge_ceiling_bands:
                return rounded  # the SoC-dependent ceiling is not re-checked here
            segments = bat.charge_segments(h)

            def stored(ac_kwh: float) -> float:
                left, dc = ac_kwh, 0.0
                for seg in segments:
                    take = min(left, seg.max_ac_kwh)
                    dc += take * seg.eta_charge
                    left -= take
                return dc if left <= 1e-9 else math.nan

            price = {
                anchor + i * _STEP: float(p) for i, p in enumerate(problem.import_price)
            }
            max_import = getattr(problem, "max_import_kw", None)
            lim = KeepLimits(
                step_h=h,
                max_charge_kwh=min(bat.max_charge_kw, capability.max_power_kw) * h,
                min_charge_kwh=capability.min_command_kw * h,
                soc_max_kwh=bat.capacity_kwh * bat.max_soc_frac,
                floor_kwh=lambda i: _natural_floor_kwh(problem, i),
                stored_kwh=stored,
                max_import_kwh=None if max_import is None else float(max_import) * h,
                deficit_steps=frozenset(
                    st.step
                    for st in rounded.steps
                    if not hold_executable
                    and float(problem.load_kwh[st.step])
                    > float(problem.pv_kwh[st.step])
                ),
            )
            steps, applied = apply_keep_charging(
                rounded.steps,
                anchor,
                _STEP,
                self._prev_charge_kwh,
                price,
                threshold,
                lim,
            )
            if not applied:
                return rounded
            self.kept_charge_quarters += len(applied)
            return replace(rounded, steps=steps)
        except Exception:  # the plan must never fail on this step
            _LOGGER.debug("keep charging quarter failed", exc_info=True)
            return rounded

    def _watch_flaps(self, rounded: PlanResult, anchor: datetime) -> None:
        """Shadow-record charge quarters that hopped to another quarter.

        Read-only: runs before ``_prev_charge_starts`` is replaced, touches no
        plan and swallows its own errors.
        """
        try:
            prices = getattr(self.problem, "import_price", None)
            current: dict[datetime, float] = {}
            price: dict[datetime, float] = {}
            for st in rounded.steps:
                start = anchor + st.step * _STEP
                current[start] = max(0.0, st.charge_ac_kwh - st.pv_used_kwh)
                if prices is not None and 0 <= st.step < len(prices):
                    price[start] = float(prices[st.step])
            found = detect_flaps(self._prev_charge_kwh, current, price, anchor)
            if found:
                self.planner_flaps = merge_flaps(self.planner_flaps, found)
            self._prev_charge_kwh = {
                s: k for s, k in current.items() if k > CHARGE_TOL_KWH
            }
        except Exception:  # a shadow record must never break the plan
            _LOGGER.debug("planner flap watch failed", exc_info=True)

    def _mark_unexecutable_holds(
        self, plan: PlanResult, reasons: dict[int, str], anchor: datetime | None
    ) -> dict[int, str]:
        """Add ``HOLD_NOT_EXECUTABLE`` to plain hold quarters with a house deficit.

        ``plan`` is the plan before the natural re-solve: the quarters the LP
        meant to hold, which the re-solve then models as self-consumption.
        """
        problem = self.problem
        if problem is None:
            return reasons
        start = anchor if anchor is not None else datetime(2000, 1, 1, tzinfo=UTC)
        out = dict(reasons)
        for s in plan.steps:
            if (
                s.step not in out
                and is_plain_hold(s, start)
                and float(problem.load_kwh[s.step]) > float(problem.pv_kwh[s.step])
            ):
                out[s.step] = HOLD_NOT_EXECUTABLE
        return out

    def _natural_bounds(
        self,
        plan: PlanResult,
        start: datetime,
        allow_grid_charging: bool,
        hold_executable: bool = False,
    ) -> dict[int, StepFlowBounds]:
        """Pins for no-command quarters whose flows differ from the natural ones."""
        problem = self.problem
        b = problem.battery
        ceiling = b.capacity_kwh * b.max_soc_frac
        charge_seg = b.charge_segments(problem.step_h)
        discharge_seg = b.discharge_segments(problem.step_h)
        # The running SoC follows the inverter: natural flows in a no-command
        # quarter, the plan's own DC change in a commanded one.
        soc = float(problem.soc0_kwh)
        plan_soc = soc
        pins: dict[int, StepFlowBounds] = {}
        differs: list[int] = []
        for s in plan.steps:
            if (
                hold_executable
                and is_plain_hold(s, start)
                and soc > _natural_floor_kwh(problem, s.step) + _NATURAL_TOL_KWH
            ):
                # The executor writes this hold (mode 2, power 0): the battery
                # stays at 0 kW and the grid covers the load.
                pins[s.step] = StepFlowBounds(
                    charge_ac_kwh=(0.0, 0.0), discharge_ac_kwh=(0.0, 0.0)
                )
                soc += s.soc_kwh - plan_soc
            elif step_has_no_battery_command(
                s, start, allow_grid_charging, hold_executable
            ):
                floor = _natural_floor_kwh(problem, s.step)
                nat = natural_quarter(
                    load_kwh=float(problem.load_kwh[s.step]),
                    pv_kwh=float(problem.pv_kwh[s.step]),
                    soc_kwh=soc,
                    floor_kwh=floor,
                    ceiling_kwh=ceiling,
                    standby_kw=b.standby_kw,
                    step_h=problem.step_h,
                    charge_segments=charge_seg,
                    discharge_segments=discharge_seg,
                )
                # At the floor the inverter keeps the SoC there, which the LP's
                # standby loss cannot do with pinned zero flows: the quarter
                # stays free (pinning it would be infeasible).
                at_floor = (
                    nat.charge_ac_kwh <= 0.0
                    and nat.discharge_ac_kwh <= 0.0
                    and nat.end_soc_kwh <= floor + _NATURAL_TOL_KWH
                )
                if not at_floor:
                    # A quarter that drains the battery to the floor leaves the
                    # LP no room for the standby loss of the later quarters
                    # (the inverter just stays at the floor): the discharge may
                    # fall short of the natural one by that loss at most.
                    drain = nat.discharge_ac_kwh > 0.0 and (
                        nat.end_soc_kwh <= floor + _NATURAL_TOL_KWH
                    )
                    slack = (
                        b.standby_kw * problem.step_h * (problem.steps - s.step)
                        if drain
                        else 0.0
                    )
                    pins[s.step] = StepFlowBounds(
                        charge_ac_kwh=(nat.charge_ac_kwh, nat.charge_ac_kwh),
                        discharge_ac_kwh=(
                            max(0.0, nat.discharge_ac_kwh - slack),
                            nat.discharge_ac_kwh,
                        ),
                    )
                    if abs(
                        s.charge_ac_kwh - nat.charge_ac_kwh
                    ) > _NATURAL_TOL_KWH or not (
                        nat.discharge_ac_kwh - slack - _NATURAL_TOL_KWH
                        <= s.discharge_ac_kwh
                        <= nat.discharge_ac_kwh + _NATURAL_TOL_KWH
                    ):
                        differs.append(s.step)
                soc = nat.end_soc_kwh
            else:
                soc += s.soc_kwh - plan_soc
            plan_soc = s.soc_kwh
        if not differs:
            return {}
        # Quarters before the first change keep their natural flows (their SoC
        # does not move), so the re-solve cannot drift them.
        first = differs[0]
        return {k: v for k, v in pins.items() if k < first or k in differs}

    def _natural_plan(
        self,
        rounded: PlanResult,
        reasons: dict[int, str],
        anchor: datetime | None,
        previous: set[int],
        recovery_kwh: float,
        allow_grid_charging: bool,
        hold_executable: bool = False,
    ) -> tuple[PlanResult, dict[int, str]]:
        """Re-solve with every no-command quarter pinned to its natural flows.

        At most ``_NATURAL_MAX_RESOLVES`` re-solves; the last feasible plan is
        kept when it does not settle. Any failure returns the plan unchanged.
        """
        capability = self.capability
        if capability is None or self.problem is None:
            return rounded, reasons
        start = anchor if anchor is not None else datetime(2000, 1, 1, tzinfo=UTC)
        plan, plan_reasons = rounded, reasons
        pinned: dict[int, StepFlowBounds] = {}
        try:
            for _ in range(_NATURAL_MAX_RESOLVES):
                new = self._natural_bounds(
                    plan, start, allow_grid_charging, hold_executable
                )
                if not new:
                    break
                pinned.update(new)
                raw = build_and_solve(
                    self.problem,
                    time_limit_s=_NATURAL_SOLVE_LIMIT_S,
                    step_bounds=pinned,
                )
                solved = to_plan(self.problem, raw)
                plan, plan_reasons = round_to_hold(
                    solved,
                    capability,
                    self.problem,
                    min_campaign_kwh=MIN_CHARGE_CAMPAIGN_KWH,
                    hysteresis_kwh=CHARGE_CAMPAIGN_HYSTERESIS_KWH,
                    previous_charging=previous,
                    recovery_kwh=recovery_kwh,
                    natural_steps=pinned,
                )
                self.natural_replans += 1
        except Exception:  # the plan must never fail on this step
            _LOGGER.debug("natural self-consumption re-solve failed", exc_info=True)
            return rounded, reasons
        # Standby loss never takes a no-command quarter below the floor (the
        # inverter keeps the SoC there): shift the path up where it would.
        shift = 0.0
        out_steps = []
        for s in plan.steps:
            soc = s.soc_kwh + shift
            binding = (*s.binding, "natural_hold") if s.step in pinned else s.binding
            floor = _natural_floor_kwh(self.problem, s.step)
            if soc < floor and step_has_no_battery_command(
                s, start, allow_grid_charging
            ):
                shift += floor - soc
                soc = floor
                if "soc_min" not in binding:
                    binding = (*binding, "soc_min")
            out_steps.append(replace(s, soc_kwh=soc, binding=binding))
        if plan is rounded and shift == 0.0:
            return rounded, reasons
        steps = tuple(out_steps)
        plan = replace(plan, steps=steps, end_soc_kwh=plan.end_soc_kwh + shift)
        merged = {k: v for k, v in reasons.items() if k in pinned}
        merged.update(plan_reasons)
        return plan, merged

    def _plan_source(
        self, outcome: PlannerOutcome | None, now: datetime
    ) -> tuple[PlannerOutcome | None, datetime]:
        """Return the outcome to plan from and the time its step 0 is anchored to."""
        status = getattr(outcome, "status", None)
        if status == "ok" and outcome is not None and outcome.plan is not None:
            if outcome.trigger != RESTORED_TRIGGER:
                self._last_ok = (outcome, now)
            return outcome, now
        if status == "idle" and self._last_ok is not None:
            stored, solved_at = self._last_ok
            if timedelta(0) <= now - solved_at <= timedelta(minutes=LP_STALE_MINUTES):
                return stored, solved_at
        self._last_ok = None
        return outcome, now

    def select(
        self,
        steering: object,
        outcome: PlannerOutcome | None,
        now: datetime,
        reserve_floor_kwh: float = 0.0,
        previous: Mapping[Any, dict[str, Any]] | None = None,
        revision: Any = None,
        allow_grid_charging: bool = True,
        guard: InputGuard | None = None,
        tariffs: TariffAssessment | None = None,
        measured_soc_kwh: float | None = None,
        reserve_ready: bool = True,
        hold_executable: bool = False,
        dwell_run_shift: bool = False,
        export_campaign_min_kwh: float = 0.0,
        suppress_charge_near_full: bool = False,
    ) -> tuple[dict[str, Any], ...]:
        """Run ``_select`` and log one INFO line when the chosen source changed."""
        try:
            return self._select(
                steering,
                outcome,
                now,
                reserve_floor_kwh,
                previous,
                revision,
                allow_grid_charging,
                guard,
                tariffs,
                measured_soc_kwh,
                reserve_ready,
                hold_executable,
                dwell_run_shift,
                export_campaign_min_kwh,
                suppress_charge_near_full,
            )
        finally:
            self._log_source_change()

    def _log_source_change(self) -> None:
        """Compare ``chosen`` with the previous call; never raises."""
        try:
            old, new = self._logged_choice, self.chosen
            self._logged_choice = new
            if old is not None and old != new:
                _LOGGER.info(
                    "EMS steering changed: %s -> %s (reason=%s, ok_streak=%s)",
                    old,
                    new,
                    self.reason,
                    self.chain.ok_streak,
                )
        except Exception:  # pragma: no cover - logging must not affect steering
            pass

    def _suppress_near_full(
        self, rows: tuple[RowSpec, ...], measured_soc_kwh: float | None
    ) -> tuple[RowSpec, ...]:
        """Apply the near-full suppression and keep its hysteresis state."""
        capacity = self._capacity_kwh()
        soc_pct = None
        if (
            capacity is not None
            and capacity > 0.0
            and measured_soc_kwh is not None
            and math.isfinite(measured_soc_kwh)
        ):
            soc_pct = measured_soc_kwh / capacity * 100.0
        rows, self.near_full_suppressed = suppress_charge_rows_near_full(
            rows, soc_pct, capacity, self.near_full_suppressed
        )
        return rows

    def _select(
        self,
        steering: object,
        outcome: PlannerOutcome | None,
        now: datetime,
        reserve_floor_kwh: float = 0.0,
        previous: Mapping[Any, dict[str, Any]] | None = None,
        revision: Any = None,
        allow_grid_charging: bool = True,
        guard: InputGuard | None = None,
        tariffs: TariffAssessment | None = None,
        measured_soc_kwh: float | None = None,
        reserve_ready: bool = True,
        hold_executable: bool = False,
        dwell_run_shift: bool = False,
        export_campaign_min_kwh: float = 0.0,
        suppress_charge_near_full: bool = False,
    ) -> tuple[dict[str, Any], ...]:
        """Return the targets to publish; none, in own mode, on any doubt.

        When the LP cannot steer, the native AlphaESS mode runs. ``tariffs`` is
        the runner's stored assessment, never recomputed here; ``None`` (no
        assessment yet) counts as unconfirmed and refuses every target.
        """
        self.source, self.reason, self.chosen = SOURCE_OWN, None, SOURCE_OWN
        self.blocked_reason = None
        self.blocked_missing = ()
        self.own_mode_active = False
        self.last_own_mode_guard = None
        self.skipped_modelled_quarters = 0
        self.quarter_decisions = ()
        self.precautionary_blocked_count = 0
        self.purchase_class_counts = _empty_purchase_counts()
        self.commanded_battery_kw = None
        self.export_row_trace = None
        self.executed_step_kw = None
        self.current_row_action = None
        self.current_row_start = None
        self.current_row_hold_value_eur = None
        self.current_row_reason = None
        try:
            mode = parse_steering(steering)
            if mode is Steering.EMS_LP:
                choice = self.chain.update(steering, outcome, now)
            else:
                # The chain's LP hysteresis is untouched outside ``ems_lp``.
                choice = choose(mode, None, RECOVERY_CYCLES)
            self.chosen = choice.source
            # A cold-restart recovery (``lp_recovering``) with the battery
            # below the reserve floor must refill in the first cycle: the LP
            # pipeline below runs and only reserve-recovery targets are
            # published. ``chosen`` stays own mode (the chain's verdict).
            recovery_only = (
                choice.source != SOURCE_LP
                and choice.reason == FallbackReason.LP_RECOVERING
                and measured_soc_kwh is not None
                and math.isfinite(measured_soc_kwh)
                and math.isfinite(reserve_floor_kwh)
                and reserve_floor_kwh > 0.0
                and measured_soc_kwh < reserve_floor_kwh
            )
            if choice.source != SOURCE_LP and not recovery_only:
                # Own mode: nothing new is admitted. A run in progress ends
                # through the existing executor and ownership logic.
                self._own_mode(str(choice.reason))
                return ()
            self.reason = str(choice.reason)
            outcome, anchor = self._plan_source(outcome, now)
            if outcome is None or outcome.plan is None:
                self._own_mode(str(FallbackReason.LP_MISSING))
                return ()
            stale = stale_input_reason(guard, now)
            blocked = tariffs is None or not tariffs.confirmed
            if self.gate_pending:
                # First-action gate: guards 1-3 are evaluated live, before any
                # target is published; guard 4 follows once the rows exist.
                self.gate = FirstActionGate(
                    reserve_floor=bool(reserve_ready),
                    tariff_confirmed=not blocked,
                    inputs_fresh=stale is None,
                )
            if stale is not None:
                self._own_mode(stale)
                return ()
            if self.gate_pending and not reserve_ready:
                self._own_mode(LP_GATE_PENDING)
                return ()
            if blocked:
                # Second, independent safeguard next to the LP block. Under the
                # block only a reserve-recovery grid charge may be published
                # (filtered below); no financial charge and no export target.
                self.blocked_reason = BLOCKED_UNCONFIRMED_TARIFFS
                self.blocked_missing = () if tariffs is None else tariffs.reasons
            simultaneous = simultaneous_battery_reason(outcome.plan)
            if simultaneous is not None:
                # Never execute a plan that charges and discharges at once.
                self._own_mode(simultaneous)
                return ()
            shortfall = (
                _shortfall(reserve_floor_kwh, measured_soc_kwh, self._capacity_kwh())
                if measured_soc_kwh is not None
                and math.isfinite(measured_soc_kwh)
                and math.isfinite(reserve_floor_kwh)
                else 0.0
            )
            rounded, held = self._hold_rounded(
                outcome,
                outcome.plan,
                anchor,
                shortfall,
                allow_grid_charging,
                hold_executable,
            )
            quarter_rows = plan_to_quarter_rows(
                rounded, anchor, allow_grid_charging, dwell_run_shift=dwell_run_shift
            )
            if suppress_charge_near_full:
                quarter_rows = self._suppress_near_full(quarter_rows, measured_soc_kwh)
            else:
                self.near_full_suppressed = False
            if held:
                quarter_rows = tuple(
                    _held_row(r, held[st.step], st.discharge_ac_kwh > _NATURAL_TOL_KWH)
                    if st.step in held
                    else r
                    for st, r in zip(rounded.steps, quarter_rows, strict=True)
                )
            rows, skipped = mark_modelled_rows(
                _rows_from(now, quarter_rows),
                guard.modelled_starts if guard is not None else frozenset(),
                (ACTION_CHARGE, ACTION_DISCHARGE, ACTION_EXPORT),
            )
            self.skipped_modelled_quarters = skipped
            self.curtail_rows = self._curtail_rows_of(rounded, quarter_rows)
            self._record_export_limit_shadow(rounded, quarter_rows)
            self._measure_non_steerable(outcome.plan, rows, anchor)
            start_soc = _first_charge_start_soc(
                outcome.plan, rows, anchor, measured_soc_kwh
            )
            if start_soc is not None and math.isfinite(start_soc):
                # Recovery rows (the earliest, up to the shortfall) never share a
                # target with trade rows.
                rows = mark_recovery_rows(
                    rows,
                    _shortfall(reserve_floor_kwh, start_soc, self._capacity_kwh()),
                )
            # One frozen decision per quarter; consumers still read the targets.
            first_charge = next(
                (r for r in rows if r.action == ACTION_CHARGE and not r.not_executable),
                None,
            )
            rows = attach_decisions(
                rows,
                floor_kwh=reserve_floor_kwh,
                soc_kwh=measured_soc_kwh,
                plan_id=None
                if first_charge is None
                else _lp_plan_id(first_charge.start),
                markets=(
                    self._purchase_markets(anchor)
                    if anchor is not None
                    and outcome.status == "ok"
                    and outcome.trigger != RESTORED_TRIGGER
                    else None
                ),
                capacity_kwh=self._capacity_kwh(),
            )
            self.quarter_decisions = tuple(r.decision for r in rows if r.decision)
            charge_pairs = self._charge_targets(
                rows, now, reserve_floor_kwh, start_soc, anchor
            )
            charge_classes = [c for _, c in charge_pairs]
            charge_targets = [t for t, _ in charge_pairs if t is not None]
            for charge_class in charge_classes:
                self.purchase_class_counts[str(charge_class)] += 1
                if charge_class is PurchaseClass.PRECAUTIONARY_BLOCKED:
                    self.precautionary_blocked_count += 1
            if self.gate_pending and self.gate is not None:
                block = self._gate_purchase_block(rows, now, charge_classes)
                self.gate = replace(
                    self.gate,
                    purchase_class_ok=block is None,
                    purchase_class_block=block,
                )
                if not self.gate.purchase_class_ok:
                    self._own_mode(LP_GATE_PENDING)
                    return ()
                if self.gate.passed:
                    self.gate_pending = False
            if blocked or recovery_only:
                # The class comes from SoC and floor only, never from the
                # target's ``purpose`` or ``compelled_kwh``. Export is not built.
                targets = [
                    t
                    for t, c in charge_pairs
                    if t is not None and c is PurchaseClass.RESERVE_RECOVERY
                ]
                if not targets:
                    self._own_mode(
                        BLOCKED_UNCONFIRMED_TARIFFS
                        if blocked
                        else str(FallbackReason.LP_RECOVERING)
                    )
                    return ()
            else:
                export_target = lp_export_target(
                    rows,
                    now,
                    reserve_floor_kwh,
                    guard.modelled_starts if guard is not None else frozenset(),
                    min_campaign_kwh=export_campaign_min_kwh,
                )
                targets = [t for t in (*charge_targets, export_target) if t is not None]
            targets = [t for t in targets if _has_reason(t)]
            engaged_modelled = not targets and _blocked_modelled_row_near(rows, now)
            self.last_own_mode_guard = own_mode_far_row_guard(
                rows, now, engaged_modelled, "modelled_prices_only"
            )
            if engaged_modelled:
                # Blocked modelled-price charge or export rows (a plan with only
                # blocked discharge rows stays on the LP without a target): no
                # LP target, the native AlphaESS mode takes over.
                self._own_mode("modelled_prices_only")
                return ()
            # The LP chose itself: a rest (no executable charge or export row)
            # publishes nothing and nothing else may charge against it.
            self.source = SOURCE_LP
            self.commanded_battery_kw = _commanded_kw(outcome.plan, anchor, now)
            self.export_row_trace = (
                export_row_trace(
                    rows,
                    now,
                    guard.modelled_starts if guard is not None else frozenset(),
                    self.commanded_battery_kw,
                )
                if _plan_exports(outcome.plan, anchor, now)
                else None
            )
            self.executed_step_kw = _executed_kw(rows, now)
            self.current_row_action, self.current_row_start = _row_at(rows, now)
            self.current_row_reason = _row_reason_at(rows, now)
            self.current_row_hold_value_eur = self._hold_value_at(rounded, anchor, now)
            if revision is not None:
                for target in targets:
                    target["revision"] = revision(
                        (previous or {}).get(target["plan_id"]), target
                    )
            return tuple(targets)
        except Exception:
            _LOGGER.debug("live selector failed; native mode runs", exc_info=True)
            self._own_mode("selector_error")
            return ()
