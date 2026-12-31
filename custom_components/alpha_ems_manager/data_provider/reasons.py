"""Reason codes for readings that carry no value. Constants only."""

from __future__ import annotations

from ..const import PROJECTION_REASON_NOT_REACHED, ROI_MIN_SAMPLE_DAYS

REASON_NO_FLOWS_YET = "no_flows_yet"
REASON_NOT_CONFIGURED = "not_configured"
REASON_NO_DEFERRABLE_DEVICE = "no_deferrable_device"
REASON_LEARNING_IN_PROGRESS = "learning_in_progress"
# Forecast-error trend and reliability sensors: why the trend holds no value.
REASON_NO_CHALLENGER_FORECAST = "no_challenger_forecast"
REASON_COMPARISON_DISABLED = "comparison_disabled"
REASON_NO_PV_FORECAST_ISSUED = "no_pv_forecast_issued"
REASON_NO_DAY_SCORED_YET = "no_day_scored_yet"
REASON_TOO_FEW_SAMPLES = "too_few_samples"
# Reliability only: a window holds enough samples but no bias, or the trend names
# no active load predictor.
REASON_TREND_BIAS_MISSING = "trend_bias_missing"
REASON_ACTIVE_PREDICTOR_MISSING = "active_predictor_missing"
REASON_PLAN_NOT_AVAILABLE = "plan_not_available"
REASON_NOT_PLANNED = "not_planned"
# EV configured but no car connected, so there is no EV plan. Equals
# ems.ev.plan_view.REASON_NOT_CONNECTED (pinned by a test).
REASON_NOT_CONNECTED = "not_connected"
# The EV charger delivers no usable data (plan view reason ``input_problem``):
# a fault, unlike ``not_connected``.
REASON_CHARGER_NO_DATA = "charger_no_data"
# EV runs in the shadow stage: the live plan holds no EV need, the shadow view does.
REASON_EV_SHADOW_ONLY = "ev_shadow_only"
REASON_LEARNED_REJECTED = "learned_rejected"
# Destination explanation: why the shadow joint result gives no destination. The first
# two equal ems.insight.shadow_joint.REASON_* (pure module, no import).
REASON_RECOGNITION_NOT_OK = "recognition_not_ok"
REASON_NO_EV_SPEC = "no_ev_spec"
REASON_SHADOW_JOINT_FAILED = "shadow_joint_failed"
REASON_SHADOW_JOINT_PENDING = "shadow_joint_pending"
REASON_DESTINATION_EXPLANATION_MISSING = "destination_explanation_missing"
# Boiler planning is on but the boiler cannot enter the plan (ems_runner states).
REASON_BOILER_INVALID_OPTIONS = "invalid_options"
REASON_BOILER_NO_TEMPERATURE_SIGNAL = "no_temperature_signal"
REASON_BOILER_LEGIONELLA_UNREACHABLE = "legionella_unreachable"
REASON_FIRST_DAY_IN_PROGRESS = "first_day_in_progress"
# Learned finalised days exist, but the net-return accumulator has not sealed one yet.
REASON_SEALING_PENDING = "sealing_pending"
# Same values as const.ROI_UNAVAILABLE_NO_INVESTMENT and
# ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT (pinned by test_returns.py); pure insight may not
# import const.
REASON_NO_INVESTMENT = "no_investment_configured"
REASON_NO_REALISED_BENEFIT = "no_realised_benefit"
# Option battery_investment_require_configured is on and the owner set no amount.
REASON_BATTERY_INVESTMENT_NOT_CONFIGURED = "battery_investment_not_configured"
# A device with a known investment but no registered realised-benefit source.
REASON_NO_REALISED_SOURCE = "no_realised_source"
# Same value as const.ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY.
REASON_INSUFFICIENT_HISTORY = "insufficient_history"
# Re-exported so pure insight code reads the payback sample threshold through this
# pure-allowed module instead of importing const.
MIN_SAMPLE_DAYS = ROI_MIN_SAMPLE_DAYS

REASON_OWN_PRICE_SOURCE_OFF = "own_price_source_off"
REASON_NO_SUPPLIER = "no_supplier"
REASON_SUPPLIER_UNRESOLVED = "supplier_unresolved"
REASON_SUPPLIER_UNCONFIRMED = "supplier_unconfirmed"
REASON_TARIFFS_UNCONFIRMED = "tariffs_unconfirmed"
REASON_NO_PRICE_DATA = "no_price_data"
REASON_NO_PRICE_FOR_CURRENT_QUARTER = "no_price_for_current_quarter"
REASON_NO_PERIOD_APPLIED = "no_period_applied"
REASON_NO_HEALTH_CHECK_YET = "no_health_check_yet"
REASON_NO_TARIFF_RULES = "no_tariff_rules"
REASON_PRICE_CALCULATION_FAILED = "price_calculation_failed"
REASON_NO_PLAN_YET = "no_plan_yet"
REASON_NO_PV = "no_pv"
REASON_OUTAGE_DISABLED = "outage_disabled"
REASON_NO_DECISION_YET = "no_decision_yet"
# A plan exists but never takes the pack to its floor; one literal with the projection.
REASON_NOT_REACHED_WITHIN_HORIZON = PROJECTION_REASON_NOT_REACHED
REASON_NO_RESERVE_PROJECTION = "no_reserve_projection"
REASON_NO_CHANGE_PLANNED = "no_change_planned"
REASON_NO_LEARNED_EFFICIENCY = "no_learned_efficiency"
REASON_NO_LEDGER_YET = "no_ledger_yet"
REASON_NO_DAY_DATA = "no_day_data"
REASON_NO_SOC_SOURCE = "no_soc_source"
# Same value as const.ROI_UNAVAILABLE_NO_HISTORY (this module stays import-free).
REASON_NO_FINALISED_DAYS = "no_finalised_days"
REASON_NO_USABLE_CAPACITY = "no_usable_capacity"
REASON_NO_SELF_CONSUMPTION_BASELINE = "no_self_consumption_baseline"
REASON_LEGACY_BASELINE_PENDING = "legacy_baseline_pending"
# Same value as ems.ev.expectation.REASON_PATTERN_UNRELIABLE (pure module, no import).
REASON_PATTERN_UNRELIABLE = "pattern_unreliable"
# Same value as ems.ev.expectation.REASON_FEW_SESSIONS: no car and < 3 stored sessions.
REASON_TOO_FEW_SESSIONS = "too_few_sessions"
# No finalised day holds airco energy, so there is no airco expectation.
REASON_NO_AIRCO_HISTORY = "no_airco_history"

REASON_CODES = frozenset(
    {
        REASON_OWN_PRICE_SOURCE_OFF,
        REASON_NO_SUPPLIER,
        REASON_SUPPLIER_UNRESOLVED,
        REASON_SUPPLIER_UNCONFIRMED,
        REASON_TARIFFS_UNCONFIRMED,
        REASON_NO_PRICE_DATA,
        REASON_NO_PRICE_FOR_CURRENT_QUARTER,
        REASON_NO_PERIOD_APPLIED,
        REASON_NO_HEALTH_CHECK_YET,
        REASON_NO_TARIFF_RULES,
        REASON_PRICE_CALCULATION_FAILED,
        REASON_NO_PLAN_YET,
        REASON_NO_PV,
        REASON_OUTAGE_DISABLED,
        REASON_NO_DECISION_YET,
        REASON_NOT_REACHED_WITHIN_HORIZON,
        REASON_NO_RESERVE_PROJECTION,
        REASON_NO_CHANGE_PLANNED,
        REASON_NO_LEARNED_EFFICIENCY,
        REASON_NO_LEDGER_YET,
        REASON_NO_DAY_DATA,
        REASON_NO_FINALISED_DAYS,
        REASON_NO_SOC_SOURCE,
        REASON_NO_USABLE_CAPACITY,
        REASON_NO_SELF_CONSUMPTION_BASELINE,
        REASON_LEGACY_BASELINE_PENDING,
        REASON_NO_FLOWS_YET,
        REASON_NOT_CONFIGURED,
        REASON_NO_DEFERRABLE_DEVICE,
        REASON_LEARNING_IN_PROGRESS,
        REASON_PLAN_NOT_AVAILABLE,
        REASON_NOT_PLANNED,
        REASON_NOT_CONNECTED,
        REASON_CHARGER_NO_DATA,
        REASON_EV_SHADOW_ONLY,
        REASON_RECOGNITION_NOT_OK,
        REASON_NO_EV_SPEC,
        REASON_SHADOW_JOINT_FAILED,
        REASON_SHADOW_JOINT_PENDING,
        REASON_DESTINATION_EXPLANATION_MISSING,
        REASON_BOILER_INVALID_OPTIONS,
        REASON_BOILER_NO_TEMPERATURE_SIGNAL,
        REASON_BOILER_LEGIONELLA_UNREACHABLE,
        REASON_LEARNED_REJECTED,
        REASON_PATTERN_UNRELIABLE,
        REASON_TOO_FEW_SESSIONS,
        REASON_NO_AIRCO_HISTORY,
        REASON_FIRST_DAY_IN_PROGRESS,
        REASON_SEALING_PENDING,
        REASON_NO_CHALLENGER_FORECAST,
        REASON_COMPARISON_DISABLED,
        REASON_NO_PV_FORECAST_ISSUED,
        REASON_NO_DAY_SCORED_YET,
        REASON_TOO_FEW_SAMPLES,
        REASON_TREND_BIAS_MISSING,
        REASON_ACTIVE_PREDICTOR_MISSING,
        REASON_NO_INVESTMENT,
        REASON_NO_REALISED_BENEFIT,
        REASON_NO_REALISED_SOURCE,
        REASON_BATTERY_INVESTMENT_NOT_CONFIGURED,
        REASON_INSUFFICIENT_HISTORY,
    }
)
