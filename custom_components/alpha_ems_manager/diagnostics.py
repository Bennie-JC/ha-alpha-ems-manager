"""Diagnostics for Alpha EMS Manager.

This is where everything that does *not* justify an entity goes: per-source
availability, normalised readings, sign conventions, coverage statistics, the
confidence derivation, the energy-balance residual, and the whole Phase-2
forecast-evidence layer beyond the two error figures that reached a sensor.

The payload carries no credentials, tokens or account data -- this integration
holds none, because it never talks to an external service. Nor does it dump the
full year of learned history; that would be megabytes of quarter buckets. Only
the summary a support conversation actually needs is included.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import time
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import AlphaEmsConfigEntry, storage_reader
from .alphaess_adapter import read_snapshot
from .alphaess_device import (
    SENSOR_BATTERY_TOTAL_CHARGE,
    SENSOR_BATTERY_TOTAL_DISCHARGE,
)
from .backup_reserve import (
    FINANCIAL_CHARGE_PROTECT_WRITES,
    FINANCIAL_HOLD_MIN_BENEFIT_EUR,
    FINANCIAL_MAX_WRITES_PER_DAY,
    FINANCIAL_RESTORE_RESERVED_WRITES,
    LIFETIME_FIELDS_EMPTY,
)
from .boiler_write import (
    boiler_control_status,
    read_setpoint_c,
    resolve_boiler_entity,
)
from .const import (
    BATTERY_MAX_SOC_PERCENT,
    BOILER_EXPORT_MAX_DAYS,
    BOILER_HEATUP_BANDS_KEY,
    BOILER_THERMAL_KEY,
    CALENDAR_AGEING_SHARE,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BOILER_DEVICE,
    CONF_BOILER_POWER_MAX_KW,
    CONF_EMERGENCY_KNMI_API_KEY,
    CONF_EMERGENCY_LATITUDE,
    CONF_EMERGENCY_LONGITUDE,
    CONF_EMERGENCY_POSTCODE,
    CONF_ENTSOE_TOKEN,
    CONF_EV_ENERGY_CORRECTION,
    CONF_EV_REQUIRE_EXIT_CHECKS,
    CONF_FRANK_ENTRY_ID,
    CONFIG_ENTRY_VERSION,
    CONTROL_MODE_ACTIVE,
    DECISION_DAY_MAX_BYTES,
    DECISION_DAY_MIN_RETENTION_DAYS,
    DECISION_DAY_RETENTION_DAYS,
    DEFAULT_BOILER_POWER_MAX_KW,
    EV_WRITE_TIME_TO_LIVE_MINUTES,
    FINANCE_DAY_RETENTION_DAYS,
    FORECAST_MATCHER_VERSION,
    FORECAST_MAX_SNAPSHOTS_PER_TARGET,
    FORECAST_METRIC_WINDOWS,
    FORECAST_MIN_INTERVALS_FOR_METRIC,
    FORECAST_MODEL_VERSION,
    FORECAST_RAW_RETENTION_DAYS,
    FORECAST_STORAGE_VERSION,
    FORECAST_SUMMARY_RETENTION_DAYS,
    LEARNING_JOURNAL_MAX_BYTES,
    LEARNING_JOURNAL_MAX_LINES,
    MAX_BATTERY_POWER_KW,
    MAX_DECISION_RECORDS_PUBLISHED,
    MAX_HISTORY_DAYS,
    MIN_DAY_COMPLETENESS,
    MIN_QUARTER_COVERAGE,
    PLANNING_BASIS_CONFIRMED,
    PLANNING_BASIS_CONFIRMED_QUARTERS_ONLY,
    PLANNING_BASIS_NONE_ARBITRAGE_BLOCKED,
    PRICE_MAPPING_VERSION,
    ROOM_STAGE_SHADOW,
    SHADOW_LOG_RETENTION_DAYS,
    SLOTS_PER_DAY,
    STORAGE_VERSION,
)
from .contract_comparison import build_comparison
from .coordinator import (
    AlphaEmsCoordinator,
    _hold_gate_choice,
    _holding_values,
)
from .dashboard.generator import config_hash
from .discharge_cutoff_read import read_discharge_cutoff_with_class
from .easee_write import (
    EV_LIMIT_TOLERANCE_A,
    EvWriteState,
    easee_contract_report,
)
from .ems.discovery.export import redacted_profile
from .ems.emergency_reserve.runtime import (
    emergency_enabled,
    emergency_reserve_diagnostics,
    physical_floor,
    resolve_normal_reserve,
    targets_from_options,
)
from .ems.energy.airco_expectation import day_quarter_starts, expected_airco_kwh
from .ems.ev.const import CONF_EV_GRID_IMPORT_LIMIT_KW
from .ems.ev.exit_checks import build_shadow_exit_checks
from .ems.ev.input_record import summarise as ev_input_summary
from .ems.ev.plan_compare import start_plan_summary
from .ems.ev.switch_over import build_switch_over
from .ems.execution.decision import QuarterDecision, effective_hold_label
from .ems.execution.decision import as_view as decision_view
from .ems.execution.hold_execution import hold_execution_view
from .ems.execution.room_block import RoomBlockState, block_reason
from .ems.execution.rooms import read_rooms
from .ems.execution.translate import DWELL_SMOOTHED, plan_to_quarter_rows
from .ems.execution.write_feasibility import hold_gate_benefit_choices
from .ems.forecast.backtest import build_days, run_backtest
from .ems.forecast.challenger import MIN_SCORED_STEPS, read_gate
from .ems.forecast.device_demand import MIN_DAYS
from .ems.forecast.device_demand_resolve import resolve_device_demand
from .ems.forecast.device_roles import (
    learned_base_subtract_roles,
    resolve_device_roles,
)
from .ems.forecast.efficiency_resolve import rejected_estimate
from .ems.forecast.error_trend import BiasCorrectionState
from .ems.forecast.load_components import (
    BOILER_NO_BOILER,
    BOILER_NO_FORECAST,
    BOILER_OK,
    COMPONENTS,
    FALLBACK_NONE,
    HEATING_TOO_FEW_DAYS,
    ComponentBias,
    error_by_driver,
    fit_heating,
)
from .ems.forecast.load_metric import (
    BASE_BASIS_TEXT,
    INCLUDING_FLEXIBLE_TEXT,
    base_basis_bias,
    build_gap_breakdown,
    build_load_forecast_metric,
    build_shadow_base_native,
    build_since_install,
    double_count_verdict,
    since_install_start,
)
from .ems.forecast.load_promotion import promotion_status
from .ems.forecast.pv_cloud_shadow import cloud_shadow_block
from .ems.forecast.pv_site_shadow import (
    day_part_kwh as site_day_part_kwh,
)
from .ems.forecast.pv_site_shadow import site_rows_block, site_split_verdict
from .ems.forecast.signature_roles import BaseDay
from .ems.forecast.state import LearnedState
from .ems.forecast.weather_obs import ObsBuffer, obs_summary
from .ems.insight import hold_gate_comparison as _hgc
from .ems.insight import hold_gate_comparison as hgc
from .ems.insight.achievable_power import CHARGE_POWER_MARGIN_FRACTION
from .ems.insight.advice import AdviceState
from .ems.insight.attribution_summary import day_summary, recurring_categories
from .ems.insight.battery_inventory_buckets import (
    VALUATION_INVENTORY_AVERAGE_COST,
    VALUATION_STORED_VALUE_RATE,
)
from .ems.insight.boiler_cost import BOILER_KINDS
from .ems.insight.boiler_exit_checks import build_boiler_shadow_exit_checks
from .ems.insight.capacity_trend import CapacityTrendState
from .ems.insight.climate_settlement import settle_room_window
from .ems.insight.correction_overlay import overlaid_days
from .ems.insight.counter_side import (
    SIDE_UNDETERMINED,
    SOURCE_COUNTERS,
    ac_round_trip,
    classify_counter_side,
)
from .ems.insight.daily_evaluation import read_record
from .ems.insight.day_history import AGGREGATE_BY
from .ems.insight.day_history import SCHEMA as FINANCE_DAY_SCHEMA
from .ems.insight.day_history import aggregate as aggregate_finance_days
from .ems.insight.day_history import decode_row as decode_finance_row
from .ems.insight.decision_row import SCHEMA as DECISION_ROW_SCHEMA
from .ems.insight.efficiency import efficiency_consistency
from .ems.insight.evidence_sections import ev_discharge_quarters
from .ems.insight.finance_gaps import (
    missing_finance_days,
    unfigured_finance_days,
)
from .ems.insight.findings import SECTION_FINDINGS, findings_counts
from .ems.insight.hold_settlement import SCHEMA as HOLD_SETTLEMENT_SCHEMA
from .ems.insight.meter_basis import _counter_delta as counter_delta
from .ems.insight.negative_prices import rolling_negative_prices
from .ems.insight.performance_windows import build_performance_windows, hold_counts
from .ems.insight.plan_execution import QuarterTrace, planned_vs_ceiling
from .ems.insight.plan_inputs import row_value
from .ems.insight.plan_residual import build as build_plan_residual
from .ems.insight.practice_evidence import (
    PRACTICE_RESTART_WINDOW_QUARTERS,
    _quarter_key,
    build_practice_evidence,
)
from .ems.insight.price_estimate_check import check_price_estimates
from .ems.insight.reconcile_summary import reconciliation_as_dict
from .ems.insight.recurring_faults import (
    charge_while_hold_quarters,
    execution_gap_code_counts,
    recurring_faults,
)
from .ems.insight.regret_attribution import SECTION_ATTRIBUTION
from .ems.insight.report import insight_report
from .ems.insight.reserve_raise import ReserveRaiseState
from .ems.insight.return_levels import (
    REALISED_SAVING_BASIS,
    return_levels,
    savings_reconciliation,
)
from .ems.insight.return_levels import (
    SCOPES as RETURN_LEVEL_SCOPES,
)
from .ems.insight.shadow_joint_report import shadow_joint_block
from .ems.insight.shadow_log import COMPONENT_CLIMATE, boiler_days, summarise
from .ems.insight.six_figures import six_figures
from .ems.insight.utilisation import rolling_utilisation
from .ems.insight.value_labels import LABEL_DERIVED, not_computed
from .ems.insight.wear_exposure import (
    calendar_ageing_report,
    cycles_per_year_estimate,
    evidence_breakdown,
    time_bound_report,
)
from .ems.optimizer.params import WEAR_UNIT, provenance_report
from .ems.optimizer.wear_derivation import (
    build_wear_derivation_chain,
    resolve_expected_life_cycles,
    warranty_terms,
)
from .ems.outage.publisher import numeric_ups_counts
from .ems.outage.report import export_summary
from .ems.prices.quarters import quarters_in_day
from .ems.tariffs.from_options import (
    config_rule_statuses,
    options_from_config,
    tax_at,
)
from .ems.tariffs.netting_period import resolve_period_start
from .ems.tariffs.rule_status import OVERRIDE
from .ems.tariffs.rules import CONFIRMED, DUTCH_RULES, netting_active_at
from .ems_bridge import (
    WEAR_APPLY_RAISE,
    baseline_battery_spec,
    cpy_unavailable_reason_for,
    entry_options,
    hurdle_report,
    resolve_coordinator_efficiency,
    resolved_wear_dc,
)
from .ems_evidence_store import (
    PLAN_INPUTS_MAX_BYTES_PER_DAY,
    PLAN_INPUTS_MAX_PER_DAY,
    PLAN_INPUTS_RETENTION_DAYS,
)
from .ems_history import base_quarter_kwh, flex_roles, role_quarter_means
from .ems_plan_view import advice_action, charge_ceiling_report, lp_series_rows
from .ems_price_service import RefreshStatus
from .ems_purchase_value_store import purchase_value_view
from .ems_runner import (
    LOAD_SOURCE_LEARNED,
    LOAD_SOURCE_LEGACY,
    LOAD_SOURCE_WEATHER,
    _day_mean_temps,
    _planner_power_limits,
    airco_planning_state,
    boiler_draw_profile_summary,
    boiler_legionella_due_in_horizon,
    boiler_legionella_report,
    boiler_planning_state,
    effective_boiler_power,
    ev_options,
    observed_outdoor_c,
)
from .ems_runtime.boiler_evidence import boiler_role_evidence
from .ems_runtime.dashboard_sync import dashboard_backup_store, dashboard_state
from .ems_runtime.finance_backfill import day_counter_pairs
from .ems_runtime.health_collect import summarize
from .ems_runtime.learned import (
    SCORE_KEY,
    TREND_DAY_KEY,
    _load_learner,
    addback_skipped_per_day,
    bias_evidence_block,
    flex_shadow_block,
    load_alignment_rejections,
    load_alignment_rows,
    restore_since_install,
)
from .ems_runtime.load_challenge import LoadScoreDay
from .ems_runtime.load_models import (
    learned_base_airco_shadow,
    load_days,
    role_gap_report,
    tolerant_shadow,
)
from .ems_runtime.missed import regime_of
from .ems_runtime.price_options import resolve_price_options
from .ems_runtime.registry_notice import (
    async_load_registry,
    effective_rules,
    profile_terms_excl_vat,
    registry_health,
    resolve_timeline,
)
from .ems_runtime.role_backfill_overlay import merge_overlay, overlay_diagnostics
from .forecast import REASON_NOT_BUILT, DayForecast
from .forecast_history import (
    LIFECYCLE_PENDING,
    LIFECYCLE_UNMATCHED,
    LIFECYCLE_UNRESOLVED,
    LIFECYCLE_VALIDATED,
    baseline_definition,
    lifecycle_from_summary,
    model_params_hash,
)
from .frank_source import FrankCapability, read_current_prices
from .frank_source import discover as discover_frank
from .log_capture import log_summary
from .metrics import compute_window, window_from_summaries
from .migration import MIGRATION_BACKUP_KEY
from .normalization import assess_flow_plausibility
from .option_suggestions import suggest_battery_capacity
from .plan import plan_as_dict
from .policy import DEFAULT_POLICY, SHIPPED_POLICIES
from .price_forecast import PriceForecast
from .pv_forecast import PvForecast, pv_error_metrics
from .pv_forecast import build_forecast as build_site_forecast
from .register_probe import (
    PROBE_INTERVAL_SECONDS,
    PROBE_REGISTERS,
    REASON_NO_SOURCE,
    STATUS_UNAVAILABLE,
)
from .sensor import (
    _lp_current_row,
    _ng_next_action_value,
    last_campaign_trade_fields,
)
from .solcast_source import SolcastFacts, read_forecast
from .solcast_source import discover as discover_solcast
from .steering_status import STEERING_TEXTS_KEY, status_report
from .storage import (
    BOILER_COMPONENT_KEYS,
    DayRecord,
    elapsed_quarters_for,
    expected_quarters_for,
    index_for_start_utc,
    utc_midnight,
)
from .weather_select import learned_sigma_table


def _plan_publications_block(coordinator: Any) -> dict[str, Any]:
    """Return the in-memory plan publication log (record-only, read-only).

    ``{"available": False, "reason": ...}`` when the log is absent or raises.
    """
    try:
        log = getattr(coordinator, "plan_publication_log", None)
        if log is None:
            return {"available": False, "reason": "no_plan_publication_log"}
        return log.as_dict()
    except Exception:
        return {"available": False, "reason": "plan_publication_log_error"}


def _quarter_plan_mismatch(coordinator: Any, decision: Any) -> dict[str, Any]:
    """Flag a published export/discharge plan row for the running quarter that
    the frozen quarter decision does not follow (self_consume or hold).

    Read-only: only the plan publication log and the decision are read. Never
    raises; any failure reads as no mismatch with reason ``no_plan_row``.
    """
    decision_action = getattr(decision, "action", None)
    result: dict[str, Any] = {
        "mismatch": False,
        "plan_action": None,
        "decision_action": decision_action,
        "reason": "no_plan_row",
    }
    try:
        log = getattr(coordinator, "plan_publication_log", None)
        rows = log.as_dict().get("plan_rows") if log is not None else None
        start = getattr(decision, "start", None)
        if not isinstance(rows, (list, tuple)) or not isinstance(start, datetime):
            return result
        want = dt_util.as_utc(start)
        for row in rows:
            raw = row.get("start") if isinstance(row, dict) else None
            parsed = dt_util.parse_datetime(raw) if isinstance(raw, str) else None
            if parsed is None or dt_util.as_utc(parsed) != want:
                continue
            plan_action = row.get("action")
            result["plan_action"] = plan_action
            result["reason"] = None
            if plan_action in ("export", "discharge") and decision_action in (
                "self_consume",
                "hold",
            ):
                result["mismatch"] = True
                if getattr(decision, "refusal", None):
                    result["reason"] = "decision_refusal"
                elif getattr(decision, "hold_reason", None):
                    result["reason"] = "decision_hold"
                else:
                    result["reason"] = "unknown"
            return result
    except Exception:
        return {
            "mismatch": False,
            "plan_action": None,
            "decision_action": decision_action,
            "reason": "no_plan_row",
        }
    return result


def _execution_block(coordinator: Any) -> dict[str, Any]:
    """Return the ``execution`` block plus the last stops, without a republish.

    The physical tick never republishes ``control_report``, so the stop evidence
    is added to a shallow copy at read time from the coordinator's read-only
    properties. Nothing is written and ``coordinator.data`` is not touched.
    """
    base = (coordinator.control_report or {}).get("execution") or {
        "available": False,
        "reason": "no_control_report",
    }
    block = dict(base)
    provider = getattr(coordinator, "dispatch_diagnostics", None)
    extra = provider() if callable(provider) else None
    if isinstance(extra, dict):
        block.update(extra)
    block["last_stop"] = getattr(coordinator, "last_stop", None)
    block["recent_stops"] = list(getattr(coordinator, "recent_stops", None) or [])
    block["live_hold_conflicts"] = list(
        getattr(coordinator, "live_hold_conflicts", None) or []
    )
    # A record without ``kind`` predates the start records and is a stop record.
    block["post_stop_peak"] = [
        {"kind": "stop", **item}
        for item in (getattr(coordinator, "post_stop_peak", None) or [])
    ]
    block["mid_peak_day"] = dict(getattr(coordinator, "mid_peak_day", None) or {})
    block["hold_peak"] = list(getattr(coordinator, "hold_peak", None) or [])
    block["hold_peak_summary"] = dict(
        getattr(coordinator, "hold_peak_summary", None) or {"hours": {}, "days": {}}
    )
    block["stop_hold_gap"] = list(getattr(coordinator, "stop_hold_gap", None) or [])
    block["planner_flaps"] = list(getattr(coordinator, "planner_flaps", None) or [])
    block["readback_mismatches"] = list(
        getattr(coordinator, "readback_mismatches", None) or []
    )
    block["readback_mismatch_counts"] = dict(
        getattr(coordinator, "readback_mismatch_counts", None) or {}
    )
    block["readback_mismatch_max_abs_delta"] = dict(
        getattr(coordinator, "readback_mismatch_max_abs_delta", None) or {}
    )
    block["readback_alternation_accepted_count"] = int(
        getattr(coordinator, "readback_alternation_accepted_count", 0) or 0
    )
    block["readback_alternation_accepted"] = list(
        getattr(coordinator, "readback_alternation_accepted", None) or []
    )
    block["published_age_s"] = _published_age_s(block.get("published_at"))
    block["hold_execution"] = _hold_execution_block(coordinator)
    block["hold_between_charges"] = _hold_between_charges_block(coordinator)
    return block


def _hold_between_charges_block(coordinator: Any) -> dict[str, Any]:
    """Read-only ``execution.hold_between_charges`` (#5058).

    ``option`` is the state of ``financial_hold_between_charges`` and
    ``slot_protection`` that of ``financial_hold_slot_protection`` (#5363, on
    suspends the stepwise write); ``current``
    puts the remembered floor (old behaviour) and the held floor (new behaviour)
    of the last reserve step side by side, or ``None`` when no raise was being
    kept through a later charge in that step.
    """
    config = getattr(coordinator, "config", None)
    view = getattr(coordinator, "_financial_hold_between_charges_view", None)
    return {
        "option": bool(getattr(config, "financial_hold_between_charges", True)),
        "slot_protection": bool(
            getattr(config, "financial_hold_slot_protection", True)
        ),
        "keep_adjacent_hold": bool(
            getattr(config, "financial_keep_adjacent_hold", False)
        ),
        "current": dict(view) if isinstance(view, dict) else None,
    }


def _hold_execution_block(coordinator: Any) -> dict[str, Any]:
    """Read-only ``execution.hold_execution`` for the external monitor (rule P)."""
    decision = None
    for name in ("display_quarter_decision", "current_quarter_decision"):
        reader = getattr(coordinator, name, None)
        try:
            decision = reader() if callable(reader) else None
        except (TypeError, AttributeError):  # needs a clock, or a bare shell
            decision = None
        if isinstance(decision, QuarterDecision):
            break
    reader = getattr(coordinator, "read_flows", None)
    try:
        flows = reader() if callable(reader) else None
    except Exception:  # diagnostics must never fail on a missing source
        flows = None
    readback = _safe_call(
        getattr(
            getattr(coordinator, "backup_reserve", None), "fresh_readback_pct", None
        )
    )
    soc = _safe_call(getattr(coordinator, "read_soc_percent", None))
    return hold_execution_view(
        decision if isinstance(decision, QuarterDecision) else None,
        getattr(flows, "battery_discharge_w", None),
        getattr(flows, "battery_charge_w", None),
        getattr(flows, "house_load_w", None),
        getattr(flows, "grid_import_w", None),
        readback,
        soc,
    )


def _safe_call(reader: Any) -> Any:
    """Call an optional zero-argument reader; ``None`` when absent or failing."""
    try:
        return reader() if callable(reader) else None
    except Exception:  # diagnostics must never fail on a missing source
        return None


def _published_age_s(published_at: Any) -> float | None:
    """Seconds since ``published_at`` at read time (0 floor), else ``None``."""
    try:
        published = (
            dt_util.parse_datetime(published_at)
            if isinstance(published_at, str)
            else None
        )
        if published is None:
            return None
        if published.tzinfo is None:
            published = published.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
        return round(max(0.0, (dt_util.now() - published).total_seconds()), 1)
    except (ValueError, TypeError, OverflowError):
        return None


QUARTER_HISTORY_LIMIT = 96


# ``planned_battery_kwh`` is battery-side AC energy: ``StepPlan.charge_ac_kwh`` /
# ``discharge_ac_kwh`` (ems/optimizer/result.py:60-61) become ``RowSpec.battery_kwh``
# in ``ems/execution/translate.py:_row`` (lines 188 and 193), which
# ``ExecutionQuarter.battery_allowance_kwh`` (execution.py:1044) returns. The
# measured side is DC at the battery terminals (``EXECUTED_BASIS_DC``).
_QUARTER_HISTORY_FIELD_NOTES: Final = {
    "planned_battery_kwh": (
        "rolling_first_row_per_quarter; do_not_sum_across_quarters; "
        "basis ac (measured_battery_kwh is dc)"
    ),
}


def _quarter_window_totals(quarters: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum the stored rows; the planned sum is never a plan (rolling first rows)."""
    planned = measured = 0.0
    counted = missing = 0
    for row in quarters:
        p = row.get("planned_battery_kwh")
        m = row.get("measured_battery_kwh")
        if isinstance(p, bool) or isinstance(m, bool):
            p = m = None
        if not isinstance(p, (int, float)) or not isinstance(m, (int, float)):
            missing += 1
            continue
        planned += float(p)
        measured += float(m)
        counted += 1
    return {
        "quarters": counted,
        "planned_sum_kwh": round(planned, 3),
        "measured_sum_kwh": round(measured, 3),
        "quarters_without_value": missing,
        "planned_sum_not_a_plan": True,
        "planned_sum_basis": "rolling_first_rows",
    }


def _quarter_history_block(coordinator: Any) -> dict[str, Any]:
    """Return the persisted history of the last closed quarters (read only)."""
    quarters: list[dict[str, Any]] = []
    try:
        store = getattr(coordinator, "evidence_store", None)
        if store is not None:
            quarters = store.recent_quarter_history(QUARTER_HISTORY_LIMIT)
    except Exception:
        quarters = []
    try:
        ev_discharge = ev_discharge_quarters(quarters)
    except Exception:
        ev_discharge = []
    return {
        "quarters": quarters,
        "limit": QUARTER_HISTORY_LIMIT,
        "battery_discharge_during_ev_quarters": len(ev_discharge),
        "field_notes": dict(_QUARTER_HISTORY_FIELD_NOTES),
        "window_totals": _quarter_window_totals(quarters),
    }


def _tariff_rules_block(config: Any, today: date) -> dict[str, Any]:
    """Tariff rules only: the date and the per-field status, no installation data."""
    opts = options_from_config(config)
    rules = effective_rules()
    fields = config_rule_statuses(config, today, rules)
    # The same fields evaluated at a future rules_from; None when that date is
    # unset or not later than today (then ``fields`` already shows the truth).
    future = (
        config_rule_statuses(config, opts.rules_from, rules)
        if opts.rules_from and opts.rules_from > today
        else None
    )
    return {
        "rules_from": opts.rules_from.isoformat() if opts.rules_from else None,
        "rules_from_source": opts.rules_from_source,
        "fields": [
            {"name": f.name, "status": f.status, "value": f.value} for f in fields
        ],
        "fields_at_rules_from": (
            [{"name": f.name, "status": f.status, "value": f.value} for f in future]
            if future is not None
            else None
        ),
        "confirmed": all(f.status in (CONFIRMED, OVERRIDE) for f in fields),
    }


_PLANNING_BASIS = {
    "none": PLANNING_BASIS_CONFIRMED,
    "truncate_horizon": PLANNING_BASIS_CONFIRMED_QUARTERS_ONLY,
    "block_arbitrage": PLANNING_BASIS_NONE_ARBITRAGE_BLOCKED,
}


def _awaiting_components(reasons: Any) -> list[str]:
    """Component kinds the gate awaits, from its reasons (kinds only)."""
    prefix = "unconfirmed_supplier_profile:"
    kinds = {
        r[len(prefix) :]
        for r in reasons
        if r.startswith(prefix) and r[len(prefix) :] != "fixed_monthly"
    }
    if "missing_energy_tax" in reasons:
        kinds.add("energy_tax")
    return sorted(kinds)


IMPORT_PRICE_BREAKDOWN_KEYS: Final = (
    "market",
    "purchase_markup_excl_vat",
    "purchase_markup_basis",
    "energy_tax_excl_vat",
    "vat_rate",
    "import_price",
    "reason",
)


def _import_price_breakdown_block(coordinator: Any) -> dict[str, Any]:
    """The import price of the current quarter split into its parts (read only).

    ``market`` and ``import_price`` come from the row of
    ``coordinator.priced_quarters()`` that covers now, so the block cannot drift
    from the price sensor. The parts are
    ``(market + purchase_markup_excl_vat + energy_tax_excl_vat) * (1 + vat_rate)``.
    ``purchase_markup_basis`` says how the markup was entered in the profile
    (``excl_vat``, ``incl_vat``, ``mixed`` or None); the markup shown is always
    excl. VAT. Never raises: on a missing quarter or profile the values are None
    and ``reason`` names why.
    """
    block: dict[str, Any] = dict.fromkeys(IMPORT_PRICE_BREAKDOWN_KEYS)
    try:
        now = dt_util.now()
        row = next(
            (
                r
                for r in coordinator.priced_quarters()
                if r[0] <= now < r[0] + timedelta(minutes=15)
            ),
            None,
        )
        if row is None:
            block["reason"] = "no_priced_current_quarter"
            return block
        start, market, import_price = row[0], row[1], row[2]
        if import_price is None:
            block["market"] = market
            block["reason"] = "no_import_price_current_quarter"
            return block
        tz = dt_util.get_default_time_zone()
        config = coordinator.config
        profile = resolve_timeline(config, tz).resolutions([start])[0].profile
        if profile is None:
            block["market"] = market
            block["import_price"] = import_price
            block["reason"] = "no_supplier_profile"
            return block
        options = resolve_price_options(config, [start], tz)
        local_date = start.astimezone(tz).date()
        flags = {
            bool(c.incl_vat)
            for c in profile.components
            if c.kind == "purchase_markup" and c.confirmed
        }
        basis = None
        if flags:
            basis = (
                "mixed"
                if len(flags) > 1
                else ("incl_vat" if True in flags else "excl_vat")
            )
        tax = (
            None if options is None else tax_at(options, local_date, effective_rules())
        )
        block.update(
            market=market,
            purchase_markup_excl_vat=profile_terms_excl_vat(profile).purchase_margin,
            purchase_markup_basis=basis,
            energy_tax_excl_vat=tax,
            vat_rate=float(DUTCH_RULES.vat.value),
            import_price=import_price,
        )
    except Exception as err:
        block["reason"] = f"error:{type(err).__name__}"
    return block


def _tariff_gate_block(coordinator: Any, today: date) -> dict[str, Any]:
    """The tariff gate of the last plan: ids, statuses, counts and reasons only.

    Every plan-derived value is None before a plan has run; ``regime_today`` is
    always set.
    ``planning_basis`` says which quarters are planned (never a price); the
    ``next_year_*`` kinds come from the daily status check.
    """
    gate = getattr(getattr(coordinator, "ems_shadow", None), "tariff_gate", None)
    config = getattr(coordinator, "config", None)
    check = getattr(coordinator, "tariff_status_check", None)
    return {
        "regime_today": (
            "netting_2026" if netting_active_at(today) else "post_netting_2027"
        ),
        "regime_window_start": None if gate is None else gate.regime_start,
        "regime_window_end": None if gate is None else gate.regime_end,
        "supplier_id": getattr(config, "supplier_id", None) or None,
        "contract_id": getattr(config, "contract_id", None) or None,
        "tariff_status": None if gate is None else gate.tariff_status,
        "blocked_steps": None if gate is None else gate.blocked_steps,
        "reasons": None if gate is None else sorted(gate.reasons),
        "safe_behaviour": None if gate is None else gate.safe_behaviour,
        "planning_basis": (
            None if gate is None else _PLANNING_BASIS.get(gate.safe_behaviour)
        ),
        "confirmed_quarters": None if gate is None else gate.confirmed_steps,
        "awaiting_components": (
            None if gate is None else _awaiting_components(gate.reasons)
        ),
        "blocked_from": (
            None
            if gate is None or gate.first_blocked_date is None
            else gate.first_blocked_date.isoformat()
        ),
        "next_year_missing_kinds": (
            None if check is None else sorted(check.missing_kinds)
        ),
        "next_year_unconfirmed_kinds": (
            None if check is None else sorted(check.unconfirmed_kinds)
        ),
        "next_year_ready": None if check is None else check.next_year_ready,
        "next_year_block_reason": (
            None if check is None else check.next_year_block_reason
        ),
    }


def _tariff_status_check_block(coordinator: Any) -> dict[str, Any] | None:
    """The daily next-year tariff check; ``None`` before the first run."""
    check = getattr(coordinator, "tariff_status_check", None)
    return None if check is None else check.as_dict()


def _tariff_status_check_all_block(coordinator: Any) -> list[dict[str, Any]] | None:
    """Next-year status per catalogue contract; ``None`` before the first run."""
    results = getattr(coordinator, "tariff_status_check_all", None)
    return None if results is None else [r.as_dict() for r in results]


def _netting_block(coordinator: Any) -> dict[str, Any] | None:
    """Netting budget the LP used for the last plan, or ``None`` (pure read)."""
    report = getattr(getattr(coordinator, "ems_shadow", None), "netting", None)
    if not isinstance(report, dict):
        return None
    return {**report, "price_basis": list(report.get("price_basis") or [])}


def _export_limit_shadow_block(coordinator: Any) -> dict[str, Any]:
    """Shadow export limit: verdict now and today's counters (nothing is written)."""
    shadow = getattr(coordinator, "ems_shadow", None)
    tally = getattr(shadow, "export_limit_shadow", None)
    if tally is None:
        return {
            "would_apply": None,
            "reason": None,
            "day": None,
            "quarters": 0,
            "kwh": 0.0,
            "eur": 0.0,
        }
    return tally.as_dict()


def _curtailment_block(coordinator: Any) -> dict[str, Any]:
    """Why PV curtailment is on or off in the last plan (``None`` before a plan)."""
    shadow = getattr(coordinator, "ems_shadow", None)
    reason = getattr(shadow, "curtail_reason", None)
    return {
        "allowed": None if reason is None else reason == "allowed",
        "reason": reason,
    }


def _sigma_source(coordinator: Any) -> str:
    """``learned`` when the runner uses a learned sigma table, else ``default``."""
    return "learned" if learned_sigma_table(coordinator) is not None else "default"


EV_SESSIONS_LISTED = 5


def _ev_sessions_block(coordinator: Any) -> dict[str, Any]:
    """Counts and the newest few EV sessions; unknown stays null, never 0."""
    raw = getattr(coordinator, "ev_sessions", None)
    sessions = [s for s in (raw if isinstance(raw, (list, tuple)) else []) if s]
    sessions.sort(key=lambda s: s.start)
    known = [s for s in sessions if s.available_min is not None]

    def _iso(moment: Any) -> str | None:
        return None if moment is None else moment.isoformat()

    def _num(value: Any, digits: int) -> float | None:
        return None if value is None else round(value, digits)

    newest = [
        {
            "start": _iso(s.start),
            "plug_in": _iso(s.plug_in),
            "unplug": _iso(s.unplug),
            "available_min": _num(s.available_min, 1),
            "charging_min": _num(s.charging_min, 1),
            "kwh": _num(s.kwh, 3),
            "window_known": s.available_min is not None,
        }
        for s in reversed(sessions[-EV_SESSIONS_LISTED:])
    ]
    return {
        "total": len(sessions),
        "window_known": len(known),
        "window_unknown": len(sessions) - len(known),
        "newest": newest,
        "start_plan": _ev_start_plan_summary(coordinator),
    }


def _ev_start_plan_summary(coordinator: Any) -> dict[str, Any]:
    """Entry count and total kWh of the open window's frozen start plan."""
    accessor = getattr(coordinator, "ev_start_plan_snapshot", None)
    try:
        snapshot = accessor() if callable(accessor) else None
    except Exception:
        snapshot = None
    return start_plan_summary(snapshot)


def _cop_status(coordinator: Any) -> str:
    """Overall learned-COP status (``default``, ``partial`` or ``learned``)."""
    thermal = getattr(getattr(coordinator, "ems_learned", None), "thermal", None)
    cop = thermal.get("cop") if isinstance(thermal, dict) else None
    status = cop.get("status") if isinstance(cop, dict) else None
    return status if status in ("default", "partial", "learned") else "default"


def _flows_with_plausibility(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Raw normalised flows plus the diagnostics-only plausibility marker."""
    flows = coordinator.read_flows()
    plausible, reason = assess_flow_plausibility(
        flows, coordinator.inverter_helper_ac_kw
    )
    return {
        **asdict(flows),
        "plausible": plausible,
        "implausible_reason": reason,
    }


def _source_report(hass: HomeAssistant, entity_id: str | None) -> dict[str, Any]:
    """Summarise one configured source entity."""
    if not entity_id:
        return {"configured": False}
    state = hass.states.get(entity_id)
    if state is None:
        return {"configured": True, "entity_id": entity_id, "exists": False}
    now = dt_util.utcnow()
    return {
        "configured": True,
        "entity_id": entity_id,
        "exists": True,
        "state": state.state,
        "unit": state.attributes.get("unit_of_measurement"),
        "device_class": state.attributes.get("device_class"),
        "state_class": state.attributes.get("state_class"),
        # **How old the reading is, since beta.33 (CFG-008).** The control path
        # refuses a stale source -- ``INHIBIT_SOC_STALE`` and its family -- and a
        # download that published the value but not its age could not tell a reader
        # *which* source was the stale one. Both timestamps are published because
        # they answer different questions: ``last_changed`` is when the figure last
        # moved, and ``last_updated`` is when the source last said anything at all,
        # which is the one the staleness gates read.
        "last_changed": state.last_changed.isoformat(),
        "last_updated": state.last_updated.isoformat(),
        "age_seconds": round((now - state.last_updated).total_seconds(), 1),
        "unchanged_for_seconds": round((now - state.last_changed).total_seconds(), 1),
    }


def _fraction(valid: int, expected: int) -> float | None:
    """Return ``valid / expected`` rounded, or ``None`` when nothing is expected.

    ``None`` rather than ``0.0``: a day that has not started yet has no coverage
    to report, and reporting it as zero coverage says the opposite.
    """
    if expected <= 0:
        return None
    return round(min(1.0, valid / expected), 4)


def _coverage_report(records: list[DayRecord]) -> dict[str, Any]:
    """Summarise coverage over a set of *finalised* days.

    Every day here can no longer gain intervals, so the denominator is the full
    civil-day length and no elapsed-time reasoning is needed.
    """
    expected = sum(record.interval_count for record in records)
    measured = sum(record.measured_valid_count for record in records)
    baseline = sum(record.baseline_valid_count for record in records)
    return {
        "days": len(records),
        "real_intervals": expected,
        "measured_valid_intervals": measured,
        "baseline_valid_intervals": baseline,
        "measured_coverage": _fraction(measured, expected),
        "baseline_coverage": _fraction(baseline, expected),
    }


def _current_day_report(
    record: DayRecord | None, day: date, tz: Any, now: datetime
) -> dict[str, Any]:
    """Summarise the day in progress against the quarters that have closed."""
    expected = expected_quarters_for(day, tz)
    elapsed = elapsed_quarters_for(day, tz, now)
    measured = 0 if record is None else record.measured_valid_count
    baseline = 0 if record is None else record.baseline_valid_count
    unsplit = 0 if record is None else record.unsplit_ev_count
    return {
        "date": day.isoformat(),
        # 92 / 96 / 100 depending on this civil day's daylight-saving shape.
        "expected_intervals": expected,
        "elapsed_intervals": elapsed,
        "measured_valid_intervals": measured,
        "baseline_valid_intervals": baseline,
        # Measured quarters whose EV sample is missing: counted in the house
        # total, but their base/EV split is unknown.
        "unsplit_ev_intervals": unsplit,
        "measured_coverage_so_far": _fraction(measured, elapsed),
        "baseline_coverage_so_far": _fraction(baseline, elapsed),
        "counts_toward_learned_days": False,
        "note": (
            "the running day is excluded from learned days, from the confidence "
            "score and from every forecast input until midnight finalises it"
        ),
    }


#: Factual states of the optional day-total cross-check. Deliberately *not* a
#: pass/fail verdict: the two figures are produced by different methods -- a
#: time-weighted integration of an instantaneous power sensor here, the
#: inverter's own accumulator there -- and no defensible tolerance separates
#: "agrees" from "disagrees" without inventing one. The difference is reported
#: and the reader judges it.
VALIDATION_NOT_CONFIGURED = "not_configured"
VALIDATION_SOURCE_UNAVAILABLE = "source_unavailable"
VALIDATION_INSUFFICIENT_COVERAGE = "insufficient_coverage"
VALIDATION_COMPARABLE = "comparable"
#: The counter is not measuring the same thing this integration is. beta.42.
#:
#: **Observed on the live installation**: a 220 kWh source against a 20 kWh house
#: published roughly -91 % beside the word ``comparable``, which reads as a
#: measurement failure on a day nothing failed. The two figures are simply not the
#: same quantity -- a whole-site or lifetime counter selected where a daily
#: house-load one was meant.
#:
#: **Named, never reinterpreted.** The temptation is to divide by a thousand and
#: call it fixed; that would be inventing a unit the source never declared, and the
#: next installation would have a different discrepancy. So the observed ratio is
#: published and the reader decides. ``difference_percent`` is withheld in this
#: state for the same reason a partial total is withheld elsewhere: a percentage
#: between two different quantities is not a small error, it is not an error at all.
VALIDATION_SOURCE_INCOMPATIBLE = "source_incompatible"

#: How far apart the two totals must be before they are called incompatible.
#:
#: An order of magnitude, and deliberately not tighter. A genuinely miscovered day
#: can read tens of per cent low -- that is what ``measured_coverage_so_far`` is
#: published for -- and calling *that* incompatible would replace one misleading
#: word with another. Ten times is not a measurement disagreement; it is a different
#: measurement.
VALIDATION_INCOMPATIBLE_RATIO = 10.0


def _validation_report(
    validation_kwh: float | None,
    measured_kwh: float | None,
    coverage_so_far: float | None,
) -> dict[str, Any]:
    """Cross-check today's integrated measurement against the vendor day total.

    Diagnostic only, and structurally incapable of being anything else: nothing
    in the learning path reads the validation entity. It exists so a user can
    see, without exporting anything, whether this integration's quarter-hour
    integration of the house-load power sensor lands where the inverter's own
    daily counter does.

    Compared *within* today rather than against the previous day. The vendor
    counter resets at midnight and is never persisted here, so a previous-day
    comparison would require storing an end-of-day snapshot -- forecast-versus-
    actual bookkeeping, which belongs to a later phase and not to this one.

    Coverage is reported alongside because it is the first explanation for a
    gap: intervals this integration rejected are energy the vendor counter
    still saw, so a partly covered day is expected to read low here and that is
    not evidence of a measurement error.
    """
    if validation_kwh is None:
        return {
            "status": VALIDATION_SOURCE_UNAVAILABLE,
            "validation_total_kwh": None,
            "measured_total_kwh": (
                None if measured_kwh is None else round(measured_kwh, 3)
            ),
        }
    measured = 0.0 if measured_kwh is None else measured_kwh
    difference = measured - validation_kwh
    # **Checked before coverage, because it outranks it.** An order-of-magnitude gap
    # is not explained by rejected intervals, and reporting ``insufficient_coverage``
    # for it would send a reader looking for a sampling problem that is not there.
    ratio = None
    if measured > 0.0 and validation_kwh > 0.0:
        ratio = max(validation_kwh / measured, measured / validation_kwh)
    incompatible = ratio is not None and ratio >= VALIDATION_INCOMPATIBLE_RATIO
    if incompatible:
        status = VALIDATION_SOURCE_INCOMPATIBLE
    elif coverage_so_far is not None and coverage_so_far >= MIN_DAY_COMPLETENESS:
        status = VALIDATION_COMPARABLE
    else:
        status = VALIDATION_INSUFFICIENT_COVERAGE
    return {
        "status": status,
        "validation_total_kwh": round(validation_kwh, 3),
        "measured_total_kwh": round(measured, 3),
        "difference_kwh": round(difference, 3),
        # Withheld when the two are not the same quantity. A percentage between a
        # site counter and a house-load integration is not a large error -- it is a
        # number with no meaning, and publishing it beside a status word is how the
        # live installation came to read "-91 %, comparable".
        "difference_percent": (
            None
            if validation_kwh == 0 or incompatible
            else round(100.0 * difference / validation_kwh, 2)
        ),
        "observed_ratio": None if ratio is None else round(ratio, 1),
        "measured_coverage_so_far": coverage_so_far,
        **(
            {
                "unavailable_reason": (
                    "the configured validation entity reads about "
                    f"{ratio:.0f}x this integration's own house-load integration, "
                    "which no sampling gap explains. the likeliest cause is a "
                    "whole-site or lifetime counter selected where a daily "
                    "house-load one was meant. nothing is reinterpreted here and "
                    "no unit is assumed: the observed ratio is published and the "
                    "reader decides. this entity reaches no decision either way"
                )
            }
            if incompatible
            else {}
        ),
    }


def _forecast_report(forecast: DayForecast | None) -> dict[str, Any]:
    """Summarise one baseline forecast, including why it is withheld.

    ``unavailable_reason`` is the field that matters in support: the safeguards
    are deliberate, so a withheld forecast is normally healthy, and this says
    which one fired rather than leaving the user guessing.
    """
    if forecast is None:
        return {"available": False, "unavailable_reason": REASON_NOT_BUILT}
    return {
        "available": forecast.available,
        "unavailable_reason": forecast.unavailable_reason,
        "total_kwh": (
            None if forecast.total_kwh is None else round(forecast.total_kwh, 3)
        ),
        # Learned days behind the model. Deliberately distinct from the
        # Learning Days sensor: that counts every day complete enough to learn,
        # this counts the ones actually backing a published forecast.
        "model_days": forecast.source_days,
        # Past days that contributed any observation at all, learned or not.
        "usable_days": forecast.usable_days,
        # Intervals blended from observations of their own behavioural slot,
        # versus intervals with no such observations that were filled from the
        # nearest neighbour. The two together always make up ``interval_count``;
        # a large ``filled_intervals`` means much of the day is extrapolated.
        "modelled_intervals": forecast.modelled_intervals,
        "filled_intervals": forecast.filled_intervals,
        "interval_count": forecast.interval_count,
        "day_type": forecast.day_type,
        "day_type_reason": forecast.day_type_reason,
        "day_type_pooled": forecast.day_type_pooled,
        "windows_used_days": list(forecast.windows_used),
    }


#: Flagged days described individually in the diagnostics payload, newest
#: first. The flag *counts* beside them are always complete; this bounds only
#: the per-day detail, so a long-running installation cannot turn a diagnostics
#: download into a full history dump.
_MAX_EXCLUDED_DAYS_REPORTED = 10


def _load_backtest_report(coordinator: Any) -> dict[str, Any]:
    """Causal load-forecast backtest on stored closed days (aggregates only).

    Computed lazily and cached per closed-day set, never on every refresh.
    Measures stored days, which are coarser than live quarters.
    """
    from .sensor_provider import too_few_samples_reason

    try:
        today = dt_util.now().date()
        records = storage_reader.learned_days(coordinator, before=today)
        obs_hours = len(ObsBuffer.from_state(_obs_state(coordinator)).hourly())
        key = (today, len(records), records[-1].day if records else None, obs_hours)
        cached = getattr(coordinator, "_ems_backtest_cache", None)
        if isinstance(cached, tuple) and cached[0] == key:
            report = cached[1]
        else:
            flex = flex_roles(resolve_device_roles(entry_options(coordinator)))

            def _base(rec: Any, i: int) -> float | None:
                roles = {
                    r: (rec.role_kwh.get(r) or [None] * SLOTS_PER_DAY)[i] for r in flex
                }
                return base_quarter_kwh(
                    rec.measured[i], rec.ev[i], rec.ev_expected[i], roles, flex
                )

            tz = dt_util.DEFAULT_TIME_ZONE
            temps = _day_mean_temps(
                coordinator, records, SimpleNamespace(today=today, tz=tz)
            )
            days, skipped = build_days(records, _base, temps)
            report = run_backtest(days)
            report["days_skipped_not_96_quarters"] = skipped
            coordinator._ems_backtest_cache = (key, report)
    except Exception:
        report = {"scope": "stored_days", "error": True}
    scored, reason = too_few_samples_reason(coordinator)
    return {
        **report,
        "live_scored_quarters": scored,
        "too_few_samples_reason": reason,
        "weather_diagnosis": _weather_diagnosis(coordinator, report),
    }


def _obs_state(coordinator: Any) -> Any:
    try:
        return coordinator.ems_learned.weather.get("obs")
    except AttributeError:
        return None


def _weather_diagnosis(coordinator: Any, report: Mapping[str, Any]) -> dict[str, Any]:
    """Why the weather backtest or the COP gate may lack temperature history.

    Counts, ages and flags only; never a value or an entity id. Never raises.
    """
    out: dict[str, Any] = {
        "obs_hours_closed": 0,
        "obs_hours_with_value": 0,
        "obs_last_sample_age_min": None,
        "obs_open_hour_samples": 0,
        "outdoor_entity_readable": False,
        "heating_status": None,
        "backtest_rows": None,
        "backtest_scored_quarters": None,
    }
    with contextlib.suppress(Exception):
        out.update(
            obs_summary(ObsBuffer.from_state(_obs_state(coordinator)), dt_util.utcnow())
        )
    with contextlib.suppress(Exception):
        out["outdoor_entity_readable"] = (
            observed_outdoor_c(coordinator, entry_options(coordinator)) is not None
        )
    try:
        heating = coordinator.ems_learned.thermal.get("heating")
        if isinstance(heating, Mapping):
            out["heating_status"] = heating.get("status")
    except AttributeError:
        pass
    window = ((report.get("sources") or {}).get("weather") or {}).get("28d")
    if isinstance(window, Mapping):
        out["backtest_scored_quarters"] = window.get("scored_quarters")
        out["backtest_status"] = window.get("status")
        out["backtest_zero_reason"] = window.get("zero_reason")
    if "closed_days" in report:
        out["backtest_rows"] = report["closed_days"]
        out["days_with_temperature"] = report.get("days_with_temperature")
    return out


BOILER_SETTLEMENT_DAYS = 7


#: Newest quarters of ``gap_breakdown.per_quarter`` kept in the payload.
GAP_PER_QUARTER_SHOWN = 16


def _manifest_version(coordinator: Any) -> str | None:
    """The ``version`` of ``manifest.json``; never raises."""
    version = getattr(coordinator, "integration_version", None)
    if isinstance(version, str) and version:
        return version
    try:
        path = Path(__file__).with_name("manifest.json")
        value = json.loads(path.read_text(encoding="utf-8")).get("version")
        return str(value) if value else None
    except Exception:  # diagnostics never fail on the version
        return None


def _bound_gap_per_quarter(gap: dict[str, Any]) -> dict[str, Any]:
    """Keep the newest quarters of ``per_quarter``; the full count stays visible.

    The in-memory series holds up to ``retention_cap_quarters`` (192) rows,
    too many for a payload meant to be attached to a bug report.
    """
    rows = gap.get("per_quarter") or []
    return {
        **gap,
        "per_quarter": rows[-GAP_PER_QUARTER_SHOWN:],
        "per_quarter_total": len(rows),
    }


def _boiler_settlement_day(iso: Any, item: Any) -> dict[str, Any]:
    """One window day of the boiler shadow comparison; unknown values are None."""

    def num_of(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return round(value, 4) if math.isfinite(value) else None

    def num(key: str) -> float | None:
        return num_of(item.get(key) if isinstance(item, dict) else None)

    reason = item.get("reason") if isinstance(item, dict) else "not_settled"
    raw = item.get("components") if isinstance(item, dict) else None
    components = None
    if isinstance(raw, dict):
        components = {k: num_of(raw.get(k)) for k in BOILER_COMPONENT_KEYS}
    return {
        "day": str(iso),
        "planned_kwh": num("planned_kwh"),
        "measured_kwh": num("measured_kwh"),
        "planned_eur": num("planned_eur"),
        "measured_eur": num("measured_eur"),
        "delta_eur": num("delta_eur"),
        "coverage": num("coverage"),
        "reason": reason if isinstance(reason, str) else None,
        "components": components,
    }


def _boiler_kwh_by_kind_day(raw: Any) -> dict[str, float | None] | None:
    """Stored measured boiler kWh by kind of one day; ``None`` for old days."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, float | None] = {}
    for kind in BOILER_KINDS:
        value = raw.get(kind)
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        out[kind] = round(value, 4) if ok and math.isfinite(value) else None
    return out


_BOILER_DOMINANT_KEYS = (
    ("draw", "draw_kwh_el"),
    ("losses", "losses_kwh_el"),
    ("heat_up", "heat_up_kwh_el"),
    ("legionella_extra", "legionella_extra_kwh_el"),
)
_BOILER_DRAW_BASIS_KEYS = ("basis", "basis_days", "confident", "conversion")


def _boiler_day_ratio(planned: Any, measured: Any) -> float | None:
    """Planned / measured kWh unrounded; ``None`` without a positive measured."""
    for value in (planned, measured):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value):
            return None
    return planned / measured if measured > 0 else None


def _boiler_day_plan_facts(runner: Any, iso: Any) -> tuple[str | None, Any]:
    """Dominant component and draw basis of the plan that produced a day."""
    try:
        kept = runner.boiler_decomposition_for_day(str(iso))
    except Exception:
        return None, None
    if not isinstance(kept, Mapping):
        return None, None
    best: tuple[float, str] | None = None
    for name, key in _BOILER_DOMINANT_KEYS:
        value = kept.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(value) and (best is None or value > best[0]):
            best = (value, name)
    basis = kept.get("draw_basis")
    draw_basis = (
        {k: basis.get(k) for k in _BOILER_DRAW_BASIS_KEYS}
        if isinstance(basis, Mapping) and basis
        else None
    )
    return (best[1] if best else None), draw_basis


def _boiler_settlement_7d(coordinator: Any) -> dict[str, Any]:
    """Planned against measured boiler energy and cost, last 7 stored days.

    Reads the ``boiler_settlement`` of the finance day rows. Only days with
    coverage count; the averages are over those days, never over the window.
    PLANNED is the frozen shadow plan, MEASURED the boiler role meter, both at
    the day's own import prices. The reference is the owner's running
    automation: ``delta_eur_avg`` is measured minus planned and is a
    comparison, never a saving claim. Never raises; ``None`` (not 0) without
    a covered day. ``reasons`` counts the window days without settlement per
    reason code and ``last_reason`` is the newest such day's reason; both are
    labels and never enter an average. ``days`` lists every window day, oldest
    first, with its planned and measured figures, coverage and reason
    (``not_settled`` without a settlement); missing values are ``None``.
    Observe-only per-day fields: ``ratio`` is planned / measured kWh (2
    decimals, ``None`` without a positive measured or a planned value),
    ``dominant_component`` the largest kept component (``draw``, ``losses``,
    ``heat_up`` or ``legionella_extra``) and ``draw_basis`` the basis of the
    plan that produced the day (both ``None`` when that decomposition is no
    longer kept). ``ratio_mean`` is the arithmetic mean of the unrounded
    per-day ratios over days that have one (NOT sum planned / sum measured),
    ``None`` without such a day.
    """
    out: dict[str, Any] = {
        "window_days": BOILER_SETTLEMENT_DAYS,
        "days_with_coverage": 0,
        "reasons": {},
        "last_reason": None,
        "reference": "owner_running_automation_measured",
        "planned_kwh_avg": None,
        "measured_kwh_avg": None,
        "planned_eur_avg": None,
        "measured_eur_avg": None,
        "delta_eur_avg": None,
        "overlap_kwh_avg": None,
        "ratio_mean": None,
        "days": [],
    }
    try:
        store = getattr(coordinator, "finance_day_store", None)
        if store is None:
            return out
        runner = getattr(coordinator, "ems_shadow", None)
        ratios: list[float] = []
        days = store.days()[-BOILER_SETTLEMENT_DAYS:]
        covered = []
        reasons: dict[str, int] = {}
        per_day: list[dict[str, Any]] = []
        for iso in days:
            row = store.get_row(iso) or {}
            item = row.get("boiler_settlement")
            day_entry = _boiler_settlement_day(iso, item)
            day_entry["kwh_by_kind"] = _boiler_kwh_by_kind_day(
                row.get("boiler_kwh_by_kind")
            )
            raw_ratio = _boiler_day_ratio(
                day_entry["planned_kwh"], day_entry["measured_kwh"]
            )
            day_entry["ratio"] = None if raw_ratio is None else round(raw_ratio, 2)
            if raw_ratio is not None:
                ratios.append(raw_ratio)
            dominant, draw_basis = _boiler_day_plan_facts(runner, iso)
            day_entry["dominant_component"] = dominant
            day_entry["draw_basis"] = draw_basis
            per_day.append(day_entry)
            if isinstance(item, dict) and item.get("coverage") is not None:
                covered.append(item)
            elif isinstance(item, dict) and isinstance(item.get("reason"), str):
                reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
                out["last_reason"] = item["reason"]
        out["reasons"] = reasons
        out["days"] = per_day
        if ratios:
            out["ratio_mean"] = round(sum(ratios) / len(ratios), 2)
        keys = {
            "planned_kwh_avg": "planned_kwh",
            "measured_kwh_avg": "measured_kwh",
            "planned_eur_avg": "planned_eur",
            "measured_eur_avg": "measured_eur",
            "delta_eur_avg": "delta_eur",
            "overlap_kwh_avg": "overlap_kwh",
        }
        usable = [
            c
            for c in covered
            if all(
                isinstance(c.get(k), (int, float))
                and not isinstance(c.get(k), bool)
                and math.isfinite(c[k])
                for k in keys.values()
            )
        ]
        if usable:
            out["days_with_coverage"] = len(usable)
            for name, key in keys.items():
                out[name] = round(sum(c[key] for c in usable) / len(usable), 4)
    except Exception:
        return out
    return out


def _boiler_energy_decomposition(
    coordinator: Any, runner: Any, summary: Mapping[str, Any], planned: bool
) -> dict[str, Any]:
    """Planned boiler kWh_el per component, next 24 h and last settled day.

    Components: ``draw``, ``losses``, ``heat_up`` and ``legionella_extra``;
    they add up to ``planned_kwh``. Normal steps use the learned heat-pump
    rate or the COP, legionella heat-up steps the resistive element (1.0).
    ``next_24h`` is ``None`` unless planned. ``last_settled_day`` pairs the
    newest settled day with the decomposition of that day's first plan, or
    ``None`` components when the plan of that day is no longer in memory.
    """
    keys = (
        "planned_kwh",
        "draw_kwh_el",
        "losses_kwh_el",
        "heat_up_kwh_el",
        "legionella_extra_kwh_el",
    )
    out: dict[str, Any] = {"next_24h": None, "last_settled_day": None}
    with contextlib.suppress(Exception):
        parts = summary.get("energy_decomposition")
        if planned and isinstance(parts, Mapping):
            out["next_24h"] = {
                **{k: parts.get(k) for k in keys},
                "legionella_efficiency": parts.get("legionella_efficiency"),
                "draw_basis": dict(parts.get("draw_basis") or {}),
            }
    with contextlib.suppress(Exception):
        days = [
            d
            for d in _boiler_settlement_7d(coordinator)["days"]
            if d.get("measured_kwh") is not None and d.get("planned_kwh") is not None
        ]
        if days:
            last = days[-1]
            kept = runner.boiler_decomposition_for_day(last["day"])
            out["last_settled_day"] = {
                "day": last["day"],
                "planned_kwh": last["planned_kwh"],
                "measured_kwh": last["measured_kwh"],
                "components": (
                    {k: kept.get(k) for k in keys} if kept is not None else None
                ),
            }
    return out


def _boiler_readback_capability(coordinator: Any) -> dict[str, Any]:
    """Read-back capability of the boiler set-point, apart from any write.

    Read only: no service call, nothing written. Every field is None when it
    cannot be read. ``service_available`` is whether ``water_heater.
    set_temperature`` is registered; the service itself is still unconfirmed on
    hardware (docs/en/boiler-hardware-confirmation.md).
    """
    out: dict[str, Any] = {
        "service_available": None,
        "temperature_attribute_readable": None,
        "last_read_c": None,
        "last_verify_status": None,
    }
    with contextlib.suppress(Exception):
        out["service_available"] = bool(
            coordinator.hass.services.has_service("water_heater", "set_temperature")
        )
    try:
        entity = resolve_boiler_entity(
            coordinator.hass,
            str(ev_options(coordinator).get(CONF_BOILER_DEVICE) or ""),
        )
        if entity is not None:
            value = read_setpoint_c(coordinator.hass, entity)
            out["last_read_c"] = value
            out["temperature_attribute_readable"] = value is not None
    except Exception:
        pass
    try:
        result = coordinator.ems_shadow.boiler_write.last_result
        out["last_verify_status"] = None if result is None else result.status
    except Exception:
        pass
    return out


def _boiler_plan_report(coordinator: Any) -> dict[str, Any]:
    """Why the plan does or does not hold a boiler row. Read only, no entity ids.

    ``state``/``reason`` come from the writer outcome when the plan holds rows
    (``boiler_control_status``): ``not_executed`` with the writer status,
    ``writer_never_ran`` or ``restored_no_run``; ``plan_reason`` keeps the
    plan-derived reason and ``writer_detail`` the last writer detail.
    ``plan_reason`` is exactly one of planning_off, invalid_options,
    no_temperature_signal, legionella_unreachable, no_solve_yet, solver_failed,
    boiler_not_modelled, zero_rows and planned. ``boiler_not_modelled`` means the
    solve was ok but the boiler is not in the plan (``rows`` is ``None``);
    ``zero_rows`` means it is in the plan with no heating row. ``boiler_dropped``
    is true when the plan was solved without the boiler after an infeasible LP
    (``boiler_dropped_reason`` is then
    ``boiler_infeasible``; ``reason`` stays ``solver_failed``).
    ``dropped_devices``/``dropped_reasons`` list every device (boiler, airco, ev)
    removed by the retry ladder, empty when none. The numeric fields are
    ``None`` unless planned. ``comfort`` is filled only for ``zero_rows``:
    the soft comfort penalty and comfort target of the last solve;
    ``slack_per_quarter`` stays ``None`` because the summary stores no slack.
    """
    state = boiler_planning_state(coordinator, entry_options(coordinator))
    runner = getattr(coordinator, "ems_shadow", None)
    summary = runner.last_boiler_plan_summary() if runner is not None else {}
    blocked = {
        "off": "planning_off",
        "invalid_options": "invalid_options",
        "no_temperature_signal": "no_temperature_signal",
        "legionella_unreachable": "legionella_unreachable",
    }
    rows = summary.get("rows")
    if state in blocked:
        reason = blocked[state]
    elif not summary:
        reason = "no_solve_yet"
    elif summary.get("solver_status") != "ok":
        reason = "solver_failed"
    elif rows is None:
        reason = "boiler_not_modelled"
    elif not rows:
        reason = "zero_rows"
    else:
        reason = "planned"
    planned = reason == "planned"
    control = boiler_control_status(
        getattr(runner, "boiler_write", None), reason, state
    )
    return {
        "state": control.state,
        "reason": control.reason,
        "plan_reason": reason,
        "writer_detail": control.detail,
        "rows": rows if planned else None,
        "first_quarter": summary.get("first_quarter") if planned else None,
        "last_quarter": summary.get("last_quarter") if planned else None,
        "planned_kwh": summary.get("planned_kwh") if planned else None,
        "comfort": (
            {
                "comfort_penalty_eur_per_c": summary.get("comfort_penalty_eur_per_c"),
                "t_comfort_c": summary.get("t_comfort_c"),
                "slack_per_quarter": summary.get("comfort_slack"),
            }
            if reason == "zero_rows"
            else None
        ),
        "solver_status": summary.get("solver_status"),
        "boiler_dropped": summary.get("boiler_dropped") is True,
        "boiler_dropped_reason": summary.get("boiler_dropped_reason"),
        "dropped_devices": list(summary.get("dropped_devices") or ()),
        "dropped_reasons": dict(summary.get("dropped_reasons") or {}),
        "input_build_failed": list(summary.get("input_build_failed") or ()),
        "element_peak_cap_dropped": (
            getattr(coordinator, "_boiler_peak_cap_dropped", False) is True
        ),
        "element_peak_cap_dropped_reason": (
            "legionella_unreachable"
            if getattr(coordinator, "_boiler_peak_cap_dropped", False) is True
            else None
        ),
        "settlement_7d": _boiler_settlement_7d(coordinator),
        "readback_capability": _boiler_readback_capability(coordinator),
        "draw_profile": boiler_draw_profile_summary(),
        "energy_decomposition": _boiler_energy_decomposition(
            coordinator, runner, summary, planned
        ),
    }


def _addback_shadow_report(coordinator: Any) -> dict[str, float]:
    """Per-day shadow add-back of the weather load; empty before the first run."""
    value = getattr(coordinator, "_ems_weather_addback_shadow", None)
    if not isinstance(value, dict):
        return {}
    return {str(k): float(v) for k, v in value.items()}


def _addback_shadow_report_by_role(coordinator: Any) -> dict[str, dict[str, float]]:
    """Per-role, per-day shadow add-back (airco, deferrable); empty before a run."""
    value = getattr(coordinator, "_ems_weather_addback_shadow_by_role", None)
    if not isinstance(value, dict):
        return {}
    return {
        str(role): {str(d): float(v) for d, v in days.items()}
        for role, days in value.items()
        if isinstance(days, dict)
    }


def _deferrable_expectation_report(coordinator: Any) -> dict[str, Any]:
    """Expected deferrable kWh today (rest) and tomorrow from the day history.

    Same history source as the expected airco sensor (the per-slot mean of the
    role over the learned days); display only, never raises.
    """
    out: dict[str, Any] = {"today_kwh": None, "tomorrow_kwh": None, "sample_days": 0}
    try:
        tz = dt_util.get_default_time_zone()
        days = storage_reader.learned_days(coordinator)
        out["sample_days"] = len({r.day for r in days})
        means = role_quarter_means(days, "deferrable")
        if not any(v > 0.0 for v in means):
            return out
        starts, today_n, tomorrow_n = day_quarter_starts(dt_util.now(), tz)
        per_quarter = []
        for start in starts:
            local = start.astimezone(tz)
            per_quarter.append(means[local.hour * 4 + local.minute // 15])
        out["today_kwh"] = round(expected_airco_kwh(per_quarter, 0, today_n), 3)
        out["tomorrow_kwh"] = round(
            expected_airco_kwh(per_quarter, today_n, tomorrow_n), 3
        )
    except Exception:
        pass
    return out


def _load_source_report(coordinator: Any, fallback: Any) -> dict[str, Any]:
    """The load source the last plan used; read-only, never raises."""
    source = getattr(getattr(coordinator, "ems_shadow", None), "load_source", None)
    if source not in (LOAD_SOURCE_WEATHER, LOAD_SOURCE_LEARNED, LOAD_SOURCE_LEGACY):
        source = None
    learned = getattr(coordinator, "ems_learned", None)
    switched: bool | None = None
    if isinstance(learned, LearnedState):
        try:
            value = read_gate(learned)["switched"]
            switched = value if isinstance(value, bool) else None
        except Exception:
            switched = None
    return {
        "source": source,
        "fallback_reason": fallback,
        "promotion_gate_switched": switched,
    }


def _load_components_report(coordinator: Any) -> dict[str, Any]:
    """Per-component load forecast, bias and fit status; aggregates only.

    Reads what the EMS runner already computed (no recompute): the issued
    ``(base, heating, boiler)`` kWh per quarter, the last composition fallback
    reason, the component bias and the heating fit in ``thermal["heating"]``.
    """
    issued = getattr(coordinator, "_ems_issued_components", None)
    quarters = [v for _, v in sorted(issued.items())[:96]] if issued else []
    bias = getattr(coordinator, "_ems_component_bias", None)
    thermal = getattr(getattr(coordinator, "ems_learned", None), "thermal", None)
    heating = thermal.get("heating") if isinstance(thermal, dict) else None
    heating = heating if isinstance(heating, dict) else {}

    def _num(value: Any) -> float | None:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        return round(float(value), 4) if ok and math.isfinite(value) else None

    components: dict[str, Any] = {}
    for index, name in enumerate(COMPONENTS):
        correction = bias.correction(name) if isinstance(bias, ComponentBias) else 1.0
        components[name] = {
            "forecast_kwh_next_24h": round(sum(q[index] for q in quarters), 3),
            "bias": round(correction, 4),
        }
    status = heating.get("status")
    fallback = getattr(coordinator, "_ems_load_fallback", FALLBACK_NONE)
    if components["boiler"]["forecast_kwh_next_24h"] > 0:
        boiler_status = BOILER_OK
    elif "boiler" not in resolve_device_roles(entry_options(coordinator)).values():
        boiler_status = BOILER_NO_BOILER
    elif fallback != FALLBACK_NONE:
        # A mapped boiler with an empty forecast: name the cause, not "no boiler".
        boiler_status = f"fallback_{fallback}"
    else:
        boiler_status = BOILER_NO_FORECAST
    mean_kw = (
        round(sum(sum(q[:3]) for q in quarters) / (len(quarters) * 0.25), 3)
        if quarters
        else 0.0
    )
    try:
        learned_days = len(
            [
                r
                for r in storage_reader.learned_days(
                    coordinator, before=dt_util.now().date()
                )
                if r.interval_count == SLOTS_PER_DAY
            ]
        )
    except Exception:
        learned_days = 0
    try:
        flex_names = sorted(
            flex_roles(resolve_device_roles(entry_options(coordinator)))
        )
    except Exception:
        flex_names = []
    current = getattr(coordinator, "_ems_addback_skipped", None)
    current = current if isinstance(current, dict) else {}
    try:
        per_day = addback_skipped_per_day(coordinator, dt_util.get_default_time_zone())
    except Exception:
        per_day = {}
    return {
        "fallback_reason": fallback,
        "load_source": _load_source_report(coordinator, fallback),
        # Shadow: kWh per local day the weather path would add back for the
        # unmodelled airco/deferrable roles (computed whether or not the
        # ``weather_load_add_back_flex`` option is on).
        "weather_addback_shadow_kwh_per_day": _addback_shadow_report(coordinator),
        # Same shadow split per role ({role: {day: kWh}}); sums to the key above.
        "weather_addback_shadow_by_role_kwh_per_day": _addback_shadow_report_by_role(
            coordinator
        ),
        "deferrable_expectation": _deferrable_expectation_report(coordinator),
        # Flex add-back skipped on immature learner buckets: this plan, then a
        # persistent per-day counter (distinct quarters, kWh not added).
        "addback_skipped_immature": {
            "quarters": len(current),
            "kwh": round(sum(float(v) for v in current.values()), 4),
            "per_day": per_day,
        },
        "mean_forecast_kw_next_24h": mean_kw,
        "base_profile": {
            "learned_days": learned_days,
            "flex_roles_subtracted": flex_names,
        },
        "heating_status": status if isinstance(status, str) else HEATING_TOO_FEW_DAYS,
        "heating_slope_kwh_per_k": _num(heating.get("slope_kwh_per_k")),
        "balance_temp_c": _num(heating.get("t_heat")),
        "boiler_status": boiler_status,
        **components,
    }


def _base_basis_block(
    coordinator: AlphaEmsCoordinator, recorder: Any, today: date
) -> dict[str, Any]:
    """7-day base-load-basis bias next to the including-flexible figure."""
    window = 7
    try:
        records = {
            r.day: r for r in storage_reader.learned_days(coordinator, before=today)
        }
        block = base_basis_bias(
            recorder.scored_days(today - timedelta(days=window), today),
            records,
            learned_base_subtract_roles(entry_options(coordinator)),
        )
    except Exception:  # diagnostics never fail on a reporting-only figure
        block = {
            "bias_pct": None,
            "days_used": 0,
            "days_excluded_no_role_samples": 0,
            "basis": BASE_BASIS_TEXT["en"],
            "explanation": dict(BASE_BASIS_TEXT),
        }
    block["window_days"] = window
    return block


def _error_by_driver_report(coordinator: Any) -> dict[str, Any]:
    """Load error split by driver over 7 d and 14 d (record only, never raises)."""
    try:
        store = getattr(coordinator, "decision_day_store", None)
        rows = store.rows() if store is not None else []
        return {f"{w}_days": error_by_driver(rows, w) for w in (7, 14)}
    except Exception:
        return {"available": False, "reason": "unreadable"}


async def _forecast_history_report(
    coordinator: AlphaEmsCoordinator, today: date
) -> dict[str, Any]:
    """Summarise the Phase-2 forecast evidence.

    Everything the two published sensors do not show lives here: the snapshot
    inventory, the lifecycle counts, per-horizon and per-slot error, the
    modelled-versus-filled split, matching health and storage health.

    Deep statistics are bounded to the longest window in
    ``FORECAST_METRIC_WINDOWS``, so a diagnostics download loads at most a
    handful of month partitions rather than a year of them.
    """
    history = coordinator.history
    recorder = coordinator.recorder
    oldest, newest = history.span
    decision_records = storage_reader.decision_records(coordinator)

    provenance = {
        "forecast_schema_version": FORECAST_STORAGE_VERSION,
        "model_version": FORECAST_MODEL_VERSION,
        # Changes whenever a window, weight or threshold behind the forecast
        # changes. Two records with different values here describe two different
        # models and must never be pooled into one error statistic.
        "model_params_hash": model_params_hash(),
        # Versions the *comparison* rather than the forecast: which prediction a
        # day is scored against, and which days are judged incomparable. A row
        # written under an older value is re-derived while its snapshot and its
        # learning record are both still retained.
        "matcher_version": FORECAST_MATCHER_VERSION,
        "baseline_definition": baseline_definition(
            coordinator.config.ev_power_entity,
            learned_base_subtract_roles(entry_options(coordinator)),
        ),
        "raw_retention_days": FORECAST_RAW_RETENTION_DAYS,
        "summary_retention_days": FORECAST_SUMMARY_RETENTION_DAYS,
        "max_snapshots_per_target": FORECAST_MAX_SNAPSHOTS_PER_TARGET,
        "load_components": _load_components_report(coordinator),
        "load_backtest": _load_backtest_report(coordinator),
    }

    storage = {
        "corrupt_on_load": history.corrupt,
        # While true, nothing at all is written: an empty in-memory view must
        # never be flushed over documents whose only problem may have been a
        # transient read error.
        "writes_suspended": history.corrupt,
        "reset_by_schema_migration": history.reset_by_migration,
        "partitions": history.partition_report(),
        "pruned_days": history.pruned_days,
        "snapshot_cap_hits": history.snapshot_cap_hits,
    }

    if history.corrupt:
        return {
            "available": False,
            "note": (
                "the forecast-history index could not be read, so no evidence "
                "is available this session and nothing is being written; "
                "learning and both forecasts are unaffected"
            ),
            "provenance": provenance,
            "storage": storage,
        }

    lifecycle = {
        LIFECYCLE_PENDING: 0,
        LIFECYCLE_VALIDATED: 0,
        LIFECYCLE_UNMATCHED: 0,
        LIFECYCLE_UNRESOLVED: 0,
    }
    horizons: dict[str, int] = {}
    for day, row in history.days.items():
        state = lifecycle_from_summary(
            day,
            today,
            finalized=row.finalized_at is not None,
            summary=row.summary,
        )
        lifecycle[state] += 1
        horizon = (row.summary or {}).get("h")
        if horizon is not None:
            horizons[str(horizon)] = horizons.get(str(horizon), 0) + 1

    # Cheap statistics first: rebuilt from the always-loaded index rows, so
    # these cost no disk access whatever the window.
    rolling = {
        f"{window}_days": window_from_summaries(
            row.summary
            for day, row in history.days.items()
            if today - timedelta(days=window) <= day < today and row.summary
        ).as_dict()
        for window in FORECAST_METRIC_WINDOWS
    }

    deep_window = max(FORECAST_METRIC_WINDOWS)
    start = today - timedelta(days=deep_window)
    await history.async_ensure_days(
        [day for day in history.days if start <= day < today]
    )
    detail = compute_window(recorder.scored_days(start, today))
    base_basis = _base_basis_block(coordinator, recorder, today)
    by_horizon = {
        str(horizon): compute_window(days).as_dict()
        for horizon, days in sorted(
            recorder.scored_days_by_horizon(start, today).items()
        )
    }

    status_counts: dict[str, int] = {}
    flag_counts: dict[str, int] = {}
    excluded: list[dict[str, Any]] = []
    excluded_total = 0
    for day in sorted(history.days, reverse=True):
        outcome = history.outcome(day)
        if outcome is None:
            continue
        for code in outcome.status:
            status_counts[code] = status_counts.get(code, 0) + 1
        for flag in outcome.flags:
            flag_counts[flag] = flag_counts.get(flag, 0) + 1
        if not outcome.flags:
            continue
        excluded_total += 1
        if len(excluded) >= _MAX_EXCLUDED_DAYS_REPORTED:
            continue
        # A flag on its own says a day was excluded, not why. The facts that
        # decide each flag are all in the record already, so reporting them
        # beside it is the difference between "definition_changed: 1" and a
        # diagnosable day.
        excluded.append(
            {
                "target_day": day.isoformat(),
                "flags": list(outcome.flags),
                "intervals_in_day": outcome.interval_count,
                "intervals_with_valid_actual": len(outcome.valid_indices()),
                "record_timezone": outcome.tz_key,
                # Non-null exactly when some observed interval expected a
                # flexible load, which is what the day's own baseline
                # definition is judged from.
                "flexible_total_kwh": outcome.flexible_total_kwh,
                "snapshot_baseline_definitions": sorted(
                    {
                        snapshot.baseline_definition
                        for snapshot in history.snapshots(day)
                    }
                ),
                "snapshot_interval_counts": sorted(
                    {snapshot.interval_count for snapshot in history.snapshots(day)}
                ),
                "snapshot_timezones": sorted(
                    {snapshot.tz_key for snapshot in history.snapshots(day)}
                ),
            }
        )

    return {
        "available": True,
        "provenance": provenance,
        "inventory": {
            "target_days": len(history.days),
            "snapshots": history.snapshot_total,
            "oldest_target": None if oldest is None else oldest.isoformat(),
            "newest_target": None if newest is None else newest.isoformat(),
            "snapshots_by_scored_horizon": horizons,
            "lifecycle": lifecycle,
            # Rises only when finalisation is suspended or a partition is
            # unreadable; a steady non-zero value here is the thing to chase.
            "unresolved_days": coordinator.last_record.unresolved_days,
            "finalization_suspended": coordinator.last_record.finalization_suspended,
            "finalization_suspended_reason": (
                "the learning store is in its failed-read state, so every "
                "actual would read as missing; matching is deliberately "
                "postponed rather than recording that permanently"
                if coordinator.last_record.finalization_suspended
                else None
            ),
        },
        "issuance": {
            "policy": (
                "change-triggered: a snapshot is written only when the "
                "forecast content and provenance differ from the last one kept "
                "for that target day"
            ),
            "issued_last_refresh": len(coordinator.last_record.issued),
            "duplicates_suppressed": recorder.duplicate_issuances,
            "finalized_last_refresh": [
                day.isoformat() for day in coordinator.last_record.finalized
            ],
        },
        "quality": {
            "sign_convention": (
                "error = predicted - actual; positive means the model "
                "predicted more than was measured"
            ),
            "percentage_basis": (
                "WAPE = sum(|error|) / sum(actual) over the window. No "
                "per-interval percentage is computed: a near-zero overnight "
                "actual makes one meaningless"
            ),
            "window_days": list(FORECAST_METRIC_WINDOWS),
            "basis": (
                "forecast history baseline (house load minus EV), a "
                "separate system from the champion error trend; "
                "wape_percent is a weighted absolute percentage error and "
                "is not an MAE; mae_kwh_per_interval is the MAE"
            ),
            "rolling": rolling,
            # ``rolling`` keeps its keys and values; this says what it holds.
            "rolling_label": dict(INCLUDING_FLEXIBLE_TEXT),
            "base_basis": base_basis,
            "error_by_driver": _error_by_driver_report(coordinator),
            f"detail_{deep_window}_days": detail.as_dict(),
            "by_horizon": by_horizon,
            # The two published sensors, reported beside the figures they are
            # derived from. ``rolling`` is deliberately ungated -- a maintainer
            # wants the statistic whatever its sample size -- so without this a
            # download showed a WAPE of 25 % next to an entity reading
            # ``unknown``, with nothing in the payload explaining which of the
            # two was wrong. Neither was.
            "published": {
                "minimum_intervals_for_metric": FORECAST_MIN_INTERVALS_FOR_METRIC,
                "gate": (
                    "the rolling sensor withholds its rate, and only its rate, "
                    "until the window holds at least that many compared "
                    "intervals; the sample size and the two energy totals are "
                    "reported throughout"
                ),
                "forecast_error_yesterday": coordinator.last_record.yesterday,
                "forecast_error_window": coordinator.last_record.window.as_dict(),
            },
        },
        "matching": {
            "interval_status_counts": status_counts,
            "status_legend": {
                "0": "valid baseline measurement",
                "1": "no usable measured reading",
                "2": "measured present, flexible-load reading unusable",
                "3": "interval had not elapsed",
            },
            "excluded_day_flags": flag_counts,
            # Newest first, and capped so a diagnostics download cannot grow
            # with the history. The counts above are complete either way.
            "excluded_days": excluded,
            "excluded_days_reported": len(excluded),
            "excluded_days_total": excluded_total,
            "restated_last_refresh": [
                day.isoformat() for day in coordinator.last_record.restated
            ],
            "actual_basis": (
                "baseline = max(measured - flexible, 0), the same quantity the "
                "model predicts; a missing actual is never read as zero"
            ),
        },
        "storage": storage,
        # **The replay input, and the reason any economic claim here is checkable.**
        # Scalars and fingerprints only: the forecast and price evidence layers
        # already retain their own series for a year, so what is kept here is the
        # part that was genuinely unrecoverable -- the pack energy at the instant of
        # each decision, the gates in force, and the relaxed counterfactual.
        #
        # Bounded twice over: the store keeps two days, and only the most recent
        # entries are published, because a payload is read by a person.
        "decision_records": {
            "retained": len(decision_records),
            "published": min(len(decision_records), MAX_DECISION_RECORDS_PUBLISHED),
            "records": decision_records[-MAX_DECISION_RECORDS_PUBLISHED:],
            "rule": (
                "nothing retains these records in this release: the list is empty "
                "unless the storage layout compat flag is on. the plan-time inputs "
                "are summarised under ems_runtime_store.plan_inputs. read by "
                "diagnostics only, and by no decision path"
            ),
        },
        # **What the optimiser believes this plan is worth, and why. beta.37.**
        #
        # The same derivation the Economic Value entity publishes and the same one
        # persisted into each decision record, so a download and a dashboard cannot
        # disagree about a figure. Read-only: an AST test names every function
        # permitted to touch the value curve and forbids every decision path.
        #
        # ``state`` is null exactly when no valid comparison could be formed, and
        # ``0.0`` exactly when a valid comparison came out equal. Those are different
        # answers and neither is allowed to render as the other.
        "economic_value": coordinator.economic_value(),
    }


_STORED_EVALUATION_LOOKBACK_DAYS = 7


def _stored_evaluation(
    coordinator: AlphaEmsCoordinator,
) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Newest stored day evaluation and its regret ladder, or all ``None``."""
    store = getattr(coordinator, "evidence_store", None)
    if store is None:
        return None, None, None
    today = dt_util.now().date()
    for back in range(_STORED_EVALUATION_LOOKBACK_DAYS):
        day = (today - timedelta(days=back)).isoformat()
        try:
            sections = store.get_day(day)
            record = read_record(sections)
            regret = (sections or {}).get("regret")
        except Exception:  # diagnostics must never raise
            return None, None, None
        if record is not None:
            return day, record, regret if isinstance(regret, dict) else None
    return None, None, None


def _valuation_basis_block() -> dict[str, Any]:
    """Name the valuation behind each financial figure (ids and booleans only).

    Purchase value (shadow inventory) and stored value (realised accounting)
    are never mixed or added together. Conversion loss sits inside the net
    flows and wear is a separate term; each is counted once in the net result.
    """
    realised = VALUATION_STORED_VALUE_RATE
    shadow = VALUATION_INVENTORY_AVERAGE_COST
    return {
        "figures": {
            "stored_value_eur": realised,
            "stored_value_rate_eur_kwh": realised,
            "net_result_eur": realised,
            "net_incl_stored_value_today_eur": realised,
            "grid_bucket_value_eur": shadow,
            "pv_bucket_value_eur": shadow,
            "cycle_settlement_purchase_value_eur": shadow,
        },
        "authoritative_for_realised": realised,
        "inventory_in_realised_sum": False,
        "valuations_added_together": False,
        "conversion_loss_counted_once": True,
        "wear_counted_once": True,
    }


def _current_reserve_kwh(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the current emergency reserve in kWh, or ``None`` when off/unknown."""
    try:
        pct = coordinator._reserve_floor_percent()
        capacity = coordinator.config.battery_capacity_kwh
        pct, capacity = float(pct), float(capacity)
    except (AttributeError, TypeError, ValueError):
        return None
    if pct <= 0 or capacity <= 0:
        return None
    return capacity * pct / 100.0


def _insight_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the insight block; every source may be absent (then ``None``)."""
    reports = getattr(coordinator, "insight_reports", None)
    get = reports.get if isinstance(reports, dict) else (lambda _key: None)
    stored_day, stored_record, stored_regret = _stored_evaluation(coordinator)
    block = insight_report(
        getattr(coordinator, "insight", None),
        get("quality"),
        get("missed"),
        price_fill=getattr(
            getattr(coordinator, "ems_shadow", None), "price_fill", None
        ),
        curtail=get("curtailment"),
        weather_quality=get("weather_quality"),
        trading_gain=get("trading_gain"),
        stored_day=stored_day,
        stored_record=stored_record,
        stored_regret=stored_regret,
        assumptions=(
            stored_record.get("assumptions")
            if isinstance(stored_record, dict)
            else None
        ),
        reserve_kwh=_current_reserve_kwh(coordinator),
    )
    block["valuation_basis"] = _valuation_basis_block()
    block["weekly_ledger"] = _weekly_ledger(coordinator)
    block["year_totals"] = _year_totals(coordinator)
    block["netting_headroom"] = _netting_headroom_block(coordinator)
    block |= last_campaign_trade_fields(coordinator)
    block["reconciliation"] = reconciliation_as_dict(get("reconciliation"))
    return block


def _year_totals(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Return the last year-to-date grid totals with source and flag, or ``None``."""
    totals = getattr(getattr(coordinator, "ems_shadow", None), "year_totals", None)
    if totals is None:
        return None
    return {
        "source": totals.source,
        "partial_year": totals.partial_year,
        "import_kwh": totals.import_kwh,
        "export_kwh": totals.export_kwh,
        "import_reason": totals.import_reason,
        "export_reason": totals.export_reason,
    }


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


CLIMATE_ROOM_KEYS = (
    "room_id",
    "source",
    "stage",
    "computed",
    "blocker",
    "comfort_band_c",
    "planned_kw",
    "would_write",
    "writes_sent",
    "settlement_7d",
)


def _shadow_log_block(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Summary of the per-quarter shadow log; empty while no store exists."""
    store = getattr(coordinator, "shadow_log_store", None)
    if store is None:
        block = summarise([], float(SHADOW_LOG_RETENTION_DAYS))
        block["boiler_days"] = boiler_days([])
        return block
    block = store.summary()
    block["boiler_days"] = boiler_days(store.rows, max_days=BOILER_EXPORT_MAX_DAYS)
    return block


def _climate_rooms_report(coordinator: AlphaEmsCoordinator) -> list[dict[str, Any]]:
    """One entry per climate room from the read-only room shadow (never writes).

    ``blocker`` is the first of: unreadable temperature or stage off, planning
    off, the room block reason, control not active, stage shadow. No per-room
    write outcome exists yet, so ``would_write`` is false and ``writes_sent`` 0.
    """
    shadow = getattr(getattr(coordinator, "ems_shadow", None), "_room_shadow", ())
    block_state = getattr(coordinator, "room_block_state", None)
    now = dt_util.utcnow()
    mode = getattr(coordinator, "control_mode", None)
    log = getattr(coordinator, "shadow_log_store", None)
    log_rows = [
        r for r in (getattr(log, "rows", None) or []) if r.get("c") == COMPONENT_CLIMATE
    ]
    options = ev_options(coordinator)
    planning_on = options.get(CONF_AIRCO_PLANNING_ENABLED, False) is True
    meters = {r.id: bool(r.energy_meter) for r in read_rooms(options)}
    rooms: list[dict[str, Any]] = []
    for entry in shadow or ():
        computed = entry.start_temp_c is not None
        blocker = entry.reason
        if blocker is None:
            if blocker is None and isinstance(block_state, RoomBlockState):
                blocker = block_reason(block_state, entry.room_id, now)
            if blocker is None and mode is not None and mode != CONTROL_MODE_ACTIVE:
                blocker = "control_off"
            if blocker is None and entry.stage == ROOM_STAGE_SHADOW:
                blocker = "stage_shadow"
        rooms.append(
            {
                "room_id": entry.room_id,
                "source": entry.source,
                "stage": entry.stage,
                "computed": computed,
                "blocker": blocker,
                "comfort_band_c": {
                    "min": entry.band_min_c,
                    "max": entry.band_max_c,
                },
                "planned_kw": entry.planned_kw,
                "would_write": False,
                "writes_sent": 0,
                "settlement_7d": settle_room_window(
                    [r for r in log_rows if r.get("rm") == entry.room_id],
                    planning_on=planning_on,
                    meter=meters.get(entry.room_id, False),
                ).as_dict(),
            }
        )
    return rooms


def _netting_headroom_block(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Netting headroom with source, period, reliability and fallback (pure read).

    Always the same 14 keys; all ``None`` while the runner holds no result.
    """
    result = getattr(getattr(coordinator, "ems_shadow", None), "netting_headroom", None)
    if result is None:
        return dict.fromkeys(_NETTING_HEADROOM_KEYS)
    config = getattr(coordinator, "config", None)
    _, _, start_source = resolve_period_start(
        getattr(config, "netting_period_start_month", None),
        getattr(config, "netting_period_start_day", None),
    )
    return {
        "headroom_source": result.source,
        "period_start": _iso(result.period_start),
        "period_end": _iso(result.period_end),
        "period_start_source": start_source,
        "headroom_kwh": result.headroom_kwh,
        "lower_bound_kwh": result.lower_bound_kwh,
        "reliability": result.reliability,
        "covered_from": _iso(result.covered_from),
        "uncovered_days": result.uncovered_days,
        "gap_days": result.gap_days,
        "reset_events": result.reset_events,
        "last_row_age_h": result.last_row_age_h,
        "fallback_active": bool(
            result.fallback_reason is not None or result.source != "statistics"
        ),
        "fallback_reason": result.fallback_reason,
    }


_NETTING_HEADROOM_KEYS = (
    "headroom_source",
    "period_start",
    "period_end",
    "period_start_source",
    "headroom_kwh",
    "lower_bound_kwh",
    "reliability",
    "covered_from",
    "uncovered_days",
    "gap_days",
    "reset_events",
    "last_row_age_h",
    "fallback_active",
    "fallback_reason",
)


def _weekly_ledger(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Return the last 30 weekly totals per plan source, or ``None``."""
    ledger = getattr(coordinator, "ledger", None)
    if ledger is None:
        return None
    try:
        return ledger.diagnostics()
    except Exception:
        return None


def _ceiling_segments(view: Any) -> int:
    value = getattr(view, "ceiling_envelope_segments", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _charge_ceiling_block(coordinator: Any) -> dict[str, Any] | None:
    """Admitted LP charge quarters at or above the margin-adjusted ceiling."""
    view_fn = getattr(coordinator, "lp_plan_view", None)
    view = view_fn() if callable(view_fn) else None
    if view is None:
        return None
    ceiling = None
    try:
        ceiling = _planner_power_limits(
            coordinator,
            coordinator.config,
            view.soc0_kwh,
            view.anchor,
        )[0]
    except Exception:  # diagnostics never raise
        ceiling = None
    return {
        "margin_fraction": CHARGE_POWER_MARGIN_FRACTION,
        "lp_ceiling_table_active": _ceiling_segments(view) > 0,
        "lp_ceiling_envelope_segments": _ceiling_segments(view),
        **charge_ceiling_report(
            view,
            ceiling,
            dwell_run_shift=bool(getattr(coordinator.config, "dwell_run_shift", False)),
        ),
    }


_DWELL_SMOOTHING_KEYS = (
    "lp_charge_kwh",
    "published_charge_kwh",
    "smoothed_rows",
    "smoothed_charge_kwh",
    "lp_soc_peak_percent",
    "published_soc_peak_percent",
)


def _dwell_smoothing_block(coordinator: Any) -> dict[str, Any]:
    """LP charge total against the published one and the dwell-smoothed rows.

    Read only: builds both row variants from the last LP plan view and never
    writes to it. All values are ``None`` without an LP plan view.
    """
    block: dict[str, Any] = dict.fromkeys(_DWELL_SMOOTHING_KEYS)
    try:
        view_fn = getattr(coordinator, "lp_plan_view", None)
        view = view_fn() if callable(view_fn) else None
        if view is None:
            return block
        allow_grid = bool(getattr(coordinator.config, "allow_grid_charging", True))
        lp_rows = plan_to_quarter_rows(
            view.plan, view.anchor, allow_grid, smooth_battery_states=False
        )
        dwell = bool(getattr(coordinator.config, "dwell_run_shift", False))
        pub_rows = plan_to_quarter_rows(
            view.plan, view.anchor, allow_grid, dwell_run_shift=dwell
        )

        def charged(rows: Any) -> float:
            return sum(
                r.battery_kwh
                for r in rows
                if r.action == "charge" and r.not_executable is None
            )

        smoothed = [
            i for i, r in enumerate(pub_rows) if r.not_executable == DWELL_SMOOTHED
        ]
        block.update(
            lp_charge_kwh=round(charged(lp_rows), 3),
            published_charge_kwh=round(charged(pub_rows), 3),
            smoothed_rows=len(smoothed),
            smoothed_charge_kwh=round(sum(lp_rows[i].battery_kwh for i in smoothed), 3),
        )
        limits = getattr(
            getattr(coordinator.battery_plan, "state", None), "limits", None
        )
        if limits is not None:
            socs = [limits.soc_for_energy(s.soc_kwh) for s in view.plan.steps]
            series = lp_series_rows(
                view,
                limits,
                allow_grid,
                dwell_run_shift=dwell,
                suppress_charge_near_full=bool(
                    getattr(
                        coordinator.config, "plan_rows_suppress_charge_near_full", False
                    )
                ),
                battery_capacity_kwh=getattr(
                    coordinator.config, "battery_capacity_kwh", None
                ),
                near_full_previous=bool(
                    getattr(
                        getattr(coordinator, "ems_live", None),
                        "near_full_suppressed",
                        False,
                    )
                ),
            )
            block["lp_soc_peak_percent"] = round(max(socs), 3) if socs else None
            block["published_soc_peak_percent"] = (
                max(r["soc_pct"] for r in series) if series else None
            )
    except Exception:  # diagnostics never raise
        return dict.fromkeys(_DWELL_SMOOTHING_KEYS)
    return block


PLANNED_VS_FEASIBLE_DETAIL_MAX = 10


def _published_plan_traces(coordinator: Any) -> tuple[QuarterTrace, ...]:
    """Rows of the published LP plan as measurement-free traces (read only).

    ``soc_start_pct`` is the SoC the row is expected to start at (the plan's own
    trajectory), so the ceiling is read per row, not at planning start.
    """
    view_fn = getattr(coordinator, "lp_plan_view", None)
    view = view_fn() if callable(view_fn) else None
    capacity = float(getattr(coordinator.config, "battery_capacity_kwh", 0) or 0)
    if view is None or capacity <= 0:
        return ()
    out: list[QuarterTrace] = []
    start_kwh = float(view.soc0_kwh)
    for i, step in enumerate(view.plan.steps):
        net = float(step.charge_ac_kwh) - float(step.discharge_ac_kwh)
        out.append(
            QuarterTrace(
                slot_start=view.anchor + timedelta(hours=view.step_h * i),
                planned_battery_kwh=net,
                measured_battery_kwh=None,
                samples=0,
                soc_start_pct=100.0 * start_kwh / capacity,
            )
        )
        start_kwh = float(step.soc_kwh)
    return tuple(out)


def _planned_vs_feasible_block(coordinator: Any) -> dict[str, Any]:
    """Plan against the learned power ceiling plus the day's skipped holds.

    Read only: steers nothing. The EUR figure is the writer's own estimate.
    """
    block: dict[str, Any] = {
        "available": False,
        "basis": "estimate",
        "day": None,
        "quarters_observed": 0,
        "quarters_above_ceiling": 0,
        "published_rows_checked": 0,
        "planned_kwh_above_ceiling": 0.0,
        "planned_kwh_above_ceiling_raw": 0.0,
        "ceiling_kwh_of_those": 0.0,
        "excess_kwh": 0.0,
        "measured_kwh": 0.0,
        "hold_leak_kwh": 0.0,
        "hold_leak_kwh_excluded": 0.0,
        "quarters": [],
        "hold_skips": {"total": 0, "by_reason": {}, "last": []},
    }
    try:
        writer = getattr(coordinator, "backup_reserve", None)
        if writer is not None:
            summary = (
                backup_reserve_block(writer, dt_util.utcnow().isoformat()).get(
                    "financial_write_summary"
                )
                or {}
            )
            by_reason = {
                str(k): int(v) for k, v in (summary.get("hold_skips") or {}).items()
            }
            last = [
                {
                    "reason": e.get("reason"),
                    "window_until": e.get("window_until"),
                    "estimated_loss_eur": e.get("estimated_loss_eur"),
                    "estimated_loss_reason": e.get("estimated_loss_reason"),
                }
                for e in (summary.get("unprotected_holds") or [])
            ][-PLANNED_VS_FEASIBLE_DETAIL_MAX:]
            block["hold_skips"] = {
                "total": sum(by_reason.values()),
                "by_reason": by_reason,
                "last": last,
            }
        runner = getattr(coordinator, "ems_shadow", None)
        trace = getattr(runner, "plan_execution", None)
        config = getattr(coordinator, "config", None)
        power_state = getattr(coordinator, "achievable_power", None)
        closed = tuple(trace.traces) if trace is not None else ()
        published = _published_plan_traces(coordinator)
        if config is None or not (closed or published):
            return block
        tz = dt_util.get_default_time_zone()
        now = dt_util.utcnow()
        day = now.astimezone(tz).date()
        configured = {
            "charge": getattr(config, "battery_max_charge_kw", None),
            "discharge": getattr(config, "battery_max_discharge_kw", None),
        }

        def ceiling(q: Any, direction: str) -> float | None:
            if power_state is None:
                return configured_ceiling(direction, configured)
            return power_state.quarter_ceiling_kw(
                direction, q.soc_start_pct, configured[direction], now
            )

        block.update(
            planned_vs_ceiling(
                closed,
                ceiling,
                day,
                tz,
                published,
                getattr(trace, "battery_spec", None),
            )
        )
        block["day"] = day.isoformat()
        block["available"] = (
            block["quarters_observed"] > 0 or block["published_rows_checked"] > 0
        )
    except Exception:  # diagnostics never raise
        return block
    return block


def _write_feasibility_block(coordinator: Any) -> dict[str, Any]:
    """Write-budget feasibility of the planned holds (shadow, read only).

    ``lp_constraint`` is the record of the optional write-budget pre-pass:
    ``cost_with`` stays ``None`` while the option is off or no second solve ran.
    ``lp_shadow`` is the measurement of the constrained plan while the option is
    off (never applied), ``None`` without a shadow run in the last planner run.
    """
    block: dict[str, Any] = {
        "available": False,
        "holds_planned": 0,
        "writes_needed": 0,
        "writes_used_today": 0,
        "feasible": True,
        "infeasible_total": 0,
        "infeasible_by_reason": {},
        "infeasible": [],
        "lost_value_eur_total": 0.0,
        "lp_constraint": {
            "enabled": False,
            "solves": 0,
            "cost_with": None,
            "cost_without": None,
        },
        "hold_gate_benefit_shadow": {
            "available": False,
            "plan_benefit_eur": None,
            "holding_value_eur": None,
            "chosen_eur": None,
            "would_change_outcome": False,
        },
        "lp_shadow": None,
        "evening_hold_probe": None,
        "planner_variant_shadow": None,
    }
    shadow = getattr(coordinator, "write_feasibility_shadow", None)
    if isinstance(shadow, dict):
        for key in block:
            if key in shadow and key not in (
                "lp_constraint",
                "hold_gate_benefit_shadow",
                "lp_shadow",
                "evening_hold_probe",
                "planner_variant_shadow",
            ):
                block[key] = shadow[key]
    record = getattr(getattr(coordinator, "ems_shadow", None), "write_budget", None)
    if isinstance(record, dict):
        for key in block["lp_constraint"]:
            if key in record:
                block["lp_constraint"][key] = record[key]
    with contextlib.suppress(Exception):  # diagnostics never raise
        held = getattr(coordinator, "holding_benefit", None)
        choices = hold_gate_benefit_choices(
            getattr(
                getattr(coordinator, "decision_explanation", None),
                "benefit_eur",
                None,
            ),
            held.get("benefit_eur") if isinstance(held, dict) else None,
        )
        legacy = choices["legacy_eur"]
        chosen = choices["candidate_eur"]
        if choices["plan_benefit_eur"] is not None or (
            choices["holding_value_eur"] is not None
        ):
            hurdle = FINANCIAL_HOLD_MIN_BENEFIT_EUR
            block["hold_gate_benefit_shadow"] = {
                "available": True,
                "plan_benefit_eur": choices["plan_benefit_eur"],
                "holding_value_eur": choices["holding_value_eur"],
                "chosen_eur": chosen,
                "would_change_outcome": (
                    legacy is not None
                    and chosen is not None
                    and (legacy < hurdle) != (chosen < hurdle)
                ),
            }
    block["lp_shadow"] = _lp_shadow_block(
        getattr(getattr(coordinator, "ems_shadow", None), "write_budget_shadow", None)
    )
    block["evening_hold_probe"] = _evening_hold_probe_block(
        getattr(getattr(coordinator, "ems_shadow", None), "evening_hold_probe", None)
    )
    block["planner_variant_shadow"] = _planner_variant_shadow_block(
        getattr(
            getattr(coordinator, "ems_shadow", None), "planner_variant_shadow", None
        ),
        getattr(
            getattr(coordinator, "ems_shadow", None), "planner_variant_daily", None
        ),
    )
    return block


def _planner_variant_shadow_block(
    record: Any, daily: Any = None
) -> dict[str, Any] | None:
    """Numbers-only copy of the shadow planner variants; ``None`` without a run.

    ``daily`` is the per-local-day roll-up (list ordered by day, oldest first).
    """
    days = (
        [{"day": day, **entry} for day, entry in sorted(daily.items())]
        if isinstance(daily, dict)
        else []
    )
    if not isinstance(record, dict) and not days:
        return None
    record = record if isinstance(record, dict) else {}
    block = {key: record.get(key) for key in ("pricing_basis", "variants")}
    block["daily"] = days
    return block


def _evening_hold_probe_block(record: Any) -> dict[str, Any] | None:
    """Numbers-only copy of the evening hold probe; ``None`` without a run."""
    if not isinstance(record, dict):
        return None
    return {
        key: record.get(key)
        for key in (
            "solves",
            "envelope_already_off",
            "terminal_slope_available",
            "baseline",
            "variants",
        )
    }


_LP_SHADOW_KEYS = (
    "solves",
    "forbidden_hold_quarters",
    "cost_without",
    "cost_with",
    "cost_difference",
    "energy_without",
    "energy_with",
    "cost_without_excl_penalty",
    "cost_with_excl_penalty",
    "cost_difference_excl_penalty",
    "penalty_without",
    "penalty_with",
)


def _hold_gate_comparison_block(coordinator: Any) -> dict[str, Any]:
    """Old against new hold-gate rule: latest decisions, today and recent days."""
    block: dict[str, Any] = {"available": False}
    with contextlib.suppress(Exception):  # diagnostics never raise
        store = getattr(coordinator, "hold_gate_comparison_store", None)
        config = getattr(coordinator, "config", None)
        if store is None or getattr(config, "hold_value_cumulative", False) is not True:
            return block
        days = dict(store.days)
        keys = sorted(days)
        today = hgc.day_key(dt_util.utcnow(), dt_util.get_default_time_zone())

        def _summary(record: dict[str, Any]) -> dict[str, Any]:
            return {
                k: v
                for k, v in hgc.encode_day(record).items()
                if k not in ("recent", "holds", "last_sample_ts", "last_below_minute")
            }

        block = {
            "available": True,
            "latest_decisions": [
                d for key in keys[-2:] for d in days[key].get("recent", [])
            ][-10:],
            "today": _summary(days[today]) if today in days else None,
            "recent_days": [_summary(days[k]) for k in keys[-7:]],
        }
    return block


def _lp_shadow_block(record: Any) -> dict[str, Any] | None:
    """Fixed-key copy of the shadow pre-pass record; ``None`` without a run."""
    if not isinstance(record, dict):
        return None
    return {key: record.get(key) for key in _LP_SHADOW_KEYS}


def configured_ceiling(direction: str, configured: dict[str, Any]) -> float | None:
    """Configured power with the charge margin, when nothing is learned."""
    value = configured.get(direction)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return float(value) * (
        1.0 - CHARGE_POWER_MARGIN_FRACTION if direction == "charge" else 1.0
    )


LP_INTENT_BASIS_LP = "lp"
LP_INTENT_BASIS_FORECAST = "forecast_not_lp"


def _lp_intent(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Say whether the advice follows the LP row or is only the phase-3 forecast.

    Informational: a basis marker and action labels, never a floor or reserve
    value. ``ng_next_action`` is what the sensor publishes (the LP row of the
    current quarter, else the insight fallback, which is not LP intent).
    """
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    row_action = None if row is None else row.action
    return {
        "basis": LP_INTENT_BASIS_FORECAST if row is None else LP_INTENT_BASIS_LP,
        "row_action": row_action,
        # Additive: the LP row action before any display rewrite (a hold shown
        # as self_consume keeps ``hold`` here); monitoring reads this key.
        "lp_intent_raw": row_action,
        "advice_action": None if row is None else advice_action(row_action),
        "ng_next_action": _ng_next_action_value(coordinator),
    }


def _battery_report(coordinator: AlphaEmsCoordinator, tz: Any) -> dict[str, Any]:
    """Summarise the Phase-3 decision layer.

    Everything the three published entities do not show: the input state, both
    floors and where the effective one came from, the derived usable window, the
    reduced trajectory, the per-band split, which limit bound where, the hold
    comparison and the PV-blind projection.

    Bounded by construction. ``plan_as_dict`` publishes no per-interval array and
    caps its one list of binding intervals, because every list anywhere in this
    payload is held to sixteen entries -- a ninety-six-interval trajectory would
    turn a support download into a history dump.
    """
    plan = coordinator.battery_plan
    configured = coordinator.battery_planning_configured
    if plan is None:
        return {
            "available": False,
            # Two quite different absences, told apart. A missing hardware fact
            # is the user's to fill in; a failed evaluation is a fault.
            "note": (
                "no battery plan was produced this refresh: the decision layer "
                "either raised and was isolated, or the coordinator has not "
                "refreshed yet. Learning, both forecasts and the forecast-error "
                "sensors are unaffected"
                if configured
                else "battery planning is not configured; enter the capacity and "
                "the two power limits under Options to enable it"
            ),
            "hardware_configured": configured,
            "lp_intent": _lp_intent(coordinator),
            "controls_nothing": (
                "this plan is informational; execution is decided by the LP path and "
                "reserve_guard (which can hold), see the ems_shadow diagnostics section"
            ),
        }

    holding = getattr(coordinator, "holding_benefit", None)
    payload = plan_as_dict(plan, tz, holding if isinstance(holding, dict) else None)
    payload["hardware_configured"] = configured
    payload["lp_intent"] = _lp_intent(coordinator)
    payload["policy_catalogue"] = {
        "shipped": [policy.identity for policy in SHIPPED_POLICIES],
        "default": DEFAULT_POLICY.identity,
        "charging_rule": (
            "no policy shipped in this phase ever asks to charge: every reason "
            "to would need photovoltaic, price or dynamic-reserve information "
            "that belongs to a later phase. The charge path exists, is clamped "
            "and is simulated, so what-if comparison and later phases have "
            "somewhere to land"
        ),
    }
    return payload


#: Most sites reported individually. A list in a diagnostics payload is held to
#: sixteen entries, and an account with more roofs than this is described by its
#: counts and its declared set rather than by silently truncating the list -- a
#: truncated list reads as complete, which is worse than an explicit count.
MAX_PV_SITES_REPORTED = 12


def _battery_efficiency_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Configured, learned and effective round-trip efficiency (percent).

    ``resolved`` nests the value the LP uses, where it came from
    (``override|learned|last_trusted|default``), the confidence and, for a
    held value, ``last_trusted_age_days``.
    """
    configured = getattr(
        coordinator.config, "battery_round_trip_efficiency_percent", None
    )
    learned = getattr(getattr(coordinator, "learned_battery", None), "round_trip", None)
    resolution = resolve_coordinator_efficiency(coordinator)
    effective = resolution.value_pct if isinstance(configured, (int, float)) else None
    report: dict[str, Any] = dict(
        efficiency_consistency(configured, learned, effective)
    )
    raw = getattr(getattr(coordinator, "learned_battery", None), "round_trip_raw", None)
    report["learned_raw"] = (
        round(raw * 100.0, 2)
        if isinstance(raw, (int, float)) and math.isfinite(raw)
        else None
    )
    learned_conf = getattr(
        getattr(coordinator, "learned_battery", None), "confidence", None
    )
    rejected = rejected_estimate(
        getattr(coordinator, "learned_battery", None),
        learned_conf.get("round_trip") if isinstance(learned_conf, dict) else None,
    )
    report["learned_rejected"] = rejected[0] if rejected else None
    report["rejected_reason"] = rejected[1] if rejected else None
    report["resolved"] = {
        "value": None if effective is None else round(effective, 2),
        "source": resolution.source,
        "confidence": resolution.confidence,
        "last_trusted_age_days": resolution.age_days,
        "not_used_reason": resolution.not_used_reason,
    }
    learned_b = getattr(coordinator, "learned_battery", None)
    report["days_used"] = getattr(learned_b, "days_used", None)
    report["days_skipped"] = getattr(learned_b, "days_skipped", None)
    report["mixed_meter_devices"] = getattr(learned_b, "mixed_meter_devices", None)
    report["source_match"] = getattr(learned_b, "source_match", None)
    report["legacy_days_used"] = getattr(learned_b, "legacy_days_used", None)
    report["windows_valid"] = getattr(learned_b, "windows_valid", None)
    report["windows_skipped"] = getattr(learned_b, "windows_skipped", None)
    report["window_reject_reasons"] = getattr(learned_b, "window_reject_reasons", None)
    report["counter_side"] = _counter_side_report(coordinator)
    report["inverter_profile"] = _inverter_profile_report(coordinator)
    return report


def _inverter_profile_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The inverter class in use and where it came from (read-only)."""
    profile = getattr(coordinator, "inverter_profile", None)
    learned_b = getattr(coordinator, "learned_battery", None)
    return {
        "key": getattr(profile, "key", None),
        "eta_i": getattr(profile, "eta_i", None),
        "measuring_side": getattr(profile, "measuring_side", None),
        "source": getattr(profile, "source", None),
        "confidence": getattr(profile, "confidence", None),
        "round_trip_visible": getattr(learned_b, "round_trip_visible", None),
        "round_trip": getattr(learned_b, "round_trip", None),
        "inverter_source": getattr(learned_b, "inverter_source", None),
    }


def _counter_side_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Whether the battery energy counters count on the DC or the AC side.

    ``side`` is ``dc``, ``ac`` or ``undetermined``; a verdict is labelled
    ``derived``, anything else ``not computed`` with a reason. Read-only.
    """
    cfg = coordinator.config
    configured = {
        "charge_counter_configured": bool(cfg.battery_charge_energy_entity),
        "discharge_counter_configured": bool(cfg.battery_discharge_energy_entity),
    }
    if not (cfg.battery_charge_energy_entity and cfg.battery_discharge_energy_entity):
        return {**not_computed("no_counter"), "side": None, **configured}
    window = getattr(coordinator, "battery_counter_window", None)
    samples = window.samples if window is not None else []
    verdict = classify_counter_side(
        samples,
        cfg.battery_max_charge_kw,
        cfg.battery_max_discharge_kw,
        MAX_BATTERY_POWER_KW,
    )
    result: dict[str, Any] = (
        not_computed(verdict.reason)
        if verdict.side == SIDE_UNDETERMINED
        else {"label": LABEL_DERIVED, "reason": verdict.reason}
    )
    counter_rt = ac_round_trip(samples, verdict)
    return {
        **result,
        "side": verdict.side,
        "round_trip": {
            "value": (None if counter_rt.value is None else round(counter_rt.value, 4)),
            "source": SOURCE_COUNTERS if counter_rt.value is not None else None,
            "confidence": counter_rt.confidence,
            "eta_i": 1.0 if counter_rt.value is not None else None,
            "reason": counter_rt.reason,
        },
        "window_hours": (
            None if verdict.window_hours is None else round(verdict.window_hours, 2)
        ),
        **configured,
    }


def _battery_capacity_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Battery capacity with provenance: ``value_kwh``, ``source``, ``confidence``.

    Configured, else discovered (register, attribute or model table), else the
    learned ``likely`` proposal, else ``unconfirmed`` with a ``reason``. There
    is no default value. Read-only: the planner keeps its own reader.
    """
    configured = getattr(coordinator.config, "battery_capacity_kwh", None)
    learned = getattr(
        getattr(coordinator, "learned_battery", None), "capacity_kwh", None
    )
    resolution = suggest_battery_capacity(
        getattr(coordinator, "installation_profile", None),
        {CONF_BATTERY_CAPACITY_KWH: configured},
        {},
        learned if isinstance(learned, (int, float)) else None,
    )
    return {
        "value_kwh": resolution.value_kwh,
        "source": resolution.source,
        "confidence": resolution.confidence,
        "reason": resolution.reason,
    }


def _learned_reserve_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The normal emergency reserve as ``{value, source, confidence}`` (percent).

    Read-only: the resolution the sizing uses (override, learned or the
    configured target), clamped to the battery's floor and maximum level.
    """
    options = entry_options(coordinator)
    configured = targets_from_options(options).normal
    cfg = getattr(coordinator, "config", None)
    min_pct = getattr(cfg, "battery_min_soc_percent", None)
    floor = 0.0 if emergency_enabled(options) or min_pct is None else min_pct / 100.0
    resolved = resolve_normal_reserve(
        configured,
        getattr(cfg, "emergency_reserve_override_percent", None),
        getattr(coordinator, "learned_reserve", None),
        physical_floor_frac=floor,
        user_cap_frac=BATTERY_MAX_SOC_PERCENT / 100.0,
    )
    return {
        "value": round(resolved.frac * 100.0, 1),
        "source": resolved.source,
        "confidence": resolved.confidence,
    }


_LEARNER_SOURCES = ("learned", "last_trusted")


def _learner_entry(
    source: Any, confidence: Any = None, age_days: Any = None
) -> dict[str, Any]:
    """One learner as ``{source, confidence, last_trusted_age_days}``.

    ``source`` is ``learned``, ``last_trusted`` or ``default``: any other
    resolution (override, configured, unconfirmed) reads as ``default``, because
    it is not a learned value. ``confidence`` and the age are ``None`` unless a
    finite number / whole days are known.
    """
    conf = (
        float(confidence)
        if isinstance(confidence, (int, float))
        and not isinstance(confidence, bool)
        and math.isfinite(confidence)
        else None
    )
    age = (
        age_days
        if isinstance(age_days, int) and not isinstance(age_days, bool)
        else None
    )
    return {
        "source": source if source in _LEARNER_SOURCES else "default",
        "confidence": conf,
        "last_trusted_age_days": age,
    }


def _safe_learner(build: Any) -> dict[str, Any]:
    """Run one learner's reader; missing or broken state gives ``None`` fields."""
    try:
        return build()
    except Exception:  # diagnostics must never fail on one learner
        return _learner_entry(None)


def _learners_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Source, confidence and last-trusted age per learner (read-only).

    Reuses the values the battery round-trip, capacity and reserve blocks
    already resolve. Learners without a last-trusted concept report
    ``last_trusted_age_days`` as ``None``.
    """

    def round_trip() -> dict[str, Any]:
        res = resolve_coordinator_efficiency(coordinator)
        return _learner_entry(res.source, res.confidence, res.age_days)

    def capacity() -> dict[str, Any]:
        block = _battery_capacity_report(coordinator)
        return _learner_entry(block["source"], block["confidence"])

    def reserve() -> dict[str, Any]:
        block = _learned_reserve_report(coordinator)
        return _learner_entry(block["source"], block["confidence"])

    def cop() -> dict[str, Any]:
        status = _cop_status(coordinator)
        return _learner_entry("learned" if status != "default" else "default")

    def sigma() -> dict[str, Any]:
        return _learner_entry(_sigma_source(coordinator))

    return {
        "battery_round_trip": _safe_learner(round_trip),
        "battery_capacity": _safe_learner(capacity),
        "emergency_reserve_normal": _safe_learner(reserve),
        "heat_pump_cop": _safe_learner(cop),
        "forecast_sigma": _safe_learner(sigma),
    }


def _measurement_source_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Chosen measurement source per flow as ``{value, source, confidence}``.

    Read-only. ``source`` is ``primary`` unless an alternative sensor is
    configured and resolved; ``confidence`` is the selector's (``None`` while it
    has not judged yet). Entity ids are not exported.
    """
    config = getattr(coordinator, "config", None)
    resolution = getattr(coordinator, "source_resolution", None) or {}
    report: dict[str, Any] = {}
    for flow in ("grid", "pv"):
        entity = coordinator.resolved_entity(flow)
        res = resolution.get(flow)
        has_alt = bool(getattr(config, f"{flow}_power_alt_entity", None))
        report[flow] = {
            "value": coordinator.read_power_w(entity) if entity else None,
            "source": res.source if res is not None else "primary",
            "confidence": None if res is None else res.confidence,
            "mode": res.mode if res is not None else None,
            "alternative_configured": has_alt,
        }
    return report


def _configured_boiler_power_kw(options: Any) -> float | None:
    """Configured boiler maximum (kW), ``None`` when missing or invalid."""
    value = options.get(CONF_BOILER_POWER_MAX_KW, DEFAULT_BOILER_POWER_MAX_KW)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def _boiler_power_levels_report(
    state: Any, configured_kw: float | None = None
) -> dict[str, Any]:
    """Learned boiler heat-pump and element level (kW) with quarter counts.

    With ``configured_kw`` it adds the configured maximum against the measured
    element peak and a text advice line (the setting is never changed). It also
    adds ``effective_kw`` and ``source`` (``learned_peak`` or ``option``), the
    value the planner derives; the legionella reachability fallback only exists
    during a plan, so it is not reflected here (see ``element_peak_cap_dropped``).
    """
    raw = (
        state.extra.get("boiler_power_levels")
        if isinstance(state, LearnedState)
        else None
    )
    raw = raw if isinstance(raw, dict) else {}
    report = {
        key: raw.get(key)
        for key in (
            "heat_pump_kw",
            "element_kw",
            "heat_pump_quarters",
            "element_quarters",
            "element_peak_kw",
            "quarters_seen",
            "quarters_above_split",
            "days_seen",
        )
    }
    peak_value = report["element_peak_kw"]
    if not raw:
        report["element_peak_reason"] = "no_boiler_series"
    elif isinstance(peak_value, (int, float)) and not isinstance(peak_value, bool):
        report["element_peak_reason"] = "learned"
    else:
        report["element_peak_reason"] = "no_quarter_above_split"
    if configured_kw is not None:
        peak = report["element_peak_kw"]
        measured = (
            float(peak)
            if isinstance(peak, (int, float))
            and not isinstance(peak, bool)
            and math.isfinite(peak)
            and peak > 0
            else None
        )
        report["configured_max_kw"] = configured_kw
        report["measured_max_kw"] = measured
        hp = report["heat_pump_kw"]
        hp_kw = (
            float(hp)
            if isinstance(hp, (int, float)) and not isinstance(hp, bool)
            else None
        )
        effective = effective_boiler_power(configured_kw, measured, hp_kw)
        learned = effective < configured_kw
        report["effective_kw"] = effective
        report["source"] = "learned_peak" if learned else "option"
        if learned:
            report["advice"] = (
                f"The measured element peak ({measured:g} kW) is below the "
                f"configured maximum ({configured_kw:g} kW): planning uses the "
                "measured value. The measured value is a quarter-hour average, so "
                "the instantaneous peak can be higher: do not lower the setting "
                "to it."
            )
        elif measured is None:
            report["advice"] = "No measured element peak yet: the setting is used."
        elif measured >= configured_kw:
            report["advice"] = (
                f"The configured maximum ({configured_kw:g} kW) is at or below "
                f"the measured element peak ({measured:g} kW): the setting is used."
            )
        else:
            report["advice"] = (
                f"The measured element peak ({measured:g} kW) is at or below the "
                "learned heat-pump level, so it is not treated as the element: "
                f"the setting ({configured_kw:g} kW) is used."
            )
    return report


def _boiler_thermal_report(state: Any) -> dict[str, Any]:
    """Learned boiler heat-up rate and standing loss with counts and confidence."""
    raw = (
        state.extra.get(BOILER_THERMAL_KEY) if isinstance(state, LearnedState) else None
    )
    raw = raw if isinstance(raw, dict) else {}
    return {
        key: raw.get(key)
        for key in (
            "heat_kwh_el_per_k",
            "loss_per_step",
            "heating_episodes",
            "idle_stretches",
            "idle_transitions",
            "heat_confidence",
            "loss_confidence",
        )
    }


def _boiler_heatup_bands_report(state: Any) -> dict[str, Any]:
    """Learned heat-up kWh per K for the low and high tank temperature band."""
    raw = (
        state.extra.get(BOILER_HEATUP_BANDS_KEY)
        if isinstance(state, LearnedState)
        else None
    )
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {"split_c": raw.get("split_c")}
    for name in ("low", "high"):
        band = raw.get(name)
        band = band if isinstance(band, dict) else {}
        out[name] = {
            key: band.get(key)
            for key in ("heat_kwh_el_per_k", "episodes", "confidence")
        }
    return out


def _device_demand_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Learned daily energy per device role, with the resolved boiler and EV value.

    Each entry carries ``kwh_per_day`` (kWh per day), ``unit`` (``"kWh/day"``),
    ``source`` and ``confidence``; ``value`` is a deprecated alias of
    ``kwh_per_day``. Shares are the
    learner's own and never sum above 1; ``resolved`` is what an override, the
    learned value or the default gives.
    """
    state = getattr(coordinator, "ems_learned", None)
    raw = state.extra.get("device_demand") if isinstance(state, LearnedState) else None
    learned: dict[str, Any] = raw if isinstance(raw, dict) else {}
    config = getattr(coordinator, "config", None)
    overrides = {
        "boiler": getattr(config, "boiler_kwh_day_override", None),
        "ev": getattr(config, "ev_kwh_day_override", None),
    }
    devices: dict[str, Any] = {}
    resolved: dict[str, Any] = {}
    for role, entry in sorted(learned.items()):
        if not isinstance(entry, dict):
            continue
        devices[role] = {
            "kwh_per_day": entry.get("kwh_per_day"),
            "unit": "kWh/day",
            "value": entry.get("kwh_per_day"),
            "source": "learned" if entry.get("kwh_per_day") is not None else "none",
            "confidence": entry.get("confidence"),
            "share_of_house_load": entry.get("share_of_house_load"),
        }
    for role, override in overrides.items():
        entry = learned.get(role)
        entry = entry if isinstance(entry, dict) else {}
        res = resolve_device_demand(
            role, override, entry.get("kwh_per_day"), entry.get("confidence")
        )
        resolved[role] = {
            "kwh_per_day": round(res.value, 3),
            "unit": "kWh/day",
            "value": round(res.value, 3),
            "source": res.source,
            "confidence": res.confidence,
        }
    shares = [
        d["share_of_house_load"]
        for d in devices.values()
        if isinstance(d["share_of_house_load"], (int, float))
    ]
    return {
        "devices": devices,
        "resolved": resolved,
        "share_sum": round(min(1.0, sum(shares)), 4),
        # Why a device is or is not planned: ``no_temperature_signal`` means
        # planning is on but no real tank reading exists; airco states are
        # off, no_outdoor_signal, no_indoor_signal and active.
        "planning_state": {
            "boiler": boiler_planning_state(coordinator, entry_options(coordinator)),
            "airco": airco_planning_state(coordinator, entry_options(coordinator)),
        },
        "boiler_legionella": boiler_legionella_report(
            coordinator, entry_options(coordinator)
        ),
        "boiler_power_levels": _boiler_power_levels_report(
            state, _configured_boiler_power_kw(entry_options(coordinator))
        ),
        "boiler_thermal": _boiler_thermal_report(state),
        "boiler_heatup_bands": _boiler_heatup_bands_report(state),
        "role_sources_unmapped": list(getattr(coordinator, "_role_unmapped", ())),
        "boiler_role": boiler_role_evidence(
            _store_records(coordinator),
            getattr(coordinator, "_role_entities", None),
            int(MIN_DAYS),
            isinstance(learned.get("boiler"), dict)
            and learned["boiler"].get("kwh_per_day") is not None,
        ),
    }


def _store_records(coordinator: AlphaEmsCoordinator) -> list[Any]:
    """Return the stored day records, empty when the store is unavailable."""
    days = getattr(getattr(coordinator, "store", None), "days", None)
    return list(days.values()) if isinstance(days, dict) else []


def _pv_cloud_shadow(history: Any, today: date) -> dict[str, Any]:
    """Shadow block: clear/cloudy ratio per day part beside the live series.

    Rebuilt on demand from the stored PV snapshots and outcomes; nothing is
    stored and nothing is read by planning. Any failure gives
    ``status: unavailable`` and never raises.
    """
    note = (
        "shadow only: the ratio is learned per day class and day part from closed "
        "days and never feeds planning. live_kwh is the stored issued series "
        "(before the live corrections), the series the ratio would scale"
    )
    try:
        days: list[dict[str, Any]] = []
        last_day: date | None = None
        for day in sorted(d for d in history.days if d < today):
            snapshot = history.latest_pv_snapshot(day)
            outcome = history.pv_outcome(day)
            if snapshot is None or outcome is None or not snapshot.available:
                continue
            last_day = day
            days.append(
                {
                    "predicted": snapshot.predicted,
                    "actual": outcome.actual,
                    "status": outcome.status,
                    "daylight": snapshot.daylight,
                }
            )
        block = cloud_shadow_block(days)
        block["target_day"] = (today - timedelta(days=1)).isoformat()
        if last_day != today - timedelta(days=1):
            block["yesterday"] = None  # the last closed day is older
        return {**block, "status": "ok", "note": note}
    except Exception as err:  # a diagnostics block never raises
        return {"status": "unavailable", "reason": str(err), "note": note}


async def _pv_site_shadow(
    hass: Any, facts: SolcastFacts | None, today: date, tz: Any
) -> dict[str, Any]:
    """Shadow block: forecast kWh per Solcast site and day part (today only).

    Reads through ``read_forecast`` (one attempt per site) and never touches the
    live series. Any failure gives ``status: unavailable`` and never raises.
    """
    note = (
        "shadow only: per-site forecast kWh by day part and each site's share; "
        "no per-site correction is learned because only the all-site actual exists"
    )
    try:
        if facts is None or not facts.sites:
            return {
                "site_split_per_roof": "unknown",
                "sites": [],
                "status": "unavailable",
                "reason": "no sites known",
                "note": note,
            }
        sites = list(facts.sites)[:MAX_PV_SITES_REPORTED]
        start = utc_midnight(today, tz)
        end = utc_midnight(today + timedelta(days=1), tz)
        count = expected_quarters_for(today, tz)
        starts = [
            (start + timedelta(minutes=15 * i)).astimezone(tz) for i in range(count)
        ]
        collected: list[dict[str, Any]] = []
        for site in sites:
            query = await read_forecast(
                hass, start=start, end=end, site_id=site.resource_id
            )
            if query.failed:
                raise RuntimeError(f"read failed for site {site.resource_id}")
            forecast = build_site_forecast(
                [(site.resource_id, list(query.rows))],
                target_day=today,
                tz_key=str(tz),
                interval_count=count,
                index_of=lambda ts: index_for_start_utc(today, ts, tz),
            )
            collected.append(
                {
                    "site_id": site.resource_id,
                    "azimuth": site.azimuth,
                    "tilt": site.tilt,
                    "capacity_kw": site.capacity_kw,
                    "kwh": site_day_part_kwh(forecast.intervals, starts),
                }
            )
        return {
            "site_split_per_roof": site_split_verdict([s.azimuth for s in sites]),
            "sites": site_rows_block(collected),
            "status": "ok",
            "note": note,
        }
    except Exception as err:
        return {
            "site_split_per_roof": "unknown",
            "sites": [],
            "status": "unavailable",
            "reason": f"{type(err).__name__}: {err}"[:200],
            "note": note,
        }


def _pv_site_report(
    facts: SolcastFacts | None, selected: tuple[str, ...]
) -> dict[str, Any]:
    """Return what is known about the rooftop sites, bounded."""
    if facts is None:
        return {
            "discovered": None,
            "note": (
                "the source's own diagnostic could not be read this refresh, so "
                "nothing is claimed about which sites exist"
            ),
        }

    known = {site.resource_id for site in facts.sites}
    listed = sorted(facts.sites, key=lambda site: site.name.lower())
    return {
        "discovered": len(facts.sites),
        "selected": len(selected),
        "sites": [site.as_dict() for site in listed[:MAX_PV_SITES_REPORTED]],
        "sites_not_listed": max(0, len(listed) - MAX_PV_SITES_REPORTED),
        "selected_ids": list(selected[:MAX_PV_SITES_REPORTED]),
        # Declared but no longer offered by the source. Reported rather than
        # dropped: a declaration must not narrow itself because of an outage.
        "selected_but_missing": sorted(set(selected) - known)[:MAX_PV_SITES_REPORTED],
        # Present in the account and deliberately not part of this installation.
        "available_but_not_selected": sorted(known - set(selected))[
            :MAX_PV_SITES_REPORTED
        ],
        "excluded_by_source": list(facts.excluded_sites[:MAX_PV_SITES_REPORTED]),
        "question_asked": (
            "which rooftop sites belong to this installation, and nothing else. "
            "the user is never asked which site is AC- or DC-coupled, or which "
            "feeds the hybrid: that is not reliably knowable to them, and a "
            "guessed topology recorded as fact would be worse than the declared "
            "unknown stored instead"
        ),
    }


def _pv_forecast_report(forecast: PvForecast | None) -> dict[str, Any]:
    """Return one day's forecast state, counts only."""
    if forecast is None:
        return {"available": False, "unavailable_reason": "not_evaluated"}
    payload = forecast.as_dict()
    payload["percentiles_available"] = bool(
        [value for value in forecast.p10 if value is not None]
    )
    return payload


def _price_report(forecast: PriceForecast | None) -> dict[str, Any]:
    """Return one day's price series as counts, edges and status.

    Never the series itself. A day is ninety-six intervals and the payload is
    capped at sixteen list entries, so printing prices here would be truncated
    into something misleading rather than merely large.
    """
    if forecast is None:
        return {"available": False, "unavailable_reason": REASON_NOT_BUILT}
    return forecast.as_dict()


def _price_evidence_report(history: Any, today: date) -> dict[str, Any]:
    """Return what price evidence has been recorded, without the arrays."""
    yesterday = today - timedelta(days=1)
    latest = history.latest_price_snapshot(today)
    return {
        "issuances_today": len(history.price_snapshots(today)),
        "issuances_yesterday": len(history.price_snapshots(yesterday)),
        "latest_issued_at": (None if latest is None else latest.issued_at.isoformat()),
        "latest_intervals_known": None if latest is None else latest.intervals_known,
        "latest_flags": [] if latest is None else list(latest.flags),
        "mapping_version": PRICE_MAPPING_VERSION,
        "note": (
            "issuances are change-triggered by content fingerprint, so a day "
            "with one entry means the series has not changed since it was first "
            "read -- not that recording failed. there is deliberately no outcome "
            "half: a price has no 'what actually happened' to be scored against"
        ),
    }


def _price_derived_report(
    hass: HomeAssistant, capability: FrankCapability
) -> dict[str, Any]:
    """Return the source's own derived figures, labelled as context.

    Reported so a reader can see them, and **never** consumed. The cheap and
    expensive zones are computed from margins configured on the *source's* entry,
    and the optimal-period entities are a precomputed answer to a question that
    needs load, generation, state of charge, efficiency, limits and reserve to
    answer honestly. Treating either as input would make this integration's
    behaviour depend on another integration's settings.
    """
    current_import, current_export = read_current_prices(hass, capability)
    return {
        "current_import_eur_kwh": current_import,
        "current_export_eur_kwh": current_export,
        "note": (
            "the source's own current-interval figures, read only to cross-check "
            "the normalised series against what the user can see. a disagreement "
            "is recorded as contract drift and never overrides the series"
        ),
        "zones_and_optimal_periods": (
            "not read. those entities are derived from margins configured on the "
            "source's entry, so consuming them would make this integration's "
            "behaviour depend on somebody else's thresholds"
        ),
    }


def _pv_evidence_report(history: Any, today: date) -> dict[str, Any]:
    """Return the stored forecast-versus-actual evidence, derived on demand.

    The metrics are recomputed from the two stored sides rather than stored, which
    is the rule the load-side metrics already follow: a stored statistic is a
    second source of truth, and the first time it disagreed with the arrays beside
    it, it is the stored one that would be believed.
    """
    yesterday = today - timedelta(days=1)
    snapshot = history.latest_pv_snapshot(yesterday)
    outcome = history.pv_outcome(yesterday)
    return {
        "target_day": yesterday.isoformat(),
        "snapshots_today": len(history.pv_snapshots(today)),
        "snapshots_yesterday": len(history.pv_snapshots(yesterday)),
        "issued_total_kwh": None if snapshot is None else snapshot.total_kwh,
        "comparison": pv_error_metrics(snapshot, outcome),
        "adaptive_correction": (
            "the Phase 5 recorder (snapshots and outcomes) computes no correction "
            "of its own. the live PV series is corrected elsewhere: first by the "
            "learned day-part factor, then by the bias factor. comparison scores "
            "the RAW issued series, before those corrections"
        ),
    }


def _pv_actual_report(record: DayRecord | None, elapsed: int) -> dict[str, Any]:
    """Return how much measured generation today has, and how complete it is."""
    if record is None:
        return {"intervals_recorded": 0, "total_kwh": 0.0}
    covered = max(1, elapsed)
    return {
        "intervals_recorded": record.pv_sample_count,
        "total_kwh": record.pv_total_kwh,
        "coverage_so_far": _fraction(record.pv_sample_count, covered),
        "note": (
            "measured generation, integrated on the same machinery as house "
            "load and subject to the same coverage threshold. a missing interval "
            "is missing, never zero"
        ),
    }


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).isoformat()


def forecast_error_trend_diagnostics(coordinator: Any) -> dict[str, Any]:
    """Per quantity: active forecaster, forecaster ids and sample counts only.

    No raw series, no weekly rows, no per-day buckets: just enough to see that
    the trend is filling and which forecaster is in charge.
    """
    trend = getattr(coordinator, "forecast_error_trend", None)
    if trend is None:
        return {"active": {}, "quantities": {}}
    try:
        summary = trend.summary(dt_util.now())
    except Exception:
        return {"active": {}, "quantities": {}}
    quantities: dict[str, Any] = {}
    for quantity, per in summary["quantities"].items():
        quantities[quantity] = {
            fid: {
                span: (
                    None
                    if not entry[span]
                    else {
                        "mae_kwh": round(entry[span]["mae"], 3),
                        "samples": entry[span]["n"],
                        "days": entry[span].get("days"),
                        "span_days": entry[span].get("span_days"),
                    }
                )
                for span in ("24h", "7d", "30d")
            }
            | {"weeks": len(entry["weekly"])}
            for fid, entry in per.items()
        }
    return {
        "active": dict(summary["active"]),
        "basis": (
            "champion error trend: MAE in kWh per quarter hour of the "
            "scored forecaster, over the stored days inside each window "
            "(days and span_days give the real coverage); the load "
            "quantity is the base load without roles"
        ),
        "quantities": quantities,
    }


def evidence_store_diagnostics(coordinator: Any) -> dict[str, Any]:
    """Counts of the evidence store: partitions, read-only partitions, sections.

    Counts only; no stored values. Never raises.
    """
    store = getattr(coordinator, "evidence_store", None)
    try:
        counts = dict(store.counts())
        runner = getattr(coordinator, "ems_shadow", None)
        counts["sections_written"] = int(
            getattr(runner, "evidence_sections_written", 0)
        )
        counts["evaluation_days"] = store.section_count("evaluation")
        counts["regret_days"] = store.section_count("regret")
        counts.update(findings_counts(store.section_payloads(SECTION_FINDINGS)))
        counts["quarters_recorded"] = int(
            getattr(runner, "evidence_quarters_recorded", 0)
        )
        counts["quarters_filled"] = int(getattr(runner, "evidence_quarters_filled", 0))
        return counts
    except Exception:
        reason = "evidence store not available"
        return dict.fromkeys(
            (
                "partitions",
                "read_only_partitions",
                "sections",
                "refused",
                "sections_written",
                "evaluation_days",
                "regret_days",
                "findings_quarter",
                "findings_day",
                "quarters_recorded",
                "quarters_filled",
            ),
            f"not computed: {reason}",
        )


_PLAN_INPUT_LATEST_KEYS = (
    "t",
    "soc0_kwh",
    "wear_eur_per_dc_kwh",
    "hold_threshold_eur_kwh",
    "hurdle_eur_kwh",
    "min_charge_net_benefit_eur",
    "export_margin_eur_kwh",
)


def plan_inputs_diagnostics(coordinator: Any) -> dict[str, Any]:
    """Bounded summary of the stored plan-input records: counts and scalars.

    Never the series: ``latest`` holds scalars only. Never raises; a reason
    string when the store is not available.
    """
    try:
        store = getattr(coordinator, "evidence_store", None)
        records: list[dict[str, Any]] = []
        days_with_records = 0
        for day in store.days():
            section = (store.get_day(day) or {}).get("plan_inputs") or {}
            rows = [r for r in section.get("records") or [] if isinstance(r, dict)]
            if rows:
                days_with_records += 1
                records.extend(rows)
        runner = getattr(coordinator, "ems_shadow", None)
        block: dict[str, Any] = {
            "retained_records": len(records),
            "days": days_with_records,
            "oldest": records[0].get("t") if records else None,
            "newest": records[-1].get("t") if records else None,
            "approx_bytes": len(json.dumps(records, separators=(",", ":"))),
            "steps_per_record": records[-1].get("steps") if records else None,
            "last_trigger": records[-1].get("trigger") if records else None,
            "written": int(getattr(runner, "plan_inputs_written", 0)),
            "refused": int(getattr(runner, "plan_inputs_refused", 0)),
        }
        if records:
            block["latest"] = {
                k: (
                    v if not isinstance(v := records[-1].get(k), (list, dict)) else None
                )
                for k in _PLAN_INPUT_LATEST_KEYS
            }
        return block
    except Exception:
        return {"reason": "not computed: plan inputs not available"}


def forecast_archive_diagnostics(coordinator: Any) -> dict[str, Any]:
    """Bounded export summary of the plan-input archive: scalars, one short list.

    ``latest_quarters`` (at most 96 rows) is the only series. Never raises; a
    reason string when the store is not available.
    """
    try:
        store = getattr(coordinator, "evidence_store", None)
        if store is None:
            return {"reason": "not computed: evidence store not available"}
        records: list[dict[str, Any]] = []
        days = 0
        for day in store.days():
            section = (store.get_day(day) or {}).get("plan_inputs") or {}
            rows = [r for r in section.get("records") or [] if isinstance(r, dict)]
            if rows:
                days += 1
                records.extend(rows)
        schema_counts: dict[str, int] = {}
        for rec in records:
            key = str(rec.get("v") or 1)
            schema_counts[key] = schema_counts.get(key, 0) + 1
        latest = records[-1] if records else None
        quarters: list[dict[str, Any]] = []
        published = estimated = unknown = temp_known = temp_missing = 0
        if latest is not None:
            starts = _plan_input_quarter_starts(latest)
            for i, row in enumerate(latest.get("rows") or []):
                market = row_value(latest, row, "market_price")
                flag = row_value(latest, row, "price_estimated")
                temp = row_value(latest, row, "temperature_c")
                if flag == 1:
                    estimated += 1
                elif flag == 0:
                    published += 1
                else:
                    unknown += 1
                if temp is None:
                    temp_missing += 1
                else:
                    temp_known += 1
                if len(quarters) < _FORECAST_ARCHIVE_MAX_QUARTERS:
                    quarters.append(
                        {
                            "start": starts[i] if i < len(starts) else None,
                            "price": row_value(latest, row, "import"),
                            "market": market,
                            "estimated": None if flag is None else bool(flag),
                            "temperature_c": temp,
                        }
                    )
        return {
            "retention_days": PLAN_INPUTS_RETENTION_DAYS,
            "max_records_per_day": PLAN_INPUTS_MAX_PER_DAY,
            "max_bytes_per_day": PLAN_INPUTS_MAX_BYTES_PER_DAY,
            "days": days,
            "records": len(records),
            "approx_bytes": len(json.dumps(records, separators=(",", ":"))),
            "oldest": records[0].get("t") if records else None,
            "newest": records[-1].get("t") if records else None,
            "schema_counts": schema_counts,
            "price_estimated_quarters": estimated,
            "price_published_quarters": published,
            "price_unknown_quarters": unknown,
            "temperature_known_quarters": temp_known,
            "temperature_missing_quarters": temp_missing,
            "refused_over_budget": int(getattr(store, "plan_inputs_refused", 0)),
            "latest_quarters": quarters,
        }
    except Exception:
        return {"reason": "not computed: forecast archive not available"}


_FORECAST_ARCHIVE_MAX_QUARTERS = 96
PRICE_ESTIMATE_CHECK_DAYS = 14


def _plan_input_quarter_starts(record: dict[str, Any]) -> list[str | None]:
    """ISO start of each row of a record (``start`` + step_h); [] if unknown."""
    try:
        start = datetime.fromisoformat(str(record["start"]))
        step = timedelta(hours=float(record.get("step_h") or 0.25))
        return [(start + i * step).isoformat() for i in range(len(record["rows"]))]
    except Exception:
        return []


def _load_scored_quarters(coordinator: Any) -> tuple[int, str | None]:
    """Scored quarters today and their day: the larger of the two accumulators.

    ``SCORE_KEY`` and ``TREND_DAY_KEY`` hold disjoint quarters and each path
    compares its own count with ``MIN_SCORED_STEPS``, so the larger one is
    reported, not the sum. Read-only; (0, None) when absent or unparsable.
    """
    best, day = 0, None
    extra = getattr(getattr(coordinator, "ems_learned", None), "extra", None)
    for key in (SCORE_KEY, TREND_DAY_KEY):
        try:
            acc = LoadScoreDay.from_dict(extra[key])
            champion = acc.scores_split()[0]
            n = int(champion.n) if champion is not None else 0
        except Exception:
            continue
        if n > best:
            best, day = n, acc.day.isoformat()
    return best, day


def runtime_store_diagnostics(coordinator: Any) -> dict[str, Any]:
    """Whether the runtime store was loaded at setup, and the load-trend samples.

    Counts only; no stored values. Also the scored load quarters of the day
    against the minimum a load trend sample needs. Never raises.
    """
    store = getattr(coordinator, "runtime_store", None)
    samples = 0
    try:
        trend = getattr(coordinator, "forecast_error_trend", None)
        load = {} if trend is None else trend.to_dict()["data"].get("load", {})
        samples = sum(
            int(row[0]) for entry in load.values() for row in entry["days"].values()
        )
    except Exception:
        samples = 0
    scored, scored_day = _load_scored_quarters(coordinator)
    return {
        "loaded": getattr(store, "loaded", None),
        "read_only": getattr(store, "read_only", None),
        "load_error_trend_samples": samples,
        "load_scored_quarters_today": scored,
        "load_scored_day": scored_day,
        "load_min_scored_quarters": MIN_SCORED_STEPS,
        "evidence": evidence_store_diagnostics(coordinator),
        "plan_inputs": plan_inputs_diagnostics(coordinator),
        "forecast_archive": forecast_archive_diagnostics(coordinator),
    }


def price_source_diagnostics(
    status: RefreshStatus | None,
    store: Any,
    *,
    sources: tuple[str, ...] = (),
    retention_days: int | None = None,
    backfill: Any = None,
) -> dict[str, Any]:
    """Return the own-price-source block, built from an explicit allow-list.

    Only plain, named fields are copied. The status object is never dumped and
    the entry options are never read, so a configured key cannot reach the
    output. Reads cached state only; it never triggers a fetch. Any field added
    here must be added deliberately: nothing redacts the block afterwards.
    """
    if store is None:
        return {"enabled": False}
    days = sorted(store.days())
    last_attempt: dict[str, dict[str, Any]] = {}
    plausibility: str | None = None
    record = None if status is None else status.last_plausibility
    if status is not None:
        for day_status in status.days:
            for source, ok, reason in day_status.attempts:
                last_attempt[source] = {
                    "ok": bool(ok),
                    "reason": reason,
                    "at": _iso(status.at),
                }
            if day_status.plausibility is not None:
                plausibility = day_status.plausibility
    if record is not None and plausibility in (None, "unchecked"):
        plausibility = record.status
    return {
        "enabled": True,
        "source_order": list(sources),
        "last_attempt": {source: last_attempt.get(source) for source in sources},
        "last_refresh_at": None if status is None else _iso(status.at),
        "next_attempt": (
            None
            if status is None or status.next_attempt is None
            else _iso(status.next_attempt)
        ),
        "stored_days": len(days),
        "stored_range": {
            "first": days[0].isoformat() if days else None,
            "last": days[-1].isoformat() if days else None,
        },
        "retention_days": retention_days,
        "last_plausibility": plausibility,
        "plausibility_compared_with": None if record is None else record.compared_with,
        "plausibility_checked_at": None if record is None else _iso(record.checked_at),
        "fetched_at": {day.isoformat(): _iso(store.fetched_at(day)) for day in days},
        **_backfill_block(backfill),
    }


def _backfill_block(backfill: Any) -> dict[str, Any]:
    return {
        "backfilled_days": getattr(backfill, "backfilled_days", 0),
        "backfill_last_run": _iso(getattr(backfill, "last_run", None)),
        "backfill_reason": getattr(backfill, "reason", None),
    }


def _price_source_report(coordinator: Any) -> dict[str, Any]:
    """Read the optional service and store off the coordinator."""
    service = getattr(coordinator, "price_service", None)
    store = getattr(coordinator, "price_store", None)
    if store is None:
        return {"enabled": False}
    if service is None:
        # The own source is off; the startup backfill still ran against the store.
        backfill = getattr(coordinator, "price_backfill", None)
        return {"enabled": False, **_backfill_block(backfill)}
    status = getattr(service, "last_status", None) or getattr(
        coordinator, "price_status", None
    )
    block = price_source_diagnostics(
        status,
        store,
        sources=tuple(getattr(service, "sources", ())),
        retention_days=getattr(store, "_retention_days", None),
        backfill=getattr(coordinator, "price_backfill", None),
    )
    block["fallback"] = _price_fallback_report(service)
    return block


def _price_watch_block(coordinator: Any) -> dict[str, Any]:
    """Aggregate the price watches: counters and timestamps, no price values."""
    watches = getattr(coordinator, "price_watches", None) or []
    parts = [w.diagnostics() for w in watches]
    seen = [p["last_price_update_seen_at"] for p in parts]
    seen = [x for x in seen if x]
    sigs = [p["last_signature"] for p in parts if p["last_signature"]]
    return {
        "last_price_update_seen_at": max(seen) if seen else None,
        "last_signature": ":".join(sigs) if sigs else None,
        "watched_entities": [e for p in parts for e in p["watched_entities"]],
        "events_seen": sum(p["events_seen"] for p in parts),
        "events_ignored_identical": sum(p["events_ignored_identical"] for p in parts),
    }


def _price_fallback_report(service: Any) -> dict[str, Any]:
    """Active source, per-source health and the bounded fallback history.

    Allow-listed fields only: source names, ISO timestamps, short reasons
    (the service already strips URLs and tokens from them).
    """
    health = getattr(service, "source_health", None) or ()
    history = getattr(service, "fallback_history", None) or ()
    return {
        "active_source": getattr(service, "active_source", None),
        "source_health": [
            {
                "source": h.source,
                "last_success": _iso(h.last_success),
                "last_failure": _iso(h.last_failure),
                "last_failure_reason": h.last_failure_reason,
                "consecutive_failures": h.consecutive_failures,
            }
            for h in health
        ],
        "history": [
            {
                "at": _iso(e.at),
                "kind": e.kind,
                "source": e.source,
                "previous": e.previous,
                "reason": e.reason,
            }
            for e in tuple(history)[-20:]
        ],
    }


async def _comparison_report(
    hass: HomeAssistant, coordinator: AlphaEmsCoordinator
) -> dict[str, Any]:
    """The compare_contracts report; empty with a reason when inputs are missing."""
    registry = await async_load_registry(hass)
    return build_comparison(coordinator, registry, dt_util.now().date())


def _installation_profile(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Redacted installation profile, or None while no workstream has set one."""
    profile = getattr(coordinator, "installation_profile", None)
    return None if profile is None else redacted_profile(profile, with_evidence=True)


#: Lower-cased substrings that mark an entry key as secret-like. Every key whose
#: name contains one of these is redacted in the ``entry`` block.
_ENTRY_REDACT_SUBSTRINGS: tuple[str, ...] = (
    "token",
    "password",
    "api_key",
    "secret",
    "email",
    "latitude",
    "longitude",
    "postcode",
)

#: Known secret-like keys, redacted even when the substring rule would not
#: catch a future rename. A floor, not the whole rule.
_ENTRY_REDACT_FLOOR: frozenset[str] = frozenset(
    {
        CONF_ENTSOE_TOKEN,
        CONF_EMERGENCY_LATITUDE,
        CONF_EMERGENCY_LONGITUDE,
        CONF_EMERGENCY_POSTCODE,
        CONF_EMERGENCY_KNMI_API_KEY,
    }
)


def _secret_like_keys(node: object) -> set[str]:
    """Return every key name in ``node`` (nested too) that looks secret-like."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if any(part in str(key).lower() for part in _ENTRY_REDACT_SUBSTRINGS):
                found.add(key)
            found |= _secret_like_keys(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            found |= _secret_like_keys(item)
    return found


def _entry_block(entry: AlphaEmsConfigEntry) -> dict[str, Any]:
    """Return the entry version and its redacted options and data.

    The migration backup may hold user-entered values, so its key is dropped
    entirely (a redacted key would still show its name). Secret-like keys are
    redacted but keep their name.
    """
    options = {
        key: value
        for key, value in dict(entry.options).items()
        if key != MIGRATION_BACKUP_KEY
    }
    data = {
        key: value
        for key, value in dict(entry.data).items()
        if key != MIGRATION_BACKUP_KEY
    }
    to_redact = (
        _ENTRY_REDACT_FLOOR | _secret_like_keys(options) | _secret_like_keys(data)
    )
    return {
        "version": entry.version,
        "minor_version": entry.minor_version,
        "options": async_redact_data(options, to_redact),
        "data": async_redact_data(data, to_redact),
    }


def _options_block(entry: AlphaEmsConfigEntry) -> dict[str, Any]:
    """Return the effective options: entry data merged with options, redacted.

    Options win over data. The merge reads the entry directly, so it also works
    when the entry is not loaded. The migration backup key is dropped (a
    redacted key would still show its name); secret-like keys are redacted and
    entity ids stay readable. A malformed entry yields ``{}`` instead of raising.
    """
    try:
        merged = {
            key: value
            for key, value in {**dict(entry.data), **dict(entry.options)}.items()
            if key != MIGRATION_BACKUP_KEY
        }
        to_redact = _ENTRY_REDACT_FLOOR | _secret_like_keys(merged)
        return async_redact_data(merged, to_redact)
    except (TypeError, ValueError, AttributeError):
        return {}


def _price_source_in_use(leading: Mapping[date, str]) -> str:
    """Name the price source the EMS uses: one source, ``mixed`` or ``none``."""
    sources = set(leading.values())
    if not sources:
        return "none"
    if len(sources) == 1:
        return next(iter(sources))
    return "mixed"


_WEAR_FORMULA = (
    "average = (investment - subsidy) * (1 - residual_value_percent / 100)"
    " / (warranty_cycles * capacity_kwh); "
    "wear = max(base x marginal_factor(cpy_est), floor), in EUR per DC kWh discharged"
)


_WEAR_VALUE_UNIT = "eur_per_kwh_discharged_dc"


def _unsealed_finance_days_detail(coordinator: Any) -> dict[str, Any]:
    """Why no finance day is sealed: per-day reasons and the last pass's refusal.

    Read-only. Shown only beside the empty-store message, so a block with sealed
    days keeps its shape. Each part is ``None``/empty when the coordinator cannot
    state it.
    """
    detail: dict[str, Any] = {
        "unsealed_by_reason": {},
        "unsealed_days": [],
        "seal_pass_blocked_reason": None,
    }
    reasons_fn = getattr(coordinator, "unsealed_day_reasons", None)
    if callable(reasons_fn):
        try:
            reasons = reasons_fn(dt_util.now().date())
            detail["unsealed_by_reason"] = dict(reasons.get("unsealed_by_reason", {}))
            detail["unsealed_days"] = [
                {"day": item.get("d"), "reason": item.get("r")}
                for item in reasons.get("unsealed_recent", [])
            ]
        except Exception:
            pass
    report_fn = getattr(coordinator, "_seal_pass_report", None)
    if callable(report_fn):
        with contextlib.suppress(Exception):
            detail["seal_pass_blocked_reason"] = report_fn().get(
                "seal_pass_blocked_reason"
            )
    return detail


_NO_QUARTERS: dict[str, None] = {
    "quarters": None,
    "quarters_expected": None,
    "quarters_missing": None,
}


def _issued_plan_state(coordinator: Any, day: Any) -> dict[str, Any]:
    """What the regret step finds in the stored ``plans`` section of ``day``.

    ``state`` is ``present`` (with the count of quarters holding a planned
    battery value), ``no_quarters``, ``no_plans_section``, ``no_evidence_day`` or
    ``evidence_store_unavailable``. ``quarters_expected`` is the quarters of the
    local day (96, 92 or 100) and ``quarters_missing`` the quarters without a
    stored plan value; both are ``None`` when ``quarters`` is ``None``.
    Read-only and total.
    """
    store = getattr(coordinator, "evidence_store", None)
    if store is None:
        return {"state": "evidence_store_unavailable", **_NO_QUARTERS}
    try:
        sections = store.get_day(str(day))
    except Exception:
        return {"state": "evidence_store_unavailable", **_NO_QUARTERS}
    if not isinstance(sections, dict):
        return {"state": "no_evidence_day", **_NO_QUARTERS}
    plans = sections.get("plans")
    if not isinstance(plans, dict):
        return {"state": "no_plans_section", **_NO_QUARTERS}
    quarters = plans.get("quarters")
    count = (
        sum(
            1
            for entry in quarters.values()
            if isinstance(entry, dict)
            and isinstance(entry.get("planned_battery_kwh"), dict)
            and entry["planned_battery_kwh"].get("value") is not None
        )
        if isinstance(quarters, dict)
        else 0
    )
    try:
        expected: int | None = quarters_in_day(date.fromisoformat(str(day)))
    except ValueError:
        expected = None
    return {
        "state": "present" if count else "no_quarters",
        "quarters": count,
        "quarters_expected": expected,
        "quarters_missing": None if expected is None else max(0, expected - count),
    }


def _issued_coverage_figures(store: Any, day: Any) -> dict[str, Any]:
    """``issued_filled_quarters`` and ``issued_coverage`` of the stored regret.

    Both are ``None`` unless the gap-tolerant replay was on when the day closed.
    Read-only and total.
    """
    figures: dict[str, Any] = {"issued_filled_quarters": None, "issued_coverage": None}
    try:
        regret = (store.get_day(str(day)) or {}).get("regret")
    except Exception:
        return figures
    if isinstance(regret, dict):
        for key in figures:
            value = regret.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                figures[key] = value
    return figures


def _missing_planned_cost_input(store: Any, day: Any) -> str:
    """Name the input a day without ``planned_net_cost_eur`` lacks (observed only).

    ``regret_record_absent`` (no stored regret), ``issued_step_failed`` (the
    ``issued`` step has no value and a failure reason), ``split_not_computed``
    (no value, no named failure, split not computed), ``window_mismatch`` (only
    when the stored failure reason says so) and ``row_not_completed`` (the
    ``issued`` step holds a value but the row stayed null). ``unknown`` only when
    the store read raises or no rule matches. Read-only and total.
    """
    try:
        regret = (store.get_day(str(day)) or {}).get("regret")
    except Exception:
        return "unknown"
    if not isinstance(regret, dict):
        return "regret_record_absent"
    steps = regret.get("steps")
    step = steps.get("issued") if isinstance(steps, dict) else None
    value = step.get("value") if isinstance(step, dict) else None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return "row_not_completed"
    failures = regret.get("failure_reasons")
    failure = failures.get("issued") if isinstance(failures, dict) else None
    if failure == "window_mismatch":
        return "window_mismatch"
    if failure:
        return "issued_step_failed"
    if regret.get("split") != "computed":
        return "split_not_computed"
    return "unknown"


def _issued_failure_reason(store: Any, day: Any) -> str | None:
    """The stored ``failure_reasons.issued`` string of a day, else ``None``. Total."""
    try:
        regret = (store.get_day(str(day)) or {}).get("regret")
    except Exception:
        return None
    failures = regret.get("failure_reasons") if isinstance(regret, dict) else None
    failure = failures.get("issued") if isinstance(failures, dict) else None
    return str(failure) if failure else None


def _planned_cost_diagnosis(
    coordinator: Any, rows: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Per sealed day why ``planned_net_cost_eur`` is or is not set, plus counts.

    ``planned_cost_reason`` is ``None`` when the day has a value, else the stored
    reason (``unrecorded`` when the row holds none). The counts key is the reason,
    or ``has_value``. Each entry also carries the issued-plan state the regret
    step reads and, with the gap-tolerant option on, ``issued_filled_quarters``
    and ``issued_coverage`` of the stored regret (``issued_coverage_below_min``
    is then a possible reason). ``missing_input`` names the missing input of a day
    without a value (``None`` otherwise), ``issued_failure_reason`` the stored
    failure reason of the issued step (``None`` when none) and ``previous_reason``
    the reason kept by the repair pass, when present.
    Read-only; changes no stored figure.
    """
    per_day: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    store = getattr(coordinator, "evidence_store", None)
    for row in rows:
        value = row.get("planned_net_cost_eur")
        reasons = row.get("reasons")
        reason = None
        if value is None:
            stored = (
                reasons.get("planned_net_cost_eur")
                if isinstance(reasons, dict)
                else None
            )
            reason = str(stored) if stored else "unrecorded"
        key = reason or "has_value"
        counts[key] = counts.get(key, 0) + 1
        entry: dict[str, Any] = {
            "day": row.get("date"),
            "planned_net_cost_eur": value,
            "planned_cost_reason": reason,
            "issued_plan": _issued_plan_state(coordinator, row.get("date")),
            **_issued_coverage_figures(store, row.get("date")),
            "missing_input": (
                None
                if value is not None
                else _missing_planned_cost_input(store, row.get("date"))
            ),
            "issued_failure_reason": (
                None
                if value is not None
                else _issued_failure_reason(store, row.get("date"))
            ),
        }
        previous = (
            reasons.get("planned_net_cost_eur_previous")
            if isinstance(reasons, dict)
            else None
        )
        if previous:
            entry["previous_reason"] = str(previous)
        per_day.append(entry)
    return per_day, counts


def _utilisation_block(rows: list[Any]) -> dict[str, Any]:
    """Utilisation windows (7/30 days, per regime) up to yesterday, stored rows only."""
    yesterday = dt_util.now().date() - timedelta(days=1)
    return rolling_utilisation(rows, yesterday, regime_of)


def _finance_days_block(coordinator: Any) -> dict[str, Any]:
    """The stored finance day rows and their week/month/year/version sums.

    Rows hold dates, numbers, the version and reason codes only. An absent or
    empty store gives no rows and a ``reason``.
    """
    block: dict[str, Any] = {
        "schema": FINANCE_DAY_SCHEMA,
        "retention_days": FINANCE_DAY_RETENTION_DAYS,
        "rows": [],
        "aggregates": {by: {} for by in AGGREGATE_BY},
        "reason": None,
        "seal_gap_days": [],
        "missing_days": [],
        "unfigured_days": [],
        "baseline_meter_basis_by_day": {},
        "return_levels": return_levels([]),
        "six_figures": six_figures([], regime_of),
        "correction_overlay": correction_overlay_block(coordinator),
        "utilisation": {"7d": {}, "30d": {}},
        "recurring_faults": recurring_faults([]),
        "planned_cost_by_day": [],
        "planned_cost_reason_counts": {},
        "periods": {"months": {}, "years": {}},
    }
    report_fn = getattr(coordinator, "_seal_pass_report", None)
    if callable(report_fn):
        with contextlib.suppress(Exception):
            block["seal_gap_days"] = list(
                report_fn().get("gap_days_sealed_last_pass") or []
            )
    # Meter basis of each sealed day's no-battery baseline (``p1``; ``None`` for
    # a day sealed before the P1 basis). Not a column of the finance day row.
    with contextlib.suppress(Exception):
        block["baseline_meter_basis_by_day"] = {
            d.date: getattr(d, "baseline_meter_basis", None)
            for d in coordinator.ems_shadow.net_return.sealed_days()[
                -FINANCE_DAY_RETENTION_DAYS:
            ]
        }
    store = getattr(coordinator, "finance_day_store", None)
    if store is None:
        block["reason"] = "finance day store not available"
        return block
    try:
        rows = store.rows()[-FINANCE_DAY_RETENTION_DAYS:]
    except Exception:
        block["reason"] = "finance day store could not be read"
        return block
    if not rows:
        block["reason"] = "no sealed finance days stored yet"
        block.update(_unsealed_finance_days_detail(coordinator))
        return block
    block["rows"] = rows
    with contextlib.suppress(Exception):
        block["periods"] = store.period_records()
    block["missing_days"] = missing_finance_days(rows)
    block["unfigured_days"] = unfigured_finance_days(rows)
    block["planned_cost_by_day"], block["planned_cost_reason_counts"] = (
        _planned_cost_diagnosis(coordinator, rows)
    )
    decoded = [d for d in map(decode_finance_row, rows) if d is not None]
    block["aggregates"] = {
        by: aggregate_finance_days(decoded, by) for by in AGGREGATE_BY
    }
    ledger_days: list[Any] = []
    with contextlib.suppress(Exception):
        ledger_days = list(coordinator.ems_shadow.net_return.sealed_days())
    overlay = getattr(coordinator, "correction_overlay", None)
    block["return_levels"] = return_levels(
        decoded, regime_of=regime_of, ledger_days=ledger_days, overlay=overlay
    )
    block["six_figures"] = six_figures(
        decoded, regime_of, today=dt_util.now().date(), overlay=overlay
    )
    block["utilisation"] = _utilisation_block(rows)
    gaps_by_day: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        for drow in coordinator.decision_day_store.rows():
            if isinstance(drow, dict) and isinstance(drow.get("gap_counts"), dict):
                gaps_by_day[str(drow.get("date"))] = drow["gap_counts"]
    hold_charge_by_day: dict[str, int] = {}
    gap_codes_by_day: dict[str, dict[str, int]] = {}
    with contextlib.suppress(Exception):
        evidence = coordinator.evidence_store
        for d in decoded:
            sections = evidence.get_day(d.date)
            n = charge_while_hold_quarters(sections)
            if n:
                hold_charge_by_day[d.date] = n
            codes = execution_gap_code_counts(sections)
            if codes:
                gap_codes_by_day[d.date] = codes
    block["recurring_faults"] = recurring_faults(
        decoded,
        gaps_by_day=gaps_by_day,
        hold_charge_by_day=hold_charge_by_day,
        gap_codes_by_day=gap_codes_by_day,
    )
    return block


def correction_overlay_block(coordinator: Any) -> dict[str, Any]:
    """Which days the correction overlay changes; record only, never raises."""
    try:
        overlay = getattr(coordinator, "correction_overlay", None) or {}
        return {
            "overlaid_days": overlaid_days(overlay),
            "entries": len(overlay),
            "reasons": list(getattr(coordinator, "correction_overlay_reasons", [])),
            "learner_trace": dict(
                getattr(coordinator, "learner_overlay_trace", None) or {}
            ),
        }
    except Exception:
        return {"overlaid_days": [], "entries": 0, "reasons": ["unreadable"]}


IMPORT_CHECK_DAYS = 7


def _import_num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


MONTH_FIGURE_DEFINITIONS = {
    "insight_net_month_eur": (
        "Realised import saving plus export gain minus wear over every step of "
        "the running month, with gap correction and without stored-value "
        "revaluation (net return accumulator)."
    ),
    "aggregate_net_result_eur": (
        "Sum of the stored day rows' net_result_eur of the month, over the days "
        "that have a value, including the stored-value revaluation."
    ),
}


def _month_figures_block(coordinator: Any, aggregates: Any) -> dict[str, Any]:
    """Both month figures side by side with their day sets (read-only).

    A missing side is ``None`` with a reason, never 0. Nothing is computed
    differently here: the values are read from the two existing paths.
    """
    now = dt_util.now()
    month_key = now.strftime("%Y-%m")
    out: dict[str, Any] = {
        "month": month_key,
        "insight_net_month_eur": None,
        "insight_days_covered": None,
        "insight_reason": None,
        "aggregate_net_result_eur": None,
        "aggregate_days_with_value": None,
        "aggregate_days_total": None,
        "aggregate_reason": None,
        "difference_eur": None,
        "difference_reason": None,
        "ledger_days_without_row": _ledger_days_without_row(coordinator, month_key),
        "field_days": {"actual": None, "without_battery": None, "net_result": None},
        "definitions": dict(MONTH_FIGURE_DEFINITIONS),
    }
    snapshot = getattr(coordinator, "insight", None)
    value = _import_num(getattr(snapshot, "net_month_eur", None))
    if value is None:
        out["insight_reason"] = "no insight month figure"
    else:
        out["insight_net_month_eur"] = value
    try:
        flows = coordinator.ems_shadow.net_return._flows
        out["insight_days_covered"] = len(
            {
                f.start.astimezone(now.tzinfo).strftime("%Y-%m-%d")
                for f in flows
                if f.start.astimezone(now.tzinfo).strftime("%Y-%m") == month_key
            }
        )
    except Exception:
        out["insight_days_covered"] = None
    group = (aggregates or {}).get("month", {}).get(month_key) if aggregates else None
    if not isinstance(group, dict):
        out["aggregate_reason"] = "no stored finance days in this month"
    else:
        days = group.get("field_days") or {}
        out["aggregate_days_total"] = group.get("days")
        out["aggregate_days_with_value"] = days.get("net_result_eur")
        out["field_days"] = {
            "actual": days.get("actual_net_cost_eur"),
            "without_battery": days.get("cost_without_battery_eur"),
            "net_result": days.get("net_result_eur"),
        }
        agg = _import_num(group.get("net_result_eur"))
        if agg is None:
            out["aggregate_reason"] = "no day with a net_result_eur value"
        else:
            out["aggregate_net_result_eur"] = agg
    if out["insight_net_month_eur"] is None or out["aggregate_net_result_eur"] is None:
        out["difference_reason"] = "one of the two figures is missing"
    else:
        out["difference_eur"] = round(
            out["aggregate_net_result_eur"] - out["insight_net_month_eur"], 6
        )
        out["difference_reason"] = _month_difference_reason(
            out["difference_eur"],
            out["insight_days_covered"],
            out["aggregate_days_with_value"],
        )
        missing = out["ledger_days_without_row"]
        if out["difference_eur"] != 0 and missing:
            named = ", ".join(
                f"{m['date']} ({m['net_result_eur']} EUR)" for m in missing
            )
            out["difference_reason"] = (
                f"ledger days without a finance row: {named}; "
                f"{out['difference_reason'] or ''}"
            ).rstrip("; ")
    return out


def _ledger_days_without_row(coordinator: Any, month_key: str) -> list[dict[str, Any]]:
    """Net-return ledger days of the month that have no finance row (read-only).

    Each entry is ``{"date", "net_result_eur"}`` (the ledger's day total).
    Empty when every ledger day has a row or the ledger cannot be read.
    """
    try:
        have = {str(r.get("date")) for r in coordinator.finance_day_store.rows()}
        ledger = coordinator.ems_shadow.net_return.sealed_days()
        return [
            {"date": d.date, "net_result_eur": round(float(d.total_eur), 6)}
            for d in ledger
            if str(d.date).startswith(month_key) and str(d.date) not in have
        ]
    except Exception:
        return []


def _month_difference_reason(
    difference_eur: float, insight_days: Any, aggregate_days: Any
) -> str | None:
    """Name what the block itself can show about a month figure gap (read-only).

    Only facts derivable from the block are stated; the revaluation part is
    not quantified, so no split is claimed.
    """
    if difference_eur == 0:
        return None
    if insight_days is None or aggregate_days is None:
        return (
            "day sets not comparable (a day count is unknown); the insight "
            "figure excludes stored-value revaluation, the aggregate includes it"
        )
    if insight_days != aggregate_days:
        return (
            f"day-count mismatch: insight covers {insight_days} days, "
            f"aggregate has {aggregate_days} days with a value"
        )
    return "stored-value revaluation and gap correction (not split further)"


def _import_check_quarters(sections: Any) -> dict[str, Any]:
    """Quarter coverage counts of one day from its ``quarter_history`` section.

    ``quarters_below_coverage`` counts quarters without a P1 integral (the
    quarter fell back to the sample mean or has no grid figure).
    ``largest_gap_quarter_index`` is the 0-based position (in quarter order) of
    the quarter whose P1 integral and sample mean differ most; an index only.
    """
    history = sections.get("quarter_history") if isinstance(sections, dict) else None
    quarters = history.get("quarters") if isinstance(history, dict) else None
    if isinstance(quarters, dict):
        quarters = list(quarters.values())
    if not isinstance(quarters, list) or not quarters:
        return {
            "quarters_total": None,
            "quarters_sampled": None,
            "quarters_below_coverage": None,
            "largest_gap_quarter_index": None,
            "largest_gap_quarter_kwh": None,
            "quarters_reason": "no_quarter_history",
        }
    sampled = below = 0
    best_index: int | None = None
    best_gap: float | None = None
    for index, entry in enumerate(quarters):
        entry = entry if isinstance(entry, dict) else {}
        samples = _import_num(entry.get("grid_net_samples"))
        if samples is not None and samples > 0:
            sampled += 1
        if entry.get("grid_net_source") != "p1_integral":
            below += 1
            continue
        integral = _import_num(entry.get("grid_net_kwh"))
        mean = _import_num(entry.get("grid_net_sample_mean_kwh"))
        if integral is not None and mean is not None:
            gap = abs(integral - mean)
            if best_gap is None or gap > best_gap:
                best_index, best_gap = index, gap
    return {
        "quarters_total": len(quarters),
        "quarters_sampled": sampled,
        "quarters_below_coverage": below,
        "largest_gap_quarter_index": best_index,
        "largest_gap_quarter_kwh": best_gap,
        "quarters_reason": None if best_index is not None else "no_p1_integral",
    }


def _import_independence(entry: dict[str, Any]) -> dict[str, Any]:
    """Whether the day's difference is an independent check of the row import.

    Independent only when at least one quarter was sampled and at least one
    quarter has a P1 integral (``grid_net_source == p1_integral``). Otherwise
    the row import is derived from the P1 counter and the difference is no
    cross-check. A measurement only; it names no cause.
    """
    total = entry.get("quarters_total")
    sampled = entry.get("quarters_sampled")
    below = entry.get("quarters_below_coverage")
    if total is None or sampled is None or below is None:
        reason: str | None = "no_quarter_history"
    elif sampled <= 0:
        reason = "no_sampled_quarters"
    elif below >= total:
        reason = "no_p1_integral"
    else:
        reason = None
    return {
        "independent_check": reason is None,
        "independent_check_reason": reason,
    }


def _import_counter_delta(
    pairs: Any, name: str, read_failed: bool
) -> tuple[float | None, str | None]:
    """``(delta_kwh, reason)`` of one counter of a ``day_counter_pairs`` result.

    The reason is None only when the delta is a number; never a 0 stand-in.
    """
    if read_failed:
        return None, "counter_read_failed"
    pair = (pairs or {}).get(name)
    if pair is None:
        return None, ((pairs or {}).get("reasons") or {}).get(name, "no_counter")
    delta = counter_delta(pair)
    return (delta, None) if delta is not None else (None, "no_counter")


async def _import_energy_check_block(
    coordinator: Any, finance_days: dict[str, Any]
) -> dict[str, Any]:
    """Measure the day row ``import_kwh`` against the P1 cumulative counter.

    A measurement, not a diagnosis: it names no cause. Per sealed day (last
    ``IMPORT_CHECK_DAYS``) it lists the row import, the P1 counter delta (hourly
    statistics, read only), their difference, the quarter coverage counts and
    the day's EV energy as a number, and the export side (``p1_export_delta_kwh``,
    ``row_export_kwh``, ``export_difference_kwh`` = row minus P1,
    ``export_reason``) from the same single counter read. A missing value is
    None with a reason, never 0. No entity ids or addresses. Never raises
    (except cancellation).
    """
    block: dict[str, Any] = {"days": [], "reason": None}
    try:
        decoded = [
            d for d in map(decode_finance_row, finance_days.get("rows") or []) if d
        ][-IMPORT_CHECK_DAYS:]
    except Exception:
        block["reason"] = "finance_rows_unreadable"
        return block
    if not decoded:
        block["reason"] = "no_finance_rows"
        return block
    store = getattr(coordinator, "evidence_store", None)
    for row in decoded:
        row_import = _import_num(getattr(row, "import_kwh", None))
        entry: dict[str, Any] = {
            "date": row.date,
            "row_import_kwh": row_import,
            "row_import_reason": None if row_import is not None else "no_row_value",
            "ev_kwh": _import_num(getattr(row, "ev_kwh", None)),
        }
        pairs: Any = None
        read_failed = False
        try:
            pairs = await day_counter_pairs(
                coordinator.hass, coordinator, date.fromisoformat(row.date)
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            read_failed = True
        delta, reason = _import_counter_delta(pairs, "p1_import", read_failed)
        diff = None if delta is None or row_import is None else row_import - delta
        entry["p1_counter_delta_kwh"] = delta
        entry["p1_counter_reason"] = reason
        entry["difference_kwh"] = diff
        entry["difference_reason"] = (
            None if diff is not None else entry["row_import_reason"] or reason
        )
        try:
            sections = None if store is None else store.get_day(row.date)
        except Exception:
            sections = None
        entry.update(_import_check_quarters(sections))
        entry.update(_import_independence(entry))
        ev_kwh = entry["ev_kwh"]
        entry["difference_minus_ev_kwh"] = (
            None if diff is None or ev_kwh is None else diff - ev_kwh
        )
        row_export = _import_num(getattr(row, "export_kwh", None))
        export_delta, export_counter_reason = _import_counter_delta(
            pairs, "p1_export", read_failed
        )
        export_diff = (
            None
            if export_delta is None or row_export is None
            else row_export - export_delta
        )
        entry["p1_export_delta_kwh"] = export_delta
        entry["row_export_kwh"] = row_export
        entry["export_difference_kwh"] = export_diff
        entry["export_reason"] = (
            None
            if export_diff is not None
            else ("no_row_value" if row_export is None else export_counter_reason)
        )
        block["days"].append(entry)
    return block


def _quarter_export_figures(quarters: Any) -> dict[str, Any]:
    """Export kWh summed from the ``grid_net_kwh`` of the quarter rows.

    Per quarter the export is the negative part of the net figure (import
    minus export). A quarter holding both import and export nets out, so with
    P1 integrals this sum is at or below the day row export.
    ``quarters_covered`` counts quarters with a numeric ``grid_net_kwh``;
    ``basis`` names their source (``p1_integral``, ``sample_mean`` or both).
    """
    if isinstance(quarters, dict):
        quarters = list(quarters.values())
    if not isinstance(quarters, list) or not quarters:
        return {
            "quarters_covered": None,
            "quarter_export_kwh": None,
            "basis": None,
            "quarters_reason": "no_quarter_history",
        }
    covered = 0
    export = 0.0
    sources: set[str] = set()
    for entry in quarters:
        entry = entry if isinstance(entry, dict) else {}
        net = _import_num(entry.get("grid_net_kwh"))
        if net is None:
            continue
        covered += 1
        export += max(-net, 0.0)
        sources.add(
            "p1_integral"
            if entry.get("grid_net_source") == "p1_integral"
            else "sample_mean"
        )
    if not covered:
        return {
            "quarters_covered": 0,
            "quarter_export_kwh": None,
            "basis": None,
            "quarters_reason": "no_grid_net",
        }
    return {
        "quarters_covered": covered,
        "quarter_export_kwh": round(export, 4),
        "basis": "+".join(sorted(sources)),
        "quarters_reason": None,
    }


def _quarter_history_vs_day_row_block(
    coordinator: Any, finance_days: dict[str, Any]
) -> dict[str, Any]:
    """Per sealed day: the quarter-history export next to the day row export.

    Record-only and never raises. The day row ``export_kwh`` is the authoritative
    day figure (it is what the day is sealed with); ``quarter_export_kwh`` is a
    per-quarter reading that nets simultaneous import and export and covers only
    the quarters that have a grid figure. A missing value is None with a reason.
    """
    block: dict[str, Any] = {"days": [], "reason": None}
    try:
        decoded = [
            d for d in map(decode_finance_row, finance_days.get("rows") or []) if d
        ][-IMPORT_CHECK_DAYS:]
    except Exception:
        block["reason"] = "finance_rows_unreadable"
        return block
    if not decoded:
        block["reason"] = "no_finance_rows"
        return block
    store = getattr(coordinator, "evidence_store", None)
    for row in decoded:
        row_export = _import_num(getattr(row, "export_kwh", None))
        try:
            sections = None if store is None else store.get_day(row.date)
            history = (
                sections.get("quarter_history") if isinstance(sections, dict) else None
            )
            quarters = history.get("quarters") if isinstance(history, dict) else None
            figures = _quarter_export_figures(quarters)
        except Exception:
            figures = _quarter_export_figures(None)
        qe = figures["quarter_export_kwh"]
        figures["row_export_kwh"] = row_export
        figures["row_export_reason"] = (
            None if row_export is not None else "no_row_value"
        )
        figures["difference_kwh"] = (
            None if qe is None or row_export is None else round(row_export - qe, 4)
        )
        block["days"].append({"date": row.date, **figures})
    return block


CASH_SAVING_QUARTERS_EXPECTED = 96
CASH_SAVING_MIN_QUARTERS = 92  # shortest (DST) day
CASH_SAVING_NET_SOURCES = ("p1_integral", "sample_mean", "unknown")


def _quarter_cash_cost(quarters: Any) -> tuple[float | None, int, str | None]:
    """Realised cash cost from the quarter rows: ``(cost, used, reason)``.

    Per quarter: ``price * max(net, 0) - export_price * max(-net, 0)``. A quarter
    without ``grid_net_kwh``, or without the price its direction needs, makes the
    whole cost unknown (None with a reason), never a partial sum.
    """
    if isinstance(quarters, dict):
        quarters = list(quarters.values())
    if not isinstance(quarters, list) or not quarters:
        return None, 0, "no_quarter_history"
    cost = 0.0
    used = 0
    for entry in quarters:
        entry = entry if isinstance(entry, dict) else {}
        net = _import_num(entry.get("grid_net_kwh"))
        if net is None:
            return None, used, "quarter_without_grid_net_kwh"
        if net > 0:
            price = _import_num(entry.get("price"))
            if price is None:
                return None, used, "quarter_without_price"
            cost += price * net
        elif net < 0:
            export_price = _import_num(entry.get("export_price_eur_kwh"))
            if export_price is None:
                return None, used, "quarter_without_export_price"
            cost -= export_price * -net
        used += 1
    if used < CASH_SAVING_MIN_QUARTERS:
        return None, used, "too_few_quarters"
    return cost, used, None


def _quarter_cost_terms(quarters: Any) -> dict[str, Any] | None:
    """Partial view of the quarter cash cost; None without quarter rows.

    Same per-quarter formula as ``_quarter_cash_cost`` but a quarter without a
    net or without the price its direction needs is skipped and counted, never
    a stop. ``by_source`` and ``cost_eur`` cover only the used quarters.
    """
    if isinstance(quarters, dict):
        quarters = list(quarters.values())
    if not isinstance(quarters, list) or not quarters:
        return None
    cost = 0.0
    used = missing_net = missing_price = estimated = 0
    by_source: dict[str, dict[str, Any]] = {
        key: {"quarters": 0, "cost_eur": 0.0} for key in CASH_SAVING_NET_SOURCES
    }
    for entry in quarters:
        entry = entry if isinstance(entry, dict) else {}
        if entry.get("price_estimated") is True:
            estimated += 1
        net = _import_num(entry.get("grid_net_kwh"))
        if net is None:
            missing_net += 1
            continue
        if net > 0:
            price = _import_num(entry.get("price"))
            q_cost = None if price is None else price * net
        elif net < 0:
            export_price = _import_num(entry.get("export_price_eur_kwh"))
            q_cost = None if export_price is None else -export_price * -net
        else:
            q_cost = 0.0
        if q_cost is None:
            missing_price += 1
            continue
        source = entry.get("grid_net_source")
        key = source if source in CASH_SAVING_NET_SOURCES[:-1] else "unknown"
        cost += q_cost
        used += 1
        by_source[key]["quarters"] += 1
        by_source[key]["cost_eur"] += q_cost
    for bucket in by_source.values():
        bucket["cost_eur"] = round(bucket["cost_eur"], 4)
    # Per-bucket rounding must not break the sum identity with the rounded
    # total: put the (sub-0.0002) residual on the bucket with most quarters.
    residual = round(cost, 4) - sum(b["cost_eur"] for b in by_source.values())
    if used and residual:
        main = max(by_source.values(), key=lambda b: b["quarters"])
        main["cost_eur"] = round(main["cost_eur"] + residual, 4)
    return {
        "used": used,
        "missing_net": missing_net,
        "missing_price": missing_price,
        "cost_eur": round(cost, 4),
        "by_source": by_source,
        "price_estimated": estimated,
    }


def _cash_saving_reproduction_block(
    coordinator: Any, finance_days: dict[str, Any]
) -> dict[str, Any]:
    """Per sealed day: ``cash_saving_eur`` rebuilt from quarters and the bridge.

    Record-only and never raises. Bridge (FINANCIAL_DEFINITIONS.md):
    ``cash_saving_eur = cost_without_battery_eur - realised cash cost +
    load_basis_offset_eur``, with the cash cost summed from the quarter rows.
    The quarter net figure nets simultaneous import and export and may be a
    sample mean, so a non-zero ``difference_eur`` (stored minus reproduced) is
    reported, not explained. ``ev_kwh`` is shown for information only and takes
    no part in any figure. A missing input gives None with a ``reason``.
    """
    block: dict[str, Any] = {
        "days": [],
        "reason": None,
        "note": (
            "difference_eur = stored minus reproduced; quarter nets net "
            "simultaneous import and export and may be sample means, so a "
            "difference is reported, not explained; ev_kwh is informational; "
            "quarters_by_net_source and price_estimated_quarters show how much "
            "of the quarter cost rests on each candidate cause (used quarters "
            "only); gap_quarters and netting_quarters are not measurable from "
            "the quarter rows (null with a reason); the partial_* figures sum "
            "the usable quarters of a day the strict figure rejects and never "
            "fill reproduced_cash_saving_eur or difference_eur"
        ),
    }
    try:
        decoded = [
            d for d in map(decode_finance_row, finance_days.get("rows") or []) if d
        ][-IMPORT_CHECK_DAYS:]
    except Exception:
        block["reason"] = "finance_rows_unreadable"
        return block
    if not decoded:
        block["reason"] = "no_finance_rows"
        return block
    store = getattr(coordinator, "evidence_store", None)
    for row in decoded:
        cost_wo = _import_num(getattr(row, "cost_without_battery_eur", None))
        offset = _import_num(getattr(row, "load_basis_offset_eur", None))
        stored = _import_num(getattr(row, "cash_saving_eur", None))
        try:
            sections = None if store is None else store.get_day(row.date)
            history = (
                sections.get("quarter_history") if isinstance(sections, dict) else None
            )
            quarters = history.get("quarters") if isinstance(history, dict) else None
            cost, used, reason = _quarter_cash_cost(quarters)
            terms = _quarter_cost_terms(quarters)
        except Exception:
            cost, used, reason = None, 0, "quarter_history_unreadable"
            terms = None
        if reason is None:
            for name, value in (
                ("cost_without_battery_eur", cost_wo),
                ("load_basis_offset_eur", offset),
                ("cash_saving_eur", stored),
            ):
                if value is None:
                    reason = f"stored_{name}_missing"
                    break
        reproduced = (
            None
            if reason is not None or cost is None
            else round(cost_wo - cost + offset, 4)
        )
        block["days"].append(
            {
                "date": row.date,
                "reproduced_cash_saving_eur": reproduced,
                "stored_cash_saving_eur": stored,
                "difference_eur": (
                    None
                    if reproduced is None or stored is None
                    else round(stored - reproduced, 4)
                ),
                "quarter_cash_cost_eur": None if cost is None else round(cost, 4),
                "cost_without_battery_eur": cost_wo,
                "load_basis_offset_eur": offset,
                "ev_kwh": _import_num(getattr(row, "ev_kwh", None)),
                "quarters_used": used,
                "quarters_expected": CASH_SAVING_QUARTERS_EXPECTED,
                "reason": reason,
                # Only on a day with a strict cost: the split explains that cost.
                "quarters_by_net_source": (
                    terms["by_source"] if terms is not None and reason is None else None
                ),
                "price_estimated_quarters": (
                    terms["price_estimated"]
                    if terms is not None and reason is None
                    else None
                ),
                "gap_quarters": None,
                "gap_quarters_reason": "no_gap_marker_in_quarter_rows",
                "netting_quarters": None,
                "netting_quarters_reason": "no_import_export_split_in_quarter_rows",
                "quarters_missing_net": None if terms is None else terms["missing_net"],
                "quarters_missing_price": (
                    None if terms is None else terms["missing_price"]
                ),
                "partial_quarter_cash_cost_eur": (
                    None if terms is None else terms["cost_eur"]
                ),
                "partial_quarters_used": None if terms is None else terms["used"],
            }
        )
    return block


def _savings_reconciliation_block(
    coordinator: Any, finance_days: dict[str, Any]
) -> dict[str, Any]:
    """Per-date ledger saving versus evaluation saving; never raises.

    Sums stored figures only (``ems.insight.return_levels.savings_reconciliation``):
    the sensor path (sealed ledger days) next to the finance day path.
    """
    from .sensor_provider import (
        SAVINGS_SELF_CONSUMPTION_KEY,
        ledger_basis_saving,
        measured_sealed_days,
        realised_savings_attributes,
    )

    try:
        ledger = measured_sealed_days(coordinator) or ()
        decoded = [
            d
            for d in map(decode_finance_row, finance_days.get("rows") or [])
            if d is not None
        ]
        ledger_headline: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            attrs = realised_savings_attributes(
                coordinator, SAVINGS_SELF_CONSUMPTION_KEY
            )
            ledger_headline = {
                "value": ledger_basis_saving(coordinator).value,
                "days": attrs["sealed_days"],
                "window": attrs["ledger_basis_window"],
            }
        week = (finance_days.get("return_levels") or {}).get("last_7_days") or {}
        evaluation_headline = {
            "value": week.get("realised_saving_eur"),
            "days": week.get("days"),
            "window": week.get("window"),
        }
        month = (finance_days.get("return_levels") or {}).get("month") or {}
        block = savings_reconciliation(
            ledger,
            decoded,
            ledger_headline,
            evaluation_headline,
            {"last_7_days": week.get("window"), "month": month.get("window")},
        )
        # The daily runtime check of the sensor figure against the day rows.
        runtime = getattr(coordinator, "_savings_reconciliation", None)
        block["runtime"] = runtime
        block["excluded_dates"] = list((runtime or {}).get("excluded_dates") or [])
        block["excluded_count"] = (runtime or {}).get("excluded_count") or 0
        block["status"] = (runtime or {}).get("status", "unavailable")
        # Why the status is what it is: the runtime reason, else the stored
        # skip reason, else the check has not run yet.
        if (runtime or {}).get("status") == "ok":
            block["status_reason"] = None
        else:
            block["status_reason"] = (
                (runtime or {}).get("reason")
                or getattr(coordinator, "_savings_reconciliation_skip", None)
                or "runtime_check_not_run"
            )
        return block
    except Exception as err:
        return {"rows": [], "reason": f"could not be built: {type(err).__name__}"}


# Text only: which figure is the headline per period (realised cash after wear,
# no stored-value revaluation). Every other figure is a different level or day
# set. Mirrors docs/ems-ng/FINANCIAL_DEFINITIONS.md "Headline per period".
SAVINGS_HEADLINE_PER_PERIOD = {
    "day": "ng_net_return_today",
    "month": "ng_net_return_month",
    "total": "net_return_after_wear",
}


def _savings_definitions_block(
    coordinator: Any, finance_days: dict[str, Any]
) -> dict[str, Any]:
    """Every savings figure with its level, days counted and window.

    Reads the existing readers and the finance days block; computes nothing new.
    ``figures`` is keyed by figure name; each entry has ``level``, ``days`` and
    ``window`` (``days`` 0 and ``window`` None while nothing is counted).
    ``headline_per_period`` names the one headline figure for ``day``, ``month``
    and ``total`` (text only).

    The reconciliation block's "stored-term sum" is the ledger ``soc_adjust_eur``
    plus the finance ``load_basis_offset_eur`` of a day; the rest of the ledger
    versus evaluation difference stays unexplained. No cause is claimed.
    """
    from .sensor_provider import (
        SAVINGS_BASIS,
        SAVINGS_LEVEL_AFTER_WEAR,
        SAVINGS_LEVEL_INCL_STORED_VALUE,
        SAVINGS_LEVEL_REALISED_CASH,
        SAVINGS_LEVELS,
        SAVINGS_NO_BATTERY_KEY,
        SAVINGS_SELF_CONSUMPTION_KEY,
        measured_sealed_days,
        net_return_after_wear_reading,
        realised_savings,
        realised_savings_attributes,
    )

    figures: dict[str, dict[str, Any]] = {}

    def entry(
        level: str,
        days: Any,
        window: Any,
        value: Any = None,
        basis: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "level": level,
            "days": days or 0,
            "window": window,
            "value": value,
        }
        if basis:
            out.update({k: v for k, v in basis.items() if k != "level"})
        return out

    for key in (SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY):
        try:
            attrs = realised_savings_attributes(coordinator, key)
            value = realised_savings(coordinator, key).value
            displayed = key == SAVINGS_SELF_CONSUMPTION_KEY
            figures[f"sensor_{key}"] = entry(
                attrs["level"],
                attrs["days"] if displayed else attrs["sealed_days"],
                attrs["window"] if displayed else attrs["period"],
                value,
                SAVINGS_BASIS[key],
            )
        except Exception:
            figures[f"sensor_{key}"] = entry(
                SAVINGS_LEVEL_INCL_STORED_VALUE
                if key == SAVINGS_SELF_CONSUMPTION_KEY
                else SAVINGS_LEVEL_REALISED_CASH,
                0,
                None,
                basis=SAVINGS_BASIS[key],
            )
    try:
        wear = net_return_after_wear_reading(coordinator)
        sealed = measured_sealed_days(coordinator) or ()
        figures["sensor_net_return_after_wear"] = entry(
            SAVINGS_LEVEL_AFTER_WEAR, len(sealed), wear.period, wear.value
        )
    except Exception:
        figures["sensor_net_return_after_wear"] = entry(
            SAVINGS_LEVEL_AFTER_WEAR, 0, None
        )
    levels = finance_days.get("return_levels") or {}
    for scope in RETURN_LEVEL_SCOPES:
        block = levels.get(scope) or {}
        figures[f"return_levels_{scope}_realised_saving"] = entry(
            SAVINGS_LEVEL_INCL_STORED_VALUE,
            block.get("days"),
            block.get("window"),
            block.get("realised_saving_eur"),
            basis=REALISED_SAVING_BASIS,
        )
    month = (finance_days.get("aggregates") or {}).get("month") or {}
    if month:
        newest = max(month)
        group = month[newest]
        figures["finance_days_month_net_result"] = entry(
            SAVINGS_LEVEL_INCL_STORED_VALUE,
            group.get("days"),
            newest,
            group.get("net_result_eur"),
        )
    return {
        "levels": list(SAVINGS_LEVELS),
        "figures": figures,
        "headline_per_period": dict(SAVINGS_HEADLINE_PER_PERIOD),
    }


CYCLE_SETTLEMENTS_RECENT = 20


def _cycle_settlements_block(coordinator: Any) -> dict[str, Any]:
    """The most recent charge cycles of the stored finance rows (read-only).

    Newest first, capped at ``CYCLE_SETTLEMENTS_RECENT``. A cycle without a
    settled net yield shows ``None`` with its reason, never 0 EUR. Never
    raises: a missing or unreadable store gives no cycles and a ``reason``.
    """
    block: dict[str, Any] = {
        "recent_cap": CYCLE_SETTLEMENTS_RECENT,
        "cycles_stored": 0,
        "cycles": [],
        "reason": None,
    }
    store = getattr(coordinator, "finance_day_store", None)
    if store is None:
        block["reason"] = "finance day store not available"
        return block
    cycles: list[dict[str, Any]] = []
    try:
        for row in store.rows()[-FINANCE_DAY_RETENTION_DAYS:]:
            day = decode_finance_row(row)
            if day is None or not day.cycle_details:
                continue
            for detail in day.cycle_details:
                if isinstance(detail, dict):
                    cycles.append({"date": day.date, **detail})
    except Exception:
        block["reason"] = "finance day store could not be read"
        return block
    block["cycles_stored"] = len(cycles)
    block["cycles"] = cycles[-CYCLE_SETTLEMENTS_RECENT:][::-1]
    if not cycles:
        block["reason"] = "no cycles stored yet"
    return block


def _heating_fit_backfill_shadow(
    coordinator: Any, overlay: dict[Any, float], today: date
) -> dict[str, Any] | None:
    """Second, diagnostics-only ``fit_heating`` call on overlay-merged days.

    The persisted ``thermal`` fit never sees the overlay; this figure is only
    reported next to it. ``None`` without back-filled quarters or on any error.
    """
    if not overlay:
        return None
    try:
        tz = dt_util.get_default_time_zone()
        flex = flex_roles(resolve_device_roles(entry_options(coordinator)))
        records = merge_overlay(
            storage_reader.learned_days(coordinator, before=today), overlay
        )
        obs = ObsBuffer.from_state(_obs_state(coordinator))
        days = load_days(records, obs, dt_util.utcnow(), tz, flex)
        return fit_heating([BaseDay(d.row, d.base_kwh) for d in days])
    except Exception:  # diagnostics never fail on the shadow figure
        return None


def _tolerant_shadow_block(
    coordinator: Any,
    today: date,
    alignment_rows: list[Any],
    airco_block: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """``tolerant_shadow`` only with ``tolerate_role_gaps`` on; else ``None``."""
    config = getattr(coordinator, "config", None)
    if getattr(config, "tolerate_role_gaps", False) is not True:
        return None
    try:
        return tolerant_shadow(
            storage_reader.learned_days(coordinator, before=today),
            flex_roles(resolve_device_roles(entry_options(coordinator))),
            today,
            obs=ObsBuffer.from_state(_obs_state(coordinator)),
            now=dt_util.utcnow(),
            tz=dt_util.get_default_time_zone(),
            alignment_rows=alignment_rows,
            rejections=load_alignment_rejections(coordinator),
            live_airco_block=airco_block,
        )
    except Exception:  # diagnostics never fail on the shadow figure
        return None


def _history_summaries(coordinator: Any) -> dict[Any, Any]:
    """Forecast-history summaries by day (rows with a summary only)."""
    history_rows = getattr(getattr(coordinator, "history", None), "days", None)
    return {
        day: row.summary
        for day, row in (history_rows if isinstance(history_rows, dict) else {}).items()
        if getattr(row, "summary", None)
    }


def _performance_windows_block(coordinator: Any) -> dict[str, Any]:
    """KPIs over 7/14/30 closed days from the stored finance rows (read-only)."""
    decoded: list[Any] = []
    store = getattr(coordinator, "finance_day_store", None)
    if store is not None:
        with contextlib.suppress(Exception):
            decoded = [
                d
                for d in map(
                    decode_finance_row, store.rows()[-FINANCE_DAY_RETENTION_DAYS:]
                )
                if d is not None
            ]
    decision_rows: list[Any] = []
    decision_store = getattr(coordinator, "decision_day_store", None)
    if decision_store is not None:
        with contextlib.suppress(Exception):
            decision_rows = list(decision_store.rows())
    return build_performance_windows(
        decoded,
        dt_util.now().date(),
        trend=getattr(coordinator, "forecast_error_trend", None),
        decision_rows=decision_rows,
        ev_sessions=getattr(coordinator, "ev_sessions", None),
        prices=getattr(coordinator, "price_history", None),
        tz=dt_util.get_default_time_zone(),
        history_days=_history_summaries(coordinator),
        overlay=getattr(coordinator, "correction_overlay", None),
    )


LEARNING_JOURNAL_REPORTED_LINES = 20


def _learning_journal_block(coordinator: Any) -> dict[str, Any]:
    """The newest learning journal lines and counts (record only, never raises)."""
    block: dict[str, Any] = {
        "max_lines": LEARNING_JOURNAL_MAX_LINES,
        "max_bytes": LEARNING_JOURNAL_MAX_BYTES,
        "lines_stored": 0,
        "read_only": False,
        "refused_lines": 0,
        "counts": {"by_category": {}, "by_status": {}},
        "lines": [],
        "reason": None,
    }
    store = getattr(coordinator, "learning_journal_store", None)
    if store is None:
        block["reason"] = "learning journal not available"
        return block
    try:
        lines = store.lines()
        block["lines_stored"] = len(lines)
        block["read_only"] = bool(store.read_only)
        block["refused_lines"] = int(store.refused)
        block["counts"] = store.counts()
        block["lines"] = lines[-LEARNING_JOURNAL_REPORTED_LINES:]
    except Exception:
        block["reason"] = "learning journal could not be read"
        return block
    if not lines:
        block["reason"] = (
            "learning journal is read-only"
            if block["read_only"]
            else "no learning journal lines yet"
        )
    return block


def _price_estimate_check_block(coordinator: Any) -> dict[str, Any]:
    """Estimated versus later published price over the last 14 days.

    Read-only: reads the plan-input archive and the quarter history, writes
    nothing and never raises; a missing store gives None figures and a reason.
    """
    try:
        store = getattr(coordinator, "evidence_store", None)
        if store is None:
            raise LookupError
        now = dt_util.now()
        oldest = (now - timedelta(days=PRICE_ESTIMATE_CHECK_DAYS + 1)).date()
        records: list[Any] = []
        quarters: list[Any] = []
        for day in store.days():
            if day < oldest.isoformat():
                continue
            sections = store.get_day(day) or {}
            records.extend((sections.get("plan_inputs") or {}).get("records") or [])
            history = (sections.get("quarter_history") or {}).get("quarters") or {}
            quarters.extend(history.values() if isinstance(history, dict) else history)
        return check_price_estimates(
            records,
            quarters,
            now,
            dt_util.DEFAULT_TIME_ZONE,
            PRICE_ESTIMATE_CHECK_DAYS,
        )
    except Exception:
        return {
            "days": 0,
            "mean_bias_eur_kwh": None,
            "estimated_quarters": 0,
            "grid_import_kwh_on_estimated": None,
            "reason": "not computed: evidence store not available",
            "rows": [],
        }


def _decision_days_block(coordinator: Any) -> dict[str, Any]:
    """The compact decision rows of the newest closed days.

    Rows hold dates, numbers and short reason codes only. Read-only and never
    raises: a missing or unreadable store gives no rows and a ``reason``.
    """
    block: dict[str, Any] = {
        "schema": DECISION_ROW_SCHEMA,
        "retention_days": DECISION_DAY_RETENTION_DAYS,
        "min_retention_days": DECISION_DAY_MIN_RETENTION_DAYS,
        "max_bytes": DECISION_DAY_MAX_BYTES,
        "rows_stored": 0,
        "bytes_estimate": 0,
        "read_only": False,
        "refused_rows": 0,
        "rows": [],
        "negative_prices": {"7d": {}, "30d": {}},
        "reason": None,
    }
    store = getattr(coordinator, "decision_day_store", None)
    if store is None:
        block["reason"] = "decision day store not available"
        return block
    try:
        rows = store.rows()
        block["rows_stored"] = len(rows)
        block["bytes_estimate"] = len(json.dumps(rows, default=str))
        block["negative_prices"] = rolling_negative_prices(rows)
        block["read_only"] = bool(store.read_only)
        block["refused_rows"] = int(store.refused)
        block["rows"] = rows[-DECISION_DAY_MIN_RETENTION_DAYS:]
    except Exception:
        block["reason"] = "decision day store could not be read"
        return block
    if not rows:
        block["reason"] = (
            "decision day store is read-only"
            if block["read_only"]
            else "no decision days stored yet"
        )
    return block


HOLD_SETTLEMENT_RECENT = 30


def _hold_settlements_block(coordinator: Any) -> dict[str, Any]:
    """The settled holds of the stored decision rows (display only, read-only).

    ``mean_settlement_eur`` is over the settled holds only; holds without a
    settlement value count in ``unknown`` and are never read as 0 EUR. Never
    raises: a missing or unreadable store gives no figures and a ``reason``.
    """
    block: dict[str, Any] = {
        "schema": HOLD_SETTLEMENT_SCHEMA,
        "rows_stored": 0,
        "days_with_holds": 0,
        "holds": 0,
        "settled": 0,
        "unknown": 0,
        "mean_settlement_eur": None,
        "total_settlement_eur": None,
        "recent": [],
        "reason": None,
    }
    store = getattr(coordinator, "decision_day_store", None)
    if store is None:
        block["reason"] = "decision day store not available"
        return block
    try:
        rows = list(store.rows())
        block["rows_stored"] = len(rows)
        values: list[float] = []
        recent: list[dict[str, Any]] = []
        for row in rows:
            counts = hold_counts(row)
            if counts is None:
                continue
            block["days_with_holds"] += 1
            values.extend(counts[0])
            block["unknown"] += counts[1]
            recent.extend({"date": row["date"], **h} for h in row["holds"])
    except Exception:
        block["reason"] = "decision day store could not be read"
        return block
    block["settled"] = len(values)
    block["holds"] = len(values) + block["unknown"]
    block["recent"] = recent[-HOLD_SETTLEMENT_RECENT:]
    if values:
        block["mean_settlement_eur"] = round(sum(values) / len(values), 4)
        block["total_settlement_eur"] = round(sum(values), 4)
    elif block["holds"]:
        block["reason"] = "all holds unsettled"
    else:
        block["reason"] = "no settled holds stored yet"
    return block


def _purchase_value_block(coordinator: Any) -> dict[str, Any]:
    """The battery purchase-value inventory (sunk cost, display only).

    Read-only and never raises: unknown figures are ``None`` with a ``reason``.
    """
    return purchase_value_view(coordinator)


#: Year-to-date totals of the battery flow register (kWh, label ``estimated``).
BATTERY_FLOW_REGISTER_FIELDS = (
    "grid_charge_kwh",
    "pv_charge_kwh",
    "battery_to_grid_kwh",
    "battery_to_house_kwh",
)
_QUARTER = timedelta(minutes=15)
#: Most recent local days kept in ``battery_flow_register.days``.
BATTERY_FLOW_REGISTER_MAX_DAYS = 31
#: Newest entries kept in ``battery_flow_register.unrecorded_quarter_list``.
BATTERY_FLOW_REGISTER_MAX_UNRECORDED = 48
#: Reader codes for an entry without a stored reason (a stored reason always wins):
#: ``legacy_record`` when it has neither a ``schema`` nor a ``loss_dc_kwh`` key,
#: else ``unspecified`` (current format; should not occur, a regression signal).
LEGACY_RECORD = "legacy_record"
UNSPECIFIED_REASON = "unspecified"


BATTERY_FLOW_REGISTER_MAX_GAP_QUARTERS = 48
_GAP_QUARTER_THRESHOLD_KWH = 0.001


def _fill_energy_gap_explanation(
    block: dict[str, Any],
    ref_quarters: list[tuple[datetime, float, float, list[str], bool]],
    registered_all: float,
    prefix: str = "energy_",
) -> None:
    """Explain ``energy_gap_kwh`` per quarter (shadow only, no plan input).

    Identity: sum(listed gap) + other - overbooked + unreferenced == gap.
    ``prefix`` selects the direction: ``energy_`` (charge) or
    ``discharge_energy_`` (discharge).
    """
    gaps = [
        (at, ref, reg, ref - reg, codes, has)
        for at, ref, reg, codes, has in ref_quarters
    ]
    positive = [g for g in gaps if g[3] > _GAP_QUARTER_THRESHOLD_KWH]
    # Largest gap first, ties earliest quarter; cap, then sort by time.
    positive.sort(key=lambda g: (-g[3], g[0]))
    listed = sorted(
        positive[:BATTERY_FLOW_REGISTER_MAX_GAP_QUARTERS], key=lambda g: g[0]
    )
    rows = []
    for at, ref, reg, gap, codes, has in listed:
        if not has:
            reason = "no_record"
        elif codes:
            reason = ",".join(dict.fromkeys(codes))
        else:
            reason = "unexplained"
        rows.append(
            {
                "quarter_start": at.isoformat(),
                "reason": reason,
                "reference_kwh": round(ref, 4),
                "registered_kwh": round(reg, 4),
                "gap_kwh": round(gap, 4),
            }
        )
    positive_total = sum(g[3] for g in gaps if g[3] > 0)
    listed_rounded = sum(row["gap_kwh"] for row in rows)
    registered_known = sum(g[2] for g in gaps)
    block[f"{prefix}gap_quarters"] = rows
    block[f"{prefix}gap_other_kwh"] = round(positive_total - listed_rounded, 4)
    block[f"{prefix}overbooked_kwh"] = round(-sum(g[3] for g in gaps if g[3] < 0), 4)
    block[f"{prefix}gap_unreferenced_kwh"] = round(
        -(registered_all - registered_known), 4
    )


def _known_kwh(value: Any) -> bool:
    """True for a finite, non-negative number (never a bool)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _counter_samples_block(coordinator: Any) -> dict[str, dict[str, Any]]:
    """Sample count and oldest / newest timestamp per battery energy counter.

    Read-only and never raises; no raw counter values. An empty or missing
    buffer gives ``count`` 0 with ``oldest`` / ``newest`` ``None``.
    """
    out: dict[str, dict[str, Any]] = {}
    for name, entity in (
        ("charge", SENSOR_BATTERY_TOTAL_CHARGE),
        ("discharge", SENSOR_BATTERY_TOTAL_DISCHARGE),
    ):
        count, oldest, newest = 0, None, None
        try:
            buffer = getattr(coordinator, "counter_samples", None)
            rows = [] if buffer is None else list(buffer.samples(entity))
            if rows:
                count = len(rows)
                oldest = rows[0][0].isoformat()
                newest = rows[-1][0].isoformat()
        except Exception:
            count, oldest, newest = 0, None, None
        out[name] = {"count": count, "oldest": oldest, "newest": newest}
    return out


def _battery_flow_register_block(
    coordinator: Any, now: datetime | None = None
) -> dict[str, Any]:
    """Year-to-date battery flow register totals with their coverage.

    Read-only and never raises: it reads the evidence ``battery_allocation``
    section day by day (``get_day``, one pass from 1 January to today) and
    changes nothing. A quarter counts as recorded when its entry has at least
    one known figure; quarters with unknown figures are coverage gaps and are
    never added as 0. ``quarters_expected`` counts the quarters from the later
    of 1 January 00:00 local and the first recorded entry up to the last closed
    quarter. Unknown totals are ``None`` with ``reason`` / ``field_reasons``.
    ``days`` splits the same entries per local day (latest 31 with an entry,
    ``days_truncated`` when older ones were dropped); a day's expected quarters
    are its local-midnight span clamped to the year block's window.
    """
    local = now if now is not None else dt_util.now()
    block: dict[str, Any] = {
        "year": local.year,
        "label": "estimated",
        **dict.fromkeys(BATTERY_FLOW_REGISTER_FIELDS),
        "quarters_recorded": None,
        "quarters_expected": None,
        "coverage_ratio": None,
        # Measured battery (DC) side round-trip loss, unclamped; own coverage.
        "loss_dc_kwh": None,
        "loss_quarters_recorded": None,
        "loss_coverage_ratio": None,
        # Unrecorded quarters per reason code (a quarter counts once per code).
        "quarters_unrecorded": None,
        "unrecorded_reasons": {},
        "loss_unrecorded_reasons": {},
        # Newest quarters without a known flow figure or loss (oldest first).
        "unrecorded_quarter_list": [],
        "unrecorded_quarter_list_total": None,
        "unrecorded_quarter_list_truncated": False,
        # Energy-weighted coverage against the raw battery (DC) charge.
        "energy_reference_kwh": None,
        "energy_gap_kwh": None,
        # Explains energy_gap_kwh: listed + other - overbooked + unreferenced.
        "energy_gap_quarters": None,
        "energy_gap_other_kwh": None,
        "energy_overbooked_kwh": None,
        "energy_gap_unreferenced_kwh": None,
        "energy_coverage_ratio": None,
        "energy_reference_quarters_unknown": None,
        # Energy-weighted discharge coverage (raw discharge, else counter).
        "discharge_energy_reference_kwh": None,
        "discharge_energy_gap_kwh": None,
        "discharge_energy_gap_quarters": None,
        "discharge_energy_gap_other_kwh": None,
        "discharge_energy_overbooked_kwh": None,
        "discharge_energy_gap_unreferenced_kwh": None,
        "discharge_energy_coverage_ratio": None,
        "discharge_energy_reference_quarters_unknown": None,
        # Quarters with a known charge / discharge figure (quarters_recorded
        # stays the any-field coverage).
        "charge_quarters_recorded": None,
        "discharge_quarters_recorded": None,
        "field_labels": {"loss_dc_kwh": "measured"},
        "reason": None,
        "field_reasons": {},
        "days": [],
        "days_truncated": False,
        "counter_samples": _counter_samples_block(coordinator),
    }
    try:
        store = getattr(coordinator, "evidence_store", None)
        if store is None:
            block["reason"] = "no_evidence_store"
            block["field_reasons"]["loss_dc_kwh"] = "no_evidence_store"
            return block
        tz = local.tzinfo
        loss_total: float | None = None
        loss_recorded = 0
        totals: dict[str, float | None] = dict.fromkeys(BATTERY_FLOW_REGISTER_FIELDS)
        recorded = 0
        first: datetime | None = None
        # Per quarter start (UTC): (flows known, loss known, reason codes,
        # registered grid + pv kWh, reason codes as stored).
        seen: dict[datetime, tuple[bool, bool, list[str], float, list[str]]] = {}
        # Raw battery charge reference per quarter start (UTC), same day pass.
        reference: dict[datetime, float] = {}
        # Raw discharge reference, counter discharge fallback, registered
        # discharge and the quarters with a known charge / discharge figure.
        dis_raw: dict[datetime, float] = {}
        dis_counter: dict[datetime, float] = {}
        dis_registered: dict[datetime, float] = {}
        charge_known_at: set[datetime] = set()
        discharge_known_at: set[datetime] = set()
        # Per local day with an entry: [grid, pv, recorded, loss recorded,
        # battery to grid, battery to house, quarters with a known discharge].
        day_acc: dict[date, list[Any]] = {}
        day = date(local.year, 1, 1)
        while day <= local.date():
            day_data = store.get_day(day.isoformat()) or {}
            section = day_data.get("battery_allocation")
            quarters = section.get("quarters") if isinstance(section, dict) else None
            history = day_data.get("quarter_history")
            history_q = history.get("quarters") if isinstance(history, dict) else None
            for key, row in (history_q if isinstance(history_q, dict) else {}).items():
                for raw_name, target in (
                    ("raw_battery_charge_kwh", reference),
                    ("raw_battery_discharge_kwh", dis_raw),
                ):
                    value = row.get(raw_name) if isinstance(row, dict) else None
                    if _known_kwh(value):
                        try:
                            hour, minute = (int(part) for part in key.split(":"))
                            at = datetime(
                                day.year, day.month, day.day, hour, minute, tzinfo=tz
                            )
                        except (AttributeError, TypeError, ValueError):
                            continue
                        target[at.astimezone(UTC)] = float(value)
            for key, entry in sorted((quarters or {}).items()):
                if not isinstance(entry, dict):
                    continue
                try:
                    hour, minute = (int(part) for part in key.split(":"))
                    start = datetime(
                        day.year, day.month, day.day, hour, minute, tzinfo=tz
                    )
                except (TypeError, ValueError):
                    continue
                if first is None or start < first:
                    first = start
                acc = day_acc.setdefault(day, [None, None, 0, 0, None, None, 0])
                known = False
                discharge_seen = False
                registered_q = 0.0
                start_utc_q = start.astimezone(UTC)
                for name in BATTERY_FLOW_REGISTER_FIELDS:
                    value = entry.get(name)
                    if _known_kwh(value):
                        totals[name] = (totals[name] or 0.0) + float(value)
                        known = True
                        if name in ("grid_charge_kwh", "pv_charge_kwh"):
                            charge_known_at.add(start_utc_q)
                        else:
                            discharge_known_at.add(start_utc_q)
                            dis_registered[start_utc_q] = dis_registered.get(
                                start_utc_q, 0.0
                            ) + float(value)
                            discharge_seen = True
                            dslot = 4 if name == "battery_to_grid_kwh" else 5
                            acc[dslot] = (acc[dslot] or 0.0) + float(value)
                        if name in ("grid_charge_kwh", "pv_charge_kwh"):
                            slot = 0 if name == "grid_charge_kwh" else 1
                            registered_q += float(value)
                            acc[slot] = (acc[slot] or 0.0) + float(value)
                counter = entry.get("counter_battery_discharge_kwh")
                if _known_kwh(counter):
                    dis_counter[start_utc_q] = float(counter)
                recorded += known
                acc[2] += known
                acc[6] += discharge_seen
                loss = entry.get("loss_dc_kwh")
                loss_known = (
                    isinstance(loss, (int, float))
                    and not isinstance(loss, bool)
                    and math.isfinite(loss)
                )
                if loss_known:
                    loss_total = (loss_total or 0.0) + float(loss)
                    loss_recorded += 1
                    acc[3] += 1
                raw_reason = entry.get("reason")
                codes = (
                    [c.strip() for c in raw_reason.split(",") if c.strip()]
                    if isinstance(raw_reason, str)
                    else []
                )
                stored_codes = list(codes)
                if not codes:
                    legacy = "schema" not in entry and "loss_dc_kwh" not in entry
                    codes = [LEGACY_RECORD if legacy else UNSPECIFIED_REASON]
                seen[start.astimezone(UTC)] = (
                    known,
                    bool(loss_known),
                    codes,
                    registered_q,
                    stored_codes,
                )
            day += timedelta(days=1)
        if first is None:
            block["reason"] = "no_quarters"
            block["quarters_expected"] = None
            block["field_reasons"] = dict.fromkeys(
                (
                    *BATTERY_FLOW_REGISTER_FIELDS,
                    "loss_dc_kwh",
                    "energy_gap_kwh",
                    "energy_gap_quarters",
                    "energy_gap_other_kwh",
                    "energy_overbooked_kwh",
                    "energy_gap_unreferenced_kwh",
                    "energy_coverage_ratio",
                    "discharge_energy_gap_kwh",
                    "discharge_energy_gap_quarters",
                    "discharge_energy_gap_other_kwh",
                    "discharge_energy_overbooked_kwh",
                    "discharge_energy_gap_unreferenced_kwh",
                    "discharge_energy_coverage_ratio",
                ),
                "no_quarters",
            )
            return block
        year_start = datetime(local.year, 1, 1, tzinfo=tz)
        start_utc = max(year_start, first).astimezone(UTC)
        now_utc = local.astimezone(UTC)
        last_closed = (
            now_utc.replace(
                minute=now_utc.minute - now_utc.minute % 15, second=0, microsecond=0
            )
            - _QUARTER
        )
        expected = max(0, int((last_closed - start_utc) / _QUARTER) + 1)
        unrecorded: dict[str, int] = {}
        loss_unrecorded: dict[str, int] = {}
        unrecorded_quarters = 0
        ref_total = 0.0
        ref_known = 0
        dis_total = 0.0
        dis_known = 0
        dis_quarters: list[tuple[datetime, float, float, list[str], bool]] = []
        gap_rows: list[dict[str, Any]] = []
        # Reference-known expected quarters: (at, reference, registered, codes, stored).
        ref_quarters: list[tuple[datetime, float, float, list[str], bool]] = []
        for index in range(expected):
            at = start_utc + index * _QUARTER
            known, loss_known, codes, registered_q, stored = seen.get(
                at, (False, False, ["no_record"], 0.0, [])
            )
            if not known:
                unrecorded_quarters += 1
                for code in dict.fromkeys(codes):
                    unrecorded[code] = unrecorded.get(code, 0) + 1
            if not loss_known:
                for code in dict.fromkeys(codes):
                    loss_unrecorded[code] = loss_unrecorded.get(code, 0) + 1
            if at in reference:
                ref_total += reference[at]
                ref_known += 1
                ref_quarters.append(
                    (at, reference[at], registered_q, stored, at in seen)
                )
            dis_ref = dis_raw.get(at, dis_counter.get(at))
            if dis_ref is not None:
                dis_total += dis_ref
                dis_known += 1
                dis_quarters.append(
                    (at, dis_ref, dis_registered.get(at, 0.0), stored, at in seen)
                )
            if not known or not loss_known:
                gap_rows.append(
                    {
                        "quarter_start": at.isoformat(),
                        "flows_recorded": known,
                        "loss_recorded": loss_known,
                        "reasons": list(dict.fromkeys(codes)),
                        "raw_charge_kwh": reference.get(at),
                    }
                )
        day_rows: list[dict[str, Any]] = []
        for day_key in sorted(day_acc):
            (
                grid,
                pv,
                day_recorded,
                day_loss,
                to_grid,
                to_house,
                day_discharge,
            ) = day_acc[day_key]
            day_start = datetime(
                day_key.year, day_key.month, day_key.day, tzinfo=tz
            ).astimezone(UTC)
            next_day = day_key + timedelta(days=1)
            day_end = datetime(
                next_day.year, next_day.month, next_day.day, tzinfo=tz
            ).astimezone(UTC)
            lo = max(day_start, start_utc)
            hi = min(day_end - _QUARTER, last_closed)
            day_expected = max(0, int((hi - lo) / _QUARTER) + 1) if hi >= lo else 0
            day_rows.append(
                {
                    "date": day_key.isoformat(),
                    "grid_charge_kwh": None if grid is None else round(grid, 4),
                    "pv_charge_kwh": None if pv is None else round(pv, 4),
                    "discharge_kwh": (
                        None
                        if to_grid is None and to_house is None
                        else round((to_grid or 0.0) + (to_house or 0.0), 4)
                    ),
                    "battery_to_grid_kwh": None
                    if to_grid is None
                    else round(to_grid, 4),
                    "battery_to_house_kwh": (
                        None if to_house is None else round(to_house, 4)
                    ),
                    "discharge_quarters_recorded": day_discharge,
                    "quarters_recorded": day_recorded,
                    "quarters_expected": day_expected,
                    "coverage_ratio": (
                        round(day_recorded / day_expected, 4) if day_expected else None
                    ),
                    "loss_quarters_recorded": day_loss,
                    "loss_coverage_ratio": (
                        round(day_loss / day_expected, 4) if day_expected else None
                    ),
                }
            )
        block["days_truncated"] = len(day_rows) > BATTERY_FLOW_REGISTER_MAX_DAYS
        block["days"] = day_rows[-BATTERY_FLOW_REGISTER_MAX_DAYS:]
        block["quarters_unrecorded"] = unrecorded_quarters
        block["unrecorded_reasons"] = unrecorded
        block["loss_unrecorded_reasons"] = loss_unrecorded
        block["unrecorded_quarter_list_total"] = len(gap_rows)
        block["unrecorded_quarter_list_truncated"] = (
            len(gap_rows) > BATTERY_FLOW_REGISTER_MAX_UNRECORDED
        )
        block["unrecorded_quarter_list"] = gap_rows[
            -BATTERY_FLOW_REGISTER_MAX_UNRECORDED:
        ]
        block["energy_reference_quarters_unknown"] = expected - ref_known
        if ref_known and ref_total > 0:
            registered = (totals["grid_charge_kwh"] or 0.0) + (
                totals["pv_charge_kwh"] or 0.0
            )
            block["energy_reference_kwh"] = round(ref_total, 4)
            block["energy_gap_kwh"] = round(ref_total - registered, 4)
            _fill_energy_gap_explanation(block, ref_quarters, registered)
            block["energy_coverage_ratio"] = round(registered / ref_total, 4)
        else:
            for name in (
                "energy_gap_kwh",
                "energy_gap_quarters",
                "energy_gap_other_kwh",
                "energy_overbooked_kwh",
                "energy_gap_unreferenced_kwh",
                "energy_coverage_ratio",
            ):
                block["field_reasons"][name] = (
                    "no_reference" if not ref_known else "reference_zero"
                )
        block["discharge_energy_reference_quarters_unknown"] = expected - dis_known
        discharge_names = (
            "discharge_energy_gap_kwh",
            "discharge_energy_gap_quarters",
            "discharge_energy_gap_other_kwh",
            "discharge_energy_overbooked_kwh",
            "discharge_energy_gap_unreferenced_kwh",
            "discharge_energy_coverage_ratio",
        )
        if dis_known and dis_total > 0:
            dis_all = (totals["battery_to_grid_kwh"] or 0.0) + (
                totals["battery_to_house_kwh"] or 0.0
            )
            block["discharge_energy_reference_kwh"] = round(dis_total, 4)
            block["discharge_energy_gap_kwh"] = round(dis_total - dis_all, 4)
            _fill_energy_gap_explanation(
                block, dis_quarters, dis_all, prefix="discharge_energy_"
            )
            block["discharge_energy_coverage_ratio"] = round(dis_all / dis_total, 4)
        else:
            for name in discharge_names:
                block["field_reasons"][name] = (
                    "no_reference" if not dis_known else "reference_zero"
                )
        block["charge_quarters_recorded"] = len(charge_known_at)
        block["discharge_quarters_recorded"] = len(discharge_known_at)
        block["quarters_recorded"] = recorded
        block["quarters_expected"] = expected
        block["coverage_ratio"] = round(recorded / expected, 4) if expected else None
        for name in BATTERY_FLOW_REGISTER_FIELDS:
            value = totals[name]
            block[name] = None if value is None else round(value, 4)
            if value is None:
                block["field_reasons"][name] = "no_known_figures"
        block["loss_quarters_recorded"] = loss_recorded
        block["loss_coverage_ratio"] = (
            round(loss_recorded / expected, 4) if expected else None
        )
        if loss_total is None:
            block["field_reasons"]["loss_dc_kwh"] = "no_known_figures"
        else:
            block["loss_dc_kwh"] = round(loss_total, 4)
        if recorded == 0:
            block["reason"] = "no_known_figures"
        return block
    except Exception:
        block["reason"] = "read_failed"
        return block


REGRET_ATTRIBUTION_DAYS = 7
_ATTRIBUTION_EUR_FIELDS = (
    "forecast_load",
    "forecast_pv",
    "price",
    "non_executable",
    "execution",
    "model",
    "unknown",
)


def _regret_attribution_block(coordinator: Any) -> dict[str, Any]:
    """Per-day regret attribution of the last 7 closed days and recurring flags.

    Read-only. Dates, numbers and reason codes only. Never raises: without an
    evidence store or without data the lists are empty and ``reason`` says why.
    """
    block: dict[str, Any] = {
        "days": [],
        "recurring": recurring_categories([]),
        "reason": None,
    }
    store = getattr(coordinator, "evidence_store", None)
    if store is None:
        block["reason"] = "evidence store not available"
        return block
    try:
        summaries = []
        for day in store.days():
            section = (store.get_day(day) or {}).get(SECTION_ATTRIBUTION)
            if section is not None:
                summaries.append(day_summary(section, day))
        summaries = summaries[-REGRET_ATTRIBUTION_DAYS:]
        if not summaries:
            block["reason"] = "no attribution stored yet"
            return block
        for s in summaries:
            row: dict[str, Any] = {"date": s["date"], "regret_eur": s["regret_eur"]}
            for cat in _ATTRIBUTION_EUR_FIELDS:
                row[f"{cat}_eur"] = s["categories"][cat]
            row.update(
                unknown_share=s["unknown_share"],
                status=s["status"],
                reason=s["reason"],
            )
            block["days"].append(row)
        block["recurring"] = recurring_categories(summaries)
    except Exception:
        block["days"] = []
        block["recurring"] = recurring_categories([])
        block["reason"] = "evidence store could not be read"
    return block


def _forecast_load_eur_by_day(coordinator: Any) -> dict[str, float]:
    """Stored ``forecast_load`` regret euro per day; {} without data. Never raises."""
    store = getattr(coordinator, "evidence_store", None)
    if store is None:
        return {}
    out: dict[str, float] = {}
    try:
        for day in store.days():
            section = (store.get_day(day) or {}).get(SECTION_ATTRIBUTION)
            if section is None:
                continue
            value = day_summary(section, day)["categories"]["forecast_load"]
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[str(day)] = float(value)
    except Exception:
        return {}
    return out


def _outage_work_mode_block(coordinator: Any, hass: HomeAssistant) -> dict[str, Any]:
    """Effective work-mode entity, scope, last value and whether code 2 counts."""
    try:
        entity, scope = coordinator._effective_work_mode()
    except Exception:
        entity, scope = None, "none"
    state = hass.states.get(entity) if entity else None
    try:
        counts = numeric_ups_counts(entry_options(coordinator), entity is not None)
    except Exception:
        counts = False
    return {
        "entity": entity,
        "scope": scope,
        "last_value": None if state is None else state.state,
        "numeric_ups_code_counts": bool(entity) and counts,
    }


def _plan_meta_block(coordinator: Any) -> dict[str, Any]:
    """When the current LP plan was computed, so a report can refuse a newer one."""
    view_fn = getattr(coordinator, "lp_plan_view", None)
    view = view_fn() if callable(view_fn) else None
    if view is None:
        return {
            "generated_at": None,
            "anchor": None,
            "step_h": None,
            "reason": "no LP plan view yet",
        }
    generated = getattr(view, "generated_at", None)
    block: dict[str, Any] = {
        "generated_at": None if generated is None else generated.isoformat(),
        "anchor": view.anchor.isoformat(),
        "step_h": view.step_h,
    }
    if generated is None:
        block["reason"] = "plan view carries no generation time"
    return block


_WEAR_AUDIT_MAX_DAYS: Final = 31
_WEAR_AUDIT_TOLERANCE: Final = 1e-6


def _audit_rate(value: Any) -> float | None:
    """A finite non-negative rate, else ``None`` (unknown, never 0)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return float(value)


def _wear_rate_audit(coordinator: Any, applied_now: Any) -> dict[str, Any]:
    """Applied rate now next to the sealed and evaluation day rates.

    Read-only and total: an unreadable source gives an empty list and a
    ``reason``. Capped at the newest ``_WEAR_AUDIT_MAX_DAYS`` days. A day is a
    mismatch only when both rates exist and differ by more than 1e-6.
    ``sealed_cpy_unknown_days`` lists sealed days whose stored ``wear_inputs``
    say ``cpy_known`` is false (days without stored inputs are not listed).
    ``applied_now_mismatch`` is the flag: true when a sealed day's stored rate
    differs by more than that from ``average * marginal_factor`` of its own
    stored ``wear_inputs`` (the live rate moves continuously, so a day is not
    compared with it). ``applied_now_mismatch_days`` lists exactly those
    inconsistent days, so the flag is true if and only if the list is not
    empty; it does not depend on ``applied_now`` (which may be ``None``).
    ``reference_unknown_days`` lists sealed days without usable stored inputs
    (no ``wear_inputs``, or no numeric average or factor); they are never a
    mismatch.
    """
    audit: dict[str, Any] = {
        "applied_now": applied_now,
        "sealed_days": [],
        "evaluation_days": [],
        "mismatch_days": [],
        "applied_now_mismatch_days": [],
        "applied_now_mismatch": False,
        "reference_unknown_days": [],
        "sealed_cpy_unknown_days": [],
    }
    reasons: list[str] = []
    sealed: list[dict[str, Any]] = []
    unknown_cpy: list[str] = []
    own_mismatch: list[str] = []
    ref_unknown: list[str] = []
    try:
        days = coordinator.ems_shadow.net_return.sealed_days()
        for d in days[-_WEAR_AUDIT_MAX_DAYS:]:
            inputs = getattr(d, "wear_inputs", None)
            if isinstance(inputs, dict) and inputs.get("cpy_known") is False:
                unknown_cpy.append(d.date)
            average = (
                _audit_rate(inputs.get("average")) if isinstance(inputs, dict) else None
            )
            factor = (
                _audit_rate(inputs.get("marginal_factor"))
                if isinstance(inputs, dict)
                else None
            )
            if average is None or factor is None:
                ref_unknown.append(d.date)
                continue
            rate = _audit_rate(getattr(d, "wear_rate_eur_per_dc_kwh", None))
            if (
                rate is not None
                and abs(rate - average * factor) > _WEAR_AUDIT_TOLERANCE
            ):
                own_mismatch.append(d.date)
        sealed = [
            {
                "date": d.date,
                "rate": _audit_rate(getattr(d, "wear_rate_eur_per_dc_kwh", None)),
            }
            for d in days
        ][-_WEAR_AUDIT_MAX_DAYS:]
    except Exception as err:
        reasons.append(f"sealed days unreadable ({type(err).__name__})")
    evaluation: list[dict[str, Any]] = []
    try:
        store = coordinator.evidence_store
        if store is None:
            raise LookupError("no evidence store")
        for day in store.days()[-_WEAR_AUDIT_MAX_DAYS:]:
            record = read_record(store.get_day(day))
            assumptions = (record or {}).get("assumptions")
            rate = (
                _audit_rate(assumptions.get("wear_eur_per_dc_kwh"))
                if isinstance(assumptions, dict)
                else None
            )
            evaluation.append({"date": day, "rate": rate})
    except Exception as err:
        evaluation = []
        reasons.append(f"evaluation days unreadable ({type(err).__name__})")
    audit["sealed_cpy_unknown_days"] = unknown_cpy
    audit["reference_unknown_days"] = ref_unknown
    audit["applied_now_mismatch_days"] = sorted(own_mismatch)
    audit["applied_now_mismatch"] = bool(own_mismatch)
    sealed_by_date = {e["date"]: e["rate"] for e in sealed}
    eval_by_date = {e["date"]: e["rate"] for e in evaluation}
    audit["sealed_days"] = sealed
    audit["evaluation_days"] = evaluation
    audit["mismatch_days"] = sorted(
        d
        for d, rate in sealed_by_date.items()
        if rate is not None
        and eval_by_date.get(d) is not None
        and abs(rate - eval_by_date[d]) > _WEAR_AUDIT_TOLERANCE
    )
    if reasons:
        audit["reason"] = "; ".join(reasons)
    return audit


def _hold_value_shadow_block(coordinator: Any) -> dict[str, Any]:
    """Shadow hold value and the worthy rule with it; display only, steers nothing."""
    shadow = getattr(coordinator, "hold_value_shadow", None)
    if not isinstance(shadow, dict):
        return {
            "hold_value_eur_shadow": None,
            "hold_value_reason": "not_evaluated",
            "hold_value_eur_old": None,
            "hold_value_eur_corrected": None,
            "option_on": None,
            "worthy_with_hold_value_shadow": None,
            "worthy_real": None,
            "steers_nothing": True,
        }
    return dict(shadow)


def _hold_amounts_block(coordinator: Any) -> dict[str, Any]:
    """The hold amounts side by side, each labelled; display only.

    ``hold_value_gate_eur`` is the value the reserve gate gets at write time
    (not necessarily from the same hold run as the others). Never raises;
    missing inputs give ``None``.
    """
    out: dict[str, Any] = {
        "hold_value_gate_eur": None,
        "gate_source": None,
        "display_multiday_net_eur": None,
        "hold_value_cumulative_eur": None,
        "hold_value_uncapped_eur": None,
    }
    try:
        config = getattr(coordinator, "config", None)
        worthy = getattr(config, "hold_value_worthy", False) is True
        out["hold_value_gate_eur"], out["gate_source"] = _hold_gate_choice(
            coordinator, worthy
        )
        uncapped, cumulative = _holding_values(coordinator)
        out["hold_value_uncapped_eur"] = uncapped
        out["hold_value_cumulative_eur"] = cumulative
        display = getattr(
            getattr(coordinator, "decision_explanation", None),
            "display_benefit_eur",
            None,
        )
        out["display_multiday_net_eur"] = display
    except Exception:  # diagnostics never raise
        pass
    return out


WRITE_BUDGET_SHADOW_KEYS: Final = (
    "extra_financial_writes",
    "within_budget",
    "extra_value_eur",
    "reserve_or_floor_violations",
    "hold_discharge_violations",
    "night_charge_or_emergency_conflicts",
)


def _write_budget_shadow_block(coordinator: Any) -> dict[str, Any]:
    """Per-day write-budget shadow figures; display only, steers nothing.

    ``{"available": False}`` without the shadow store. Never raises.
    """
    try:
        if getattr(coordinator, "write_budget_shadow_store", None) is None:
            return {"available": False}
        days = getattr(coordinator, "write_budget_shadow_days", None)
        days = days if isinstance(days, dict) else {}

        def _six(day: Any) -> dict[str, Any]:
            out = {k: day.get(k) for k in WRITE_BUDGET_SHADOW_KEYS}
            scen = day.get("scenarios")
            out["scenarios"] = {
                str(name): {k: fig.get(k) for k in WRITE_BUDGET_SHADOW_KEYS}
                for name, fig in (scen if isinstance(scen, dict) else {}).items()
                if isinstance(fig, dict)
            }
            return out

        today_key = _hgc.day_key(dt_util.utcnow(), dt_util.get_default_time_zone())
        today = days.get(today_key)
        config = getattr(coordinator, "config", None)
        return {
            "available": True,
            "today": _six(today) if isinstance(today, dict) else None,
            "recent_days": {
                str(k): _six(v)
                for k, v in sorted(days.items())
                if k != today_key and isinstance(v, dict)
            },
            "options": {
                "financial_raise_min_benefit_floor": bool(
                    getattr(config, "financial_raise_min_benefit_floor", False)
                ),
                "release_last_slot_without_night_charge": bool(
                    getattr(config, "release_last_slot_without_night_charge", False)
                ),
            },
            "steers_nothing": True,
        }
    except Exception:  # diagnostics never raise
        return {"available": False}


def _plan_residual_explain_block(coordinator: Any) -> dict[str, Any]:
    """Why the plan may leave energy above reserve unused overnight (#4511).

    Read-only; any failure gives null fields, never an error.
    """
    view = reserve_kwh = rows = raw = hurdle = None
    try:
        view = coordinator.display_plan_view()
        if view is not None:
            allow = bool(getattr(coordinator.config, "allow_grid_charging", True))
            dwell = bool(getattr(coordinator.config, "dwell_run_shift", False))
            rows = plan_to_quarter_rows(
                view.plan, view.anchor, allow, dwell_run_shift=dwell
            )
            raw = plan_to_quarter_rows(
                view.plan, view.anchor, allow, smooth_battery_states=False
            )
        plan = getattr(coordinator, "battery_plan", None)
        limits = getattr(getattr(plan, "state", None), "limits", None)
        reserve = getattr(plan, "reserve", None)
        if limits is not None and reserve is not None:
            reserve_kwh = limits.energy_for_soc(reserve.write_floor_percent)
        hurdle = hurdle_report(coordinator, dt_util.now())
    except Exception:  # a diagnostics block never breaks the report
        view = rows = raw = hurdle = None
    insight = getattr(coordinator, "insight", None)
    return build_plan_residual(
        view=view,
        raw_rows=raw or (),
        smoothed_rows=rows or (),
        reserve_kwh=reserve_kwh,
        hurdle=hurdle,
        terminal_basis=getattr(insight, "plan_terminal_basis", None),
        as_local=dt_util.as_local,
    )


def _missed_night_charge_block(coordinator: Any) -> dict[str, Any]:
    """Avoided price difference of charging more at night (read-only).

    Reads the rows the ``lp_plan_series`` sensor publishes; without a plan view,
    without rows or on any error every value is ``None`` and ``series_basis``
    is ``none``. Rule Q of the monitor reads ``value_eur``.
    """
    keys = ("missed_kwh_ac", "value_eur", "basis", "naive_top_quarter_eur")
    empty: dict[str, Any] = {**dict.fromkeys(keys), "series_basis": "none"}
    try:
        from .ems.insight.missed_night_charge import missed_night_charge_value
        from .sensor import _lp_series

        rows = _lp_series(coordinator)
        if not rows:
            return empty
        view = coordinator.display_plan_view()
        config = coordinator.config
        limits = coordinator.battery_plan.state.limits
        out = missed_night_charge_value(
            rows,
            local_hour_of=lambda s: dt_util.as_local(datetime.fromisoformat(s)).hour,
            charge_kw_limit=float(config.battery_max_charge_kw),
            max_soc_kwh=float(limits.energy_for_soc(100.0)),
            eta=float(config.battery_round_trip_efficiency_percent) / 100.0,
            step_h=float(view.step_h),
        )
        return {**{k: out[k] for k in keys}, "series_basis": "lp_plan_series"}
    except Exception:  # a diagnostics block never breaks the report
        return empty


def _payback_window_reasons(day: Any) -> dict[str, float]:
    """Minutes per cause of an incomplete day; ``{}`` for a complete day."""
    from .sensor_provider import payback_day_reasons

    return payback_day_reasons(day)


def _payback_window_block(coordinator: Any) -> dict[str, Any]:
    """Per sealed battery day in the payback window: complete flag and reasons.

    Follows the battery device the payback sensor uses, with the same purchase
    date filter and the same trailing window. Diagnostics only.
    """
    try:
        from .const import ROI_MIN_SAMPLE_DAYS, ROI_TRAILING_LONG_DAYS
        from .sensor_provider import (
            _investment_date,
            battery_sealed_days,
            day_counts_for_payback,
            payback_day_coverage,
        )

        invested_on = _investment_date(coordinator, "battery")
        counted = tuple(
            d
            for d in (battery_sealed_days(coordinator) or ())
            if invested_on is None or d.date >= invested_on.isoformat()
        )
        complete = [d for d in counted if day_counts_for_payback(d)]
        window = complete[-ROI_TRAILING_LONG_DAYS:]
        # Within the cap every counted day is listed (incomplete ones included);
        # beyond it the listing starts at the oldest day of the window.
        first = window[0].date if len(complete) > len(window) else ""
        listed = [d for d in counted if d.date >= first]
        return {
            "days": [
                {
                    "date": d.date,
                    "complete": bool(d.complete),
                    "incomplete_minutes": float(d.incomplete_minutes),
                    "covered_share": round(payback_day_coverage(d), 4),
                    "counts_for_payback": day_counts_for_payback(d),
                    "reasons": _payback_window_reasons(d),
                }
                for d in listed
            ],
            "sample_days": len(window),
            "complete_days": len(window),
            "needed_days": ROI_MIN_SAMPLE_DAYS,
            "invested_on": None if invested_on is None else invested_on.isoformat(),
        }
    except Exception as err:  # diagnostics must never break the report
        return {"error": f"{type(err).__name__}: {err}"}


def _wear_cost_block(coordinator: Any) -> dict[str, Any]:
    """The one wear value the plan and the counters use, and where it came from."""
    wear = resolved_wear_dc(coordinator, apply_raise=WEAR_APPLY_RAISE)
    inputs = wear.inputs
    # ``unit`` names ``value``; the two explicit fields state both unit values
    # (throughput = discharge value / ``throughput_factor``, charge and
    # discharge each count). ``trade_hurdle``: hurdle and binding margin.
    # ``eur_per_equivalent_full_cycle`` is value x used capacity (display only).
    wear_value = wear.eur_per_dc_kwh
    used_kwh = inputs.get("used_capacity_kwh")
    cycle_cost = None
    if (
        isinstance(wear_value, (int, float))
        and not isinstance(wear_value, bool)
        and wear_value > 0
        and isinstance(used_kwh, (int, float))
        and not isinstance(used_kwh, bool)
        and used_kwh > 0
    ):
        cycle_cost = wear_value * used_kwh
    return {
        "value": wear.eur_per_dc_kwh,
        "unit": _WEAR_VALUE_UNIT,
        "eur_per_dc_kwh_discharged": wear.eur_per_dc_kwh,
        "eur_per_kwh_throughput": wear.eur_per_kwh_throughput,
        "throughput_unit": WEAR_UNIT,
        "throughput_factor": 2,
        "eur_per_equivalent_full_cycle": cycle_cost,
        "eur_per_equivalent_full_cycle_note": (
            "Average: wear rate x used capacity; assumes equal charge and "
            "discharge per cycle. Wear today is charged on DC discharge only, "
            "so a discharge-heavy day deviates."
        ),
        "source": wear.source,
        "capacity_source": inputs.get("capacity_source"),
        "warranty_basis": {
            "warranty_cycles": inputs.get("warranty_cycles"),
            "residual_value_percent": inputs.get("residual_value_percent"),
            # False: the fallback wear is not derived, so no residual is used
            # (the value above is None; warranty_terms lists the applied one).
            "residual_applied_in_wear": inputs.get("residual_applied_in_wear"),
        },
        "inputs": {
            "net_investment_eur": inputs.get("net_investment_eur"),
            "capacity_kwh": inputs.get("capacity_kwh"),
            "nominal_capacity_kwh": inputs.get("nominal_capacity_kwh"),
            "learned_capacity_kwh": inputs.get("learned_capacity_kwh"),
            "used_capacity_kwh": inputs.get("used_capacity_kwh"),
            "capacity_range_frac": inputs.get("capacity_range_frac"),
            "warranty_cycles": inputs.get("warranty_cycles"),
            "residual_value_percent": inputs.get("residual_value_percent"),
        },
        "trade_hurdle": hurdle_report(coordinator, dt_util.now()),
        "base_value": inputs.get("wear_basis_eur_per_dc_kwh"),
        "marginal_factor": inputs.get("marginal_factor"),
        "cpy_est": inputs.get("cpy_est"),
        # None when the estimate is available; else why the factor is 1.0.
        "cpy_unavailable_reason": cpy_unavailable_reason_for(coordinator),
        "days_of_data": _wear_days_of_data(coordinator),
        "evidence_breakdown": _wear_evidence_breakdown(coordinator),
        "calendar_life_years": inputs.get("calendar_life_years"),
        "calendar_life_years_source": inputs.get("calendar_life_years_source"),
        "marginal_wear_floor": inputs.get("marginal_wear_floor"),
        "marginal_wear_floor_source": inputs.get("marginal_wear_floor_source"),
        "wear_basis": inputs.get("wear_basis"),
        "expected_cycles_over_warranty": inputs.get("expected_cycles_over_warranty"),
        "wear_basis_eur_per_dc_kwh": inputs.get("wear_basis_eur_per_dc_kwh"),
        "expected_life_cycles": inputs.get("expected_life_cycles"),
        "capacity_kwh": inputs.get("capacity_kwh"),
        "value_per_kwh_throughput": wear.eur_per_kwh_throughput,
        "cost_per_full_cycle": cycle_cost,
        "average_eur_per_dc_kwh": inputs.get("average_eur_per_dc_kwh"),
        "undiscounted_eur_per_dc_kwh": inputs.get("undiscounted_eur_per_dc_kwh"),
        "applied_eur_per_dc_kwh": inputs.get("applied_eur_per_dc_kwh"),
        # Diagnostic only, never fed to the planner.
        "stress_eur_per_dc_kwh": inputs.get("stress_eur_per_dc_kwh"),
        "evidence_days": inputs.get("evidence_days"),
        # A stored option is only a floor; true when a value above 0 is stored.
        "floor_from_option": inputs.get("floor_eur_per_ac_kwh") is not None,
        "floor_eur_per_ac_kwh": inputs.get("floor_eur_per_ac_kwh"),
        "floor_eur_per_dc_kwh": inputs.get("floor_eur_per_dc_kwh"),
        "floor_binding": bool(inputs.get("floor_binding")),
        # Display only: SoH is an estimate (learned capacity, a median of
        # learned swings, over nominal); the nominal-based wear shows how far
        # ageing moves the cost per kWh. The planner uses neither.
        "soh_percent": inputs.get("soh_percent"),
        "wear_eur_per_dc_kwh_at_nominal_capacity": inputs.get(
            "wear_eur_per_dc_kwh_at_nominal_capacity"
        ),
        "nominal_floor_binding": bool(inputs.get("nominal_floor_binding")),
        "warranty_terms": inputs.get("warranty_terms"),
        "formula": _WEAR_FORMULA,
        "basis": "dc_discharge",
        "time_bound": _time_bound_block(coordinator),
        "calendar_ageing": _calendar_ageing_block(coordinator, inputs),
        # Display only: one source per figure behind the applied wear.
        "wear_derivation_chain": build_wear_derivation_chain(
            inputs, inputs.get("applied_eur_per_dc_kwh")
        ),
        "wear_rate_audit": _wear_rate_audit(coordinator, wear.eur_per_dc_kwh),
    }


def _wear_days_of_data(coordinator: Any) -> int | None:
    """Counted days behind the cycles-per-year estimate (None without a window)."""
    days = getattr(getattr(coordinator, "wear_exposure", None), "days", None)
    if not isinstance(days, dict):
        return None
    try:
        return cycles_per_year_estimate(days, None)[1]
    except Exception:
        return None


def _wear_evidence_breakdown(coordinator: Any) -> dict[str, int | None] | None:
    """Why days are (not) counted: counts only; None without a window."""
    state = getattr(coordinator, "wear_exposure", None)
    days = getattr(state, "days", None)
    if not isinstance(days, dict):
        return None
    try:
        out: dict[str, int | None] = dict(evidence_breakdown(days))
        dropped = getattr(state, "dropped_on_restore", None)
        out["dropped_on_restore"] = dropped if isinstance(dropped, int) else None
        return out
    except Exception:
        return None


def _time_bound_block(coordinator: Any) -> dict[str, Any]:
    """Annualised cycles against the warranty years; reads defensively."""
    state = getattr(coordinator, "wear_exposure", None)
    days = getattr(state, "days", None)
    config = getattr(coordinator, "config", None)
    capacity = getattr(config, "battery_capacity_kwh", None)
    if not (isinstance(capacity, int | float) and capacity > 0):
        plan_inputs = getattr(
            getattr(coordinator, "battery_plan", None), "inputs", None
        )
        capacity = getattr(plan_inputs, "capacity_kwh", None)
    # Warranty cycles come from the sourced terms, not from the life option.
    cycles = warranty_terms()["guaranteed_throughput_cycles"].value
    lifetime = getattr(state, "lifetime", None)
    return time_bound_report(
        days if isinstance(days, dict) else {},
        capacity,
        cycles,
        expected_life_cycles=resolve_expected_life_cycles(entry_options(coordinator)),
        lifetime=lifetime() if callable(lifetime) else None,
    )


def _calendar_ageing_block(coordinator: Any, inputs: dict[str, Any]) -> dict[str, Any]:
    """Calendar ageing per day and expected remaining life; display only."""
    state = getattr(coordinator, "wear_exposure", None)
    days = getattr(state, "days", None)
    share = CALENDAR_AGEING_SHARE
    report = calendar_ageing_report(
        days if isinstance(days, dict) else {},
        inputs.get("capacity_kwh"),
        warranty_terms()["guaranteed_throughput_cycles"].value,
        inputs.get("warranty_years"),
        inputs.get("net_investment_eur"),
        inputs.get("residual_value_percent"),
        share["value"],
    )
    return {
        "expected_remaining_years": report["expected_remaining_years"],
        "binding_limit": report["binding_limit"],
        "calendar_eur_per_day": report["calendar_eur_per_day"],
        "calendar_share": share["value"],
        "source": share["source"],
        "status": "confirmed" if share["status"] == "confirmed" else "aanname",
    }


def _probe_block_row(row: Any, last_read: float) -> dict[str, Any]:
    """One configuration block: raw values and the addresses that changed."""
    read_at = row.read_at if row.read_at is not None else last_read
    age = max(0.0, time.monotonic() - float(read_at))
    return {
        "name": row.name,
        "start": f"0x{row.start:04X}",
        "count": row.count,
        "status": row.status,
        "reason": row.reason,
        "values": None if row.values is None else list(row.values),
        "changed": (
            None
            if row.changed is None
            else [
                {"address": f"0x{a:04X}", "previous": p, "current": c}
                for a, p, c in row.changed
            ]
        ),
        "read_at": (dt_util.utcnow() - timedelta(seconds=age)).isoformat(),
    }


#: Off-grid (EPS) supply safety of the raised reserve. A constant, not a
#: measurement: no test or read-back proves that a raised reserve keeps
#: off-grid supply safe, so it is ``False`` / ``"unproven"`` and never ``True``
#: in this release.
EPS_SAFE: Final = False
EPS_SAFE_STATE: Final = "unproven"


def backup_reserve_block(writer: Any, now_iso: str | None = None) -> dict[str, Any]:
    """The one guard block: guard choice, reason and read-back.

    Intent and counters, never a register. A missing writer reports the unarmed
    shape with the reason ``option_off``.
    """
    block = _backup_reserve_snapshot(writer, now_iso)
    fields = getattr(writer, "lifetime_fields", None)
    try:
        block.update(fields(now_iso) if callable(fields) else LIFETIME_FIELDS_EMPTY)
    except Exception:
        block.update(LIFETIME_FIELDS_EMPTY)
    block["eps_safe"] = EPS_SAFE
    block["eps_safe_state"] = EPS_SAFE_STATE
    return block


_TRACE_FIELDS: Final = (
    "planned_battery_kwh",
    "measured_battery_kwh",
    "measured_battery_kw",
    "commanded_battery_kw",
    "planned_action",
    "soc_start_pct",
    "soc_end_pct",
    "command_written",
    "measured_reason",
    "reserve_pct",
    "hold_active",
    "battery_held",
)


def _export_row_trace(coordinator: Any) -> dict[str, Any] | None:
    """Last ``export_row_trace`` record of the live selector; never raises."""
    try:
        source = coordinator.ems_shadow.non_steerable_source
        record = getattr(source, "export_row_trace", None)
        return dict(record) if isinstance(record, dict) else None
    except Exception:
        return None


def _restart_window(coordinator: Any) -> tuple[bool, datetime | None]:
    """(marker_honoured, armed_at) of the live selector; never raises."""
    try:
        source = coordinator.ems_shadow.non_steerable_source
        honoured = getattr(source, "marker_honoured", False) is True
        armed = getattr(source, "armed_at", None)
        return honoured, armed if isinstance(armed, datetime) else None
    except Exception:
        return False, None


def practice_evidence_block(coordinator: Any) -> dict[str, Any]:
    """Proven practice events (observe only), derived from the current inputs."""
    now = dt_util.utcnow()
    snapshot = _backup_reserve_snapshot(
        getattr(coordinator, "backup_reserve", None), now.isoformat()
    )
    traces: list[dict[str, Any]] = []
    honoured, armed_at = _restart_window(coordinator)
    window = timedelta(minutes=15 * PRACTICE_RESTART_WINDOW_QUARTERS)
    try:
        ring = coordinator.ems_shadow.plan_execution.traces
        for trace in list(ring):
            row = {name: getattr(trace, name, None) for name in _TRACE_FIELDS}
            start = getattr(trace, "slot_start", None)
            row["slot_start"] = start.isoformat() if start is not None else None
            try:
                row["after_restart"] = bool(
                    honoured
                    and armed_at is not None
                    and timedelta(0) <= start - armed_at < window
                )
            except Exception:
                row["after_restart"] = False
            traces.append(row)
    except Exception:
        traces = []
    export_prices: dict[str, float | None] = {}
    try:
        store = getattr(coordinator, "evidence_store", None)
        rows = store.recent_quarter_history(QUARTER_HISTORY_LIMIT) if store else []
        for row in rows:
            key = _quarter_key(row.get("quarter_start"))
            price = row.get("export_price_eur_kwh")
            if key and isinstance(price, int | float) and not isinstance(price, bool):
                export_prices[key] = float(price)
    except Exception:
        export_prices = {}
    return build_practice_evidence(
        snapshot,
        now,
        traces,
        export_prices,
        battery_spec=baseline_battery_spec(coordinator, now),
    )


def _backup_reserve_snapshot(writer: Any, now_iso: str | None = None) -> dict[str, Any]:
    snapshot = getattr(writer, "snapshot", None)
    if callable(snapshot):
        try:
            return dict(snapshot(now_iso=now_iso))
        except TypeError:
            try:
                return dict(snapshot())
            except Exception:
                pass
        except Exception:
            pass
    return {
        "post_write_peak": {
            "peak_kw": None,
            "window_start_at": None,
            "write_level": None,
            "ceiling_kw": None,
            "above_ceiling": False,
            "window_closed": False,
            "write_kind": None,
            "previous_level": None,
            "direction": None,
            "first_above_ceiling_after_s": None,
            "peak_export_kw": None,
            "samples_above_ceiling": 0,
            "seconds_above_ceiling": 0.0,
        },
        "reserve_guard": "ems_fallback",
        "reserve_guard_reason": "writer_not_armed",
        "resolved_level": None,
        "target_pct": None,
        "target_source": None,
        "last_written_pct": None,
        "would_be_worthy": {
            "worthy": None,
            "would_be_worthy": None,
            "reason": "not_evaluated",
            "hold_value_eur": None,
            "steers_nothing": True,
        },
        "pending_pct": None,
        "intended_write_pct": None,
        "readback_pct": None,
        "readback_age_s": None,
        "readback_target_differs": False,
        "readback_target_differs_since_s": None,
        "last_write_at": None,
        "writes_today": 0,
        "writes_today_emergency": 0,
        "writes_today_financial": 0,
        "writes_today_financial_end": 0,
        "writes_today_financial_reassert": 0,
        "writes_total": 0,
        "financial_hold_available": False,
        "financial_writes_remaining": 0,
        "financial_slots_reserved": FINANCIAL_RESTORE_RESERVED_WRITES,
        "financial_charge_slots_reserved": FINANCIAL_CHARGE_PROTECT_WRITES,
        "financial_charge_ahead": False,
        "financial_protects_charge": False,
        "slot_protection": False,
        "day_hold_planned": False,
        "last_slot_released_no_night_charge": False,
        "financial_plan_slots": FINANCIAL_MAX_WRITES_PER_DAY
        - FINANCIAL_RESTORE_RESERVED_WRITES,
        "write_log_today": [],
        "write_history": [],
        "financial_write_summary": {
            "low_benefit_writes": 0,
            "hold_skips": {},
            "unprotected_holds": [],
        },
        "unprotected_valuable_hold": {
            "active": False,
            "hold_value_eur": None,
            "reason": None,
            "since": None,
            "valuable_windows": 0,
        },
        "last_hold_benefit": None,
        "financial_target": None,
        "financial_target_capped": None,
        "financial_until": None,
        "raised_reserve_active": False,
        "raised_reserve_until": None,
        "raised_reserve_stays_if_ha_down": False,
        "emergency_level": None,
        "effective_level": None,
        "last_decision_reason": None,
        "last_return_to_emergency_at": None,
        "release_failed": False,
        "release_failed_at": None,
        "last_unload_path": None,
        "last_start_path": None,
        "restored_hold_state": "none",
        "release_withheld": None,
        "mismatch": False,
        "armed": False,
        "reason": "option_off",
        "time_period_flag": None,
    }


def _probe_interval_seconds(probe: Any) -> int:
    """Configured probe interval; the default when there is no probe."""
    interval = getattr(probe, "interval", None)
    if isinstance(interval, (int, float)) and not isinstance(interval, bool):
        return int(interval)
    return int(PROBE_INTERVAL_SECONDS)


def register_probe_block(probe: Any) -> dict[str, Any]:
    """Read-only register probe snapshot; hex addresses only, no writes.

    A missing probe, one without a source or one that has not run yet reports
    ``enabled: false`` and no registers.
    """
    block: dict[str, Any] = {
        "enabled": False,
        "last_read_at": None,
        "interval_seconds": _probe_interval_seconds(probe),
        "registers": {},
        "blocks": [],
    }
    result = getattr(probe, "result", None)
    if result is None or result.last_read is None:
        return block
    by_address = {r.address: r for r in result.registers}
    rows = [by_address.get(a) for a in PROBE_REGISTERS]
    if all(r is None or r.reason == REASON_NO_SOURCE for r in rows):
        return block
    block["enabled"] = True
    # The runner stamps a monotonic clock; show it as a wall-clock time.
    age = max(0.0, time.monotonic() - float(result.last_read))
    block["last_read_at"] = (dt_util.utcnow() - timedelta(seconds=age)).isoformat()
    block["blocks"] = [_probe_block_row(b, result.last_read) for b in result.blocks]
    for address, row in zip(PROBE_REGISTERS, rows, strict=True):
        key = f"0x{address:04X}"
        if row is None:
            block["registers"][key] = {
                "status": STATUS_UNAVAILABLE,
                "raw": None,
                "reason": REASON_NO_SOURCE,
            }
        else:
            block["registers"][key] = {
                "status": row.status,
                "raw": row.raw,
                "reason": row.reason,
            }
    return block


def _control_block(hass: HomeAssistant, coordinator: Any) -> Any:
    """``control_report`` with ``device`` read now and stamped with its age.

    The stored report is built once per refresh, so its device block can be
    minutes old. A pure read of Home Assistant states replaces it; if that
    fails the stored block stays, aged from its own ``read_at``. Never writes.

    The ``execution`` block is overlaid the same way with the coordinator's live
    lifecycle, ownership state and last-send time (``last_successful_write`` =
    last command sent, not confirmed), stamped ``live_overlay_at``. A copy is
    returned; the stored report is never mutated, and if the overlay raises the
    stored ``execution`` block stays.
    """
    report = coordinator.control_report
    if not isinstance(report, dict) or not isinstance(report.get("device"), dict):
        return report
    now = dt_util.utcnow()
    execution = report.get("execution")
    try:
        snapshot = read_snapshot(hass, options=coordinator._schedule_options)
        device = {
            **snapshot.as_dict(),
            "read_at": now.isoformat(),
            "age_s": 0.0,
        }
        if isinstance(execution, dict):
            try:
                execution = {
                    **execution,
                    **coordinator._live_execution_overlay(snapshot, now),
                }
            except Exception:
                execution = report.get("execution")
    except Exception:
        device = dict(report["device"])
        age = None
        try:
            read_at = dt_util.parse_datetime(str(device.get("read_at")))
            if read_at is not None:
                if read_at.tzinfo is None:
                    read_at = read_at.replace(tzinfo=UTC)
                age = max(0.0, (now - read_at).total_seconds())
        except Exception:
            age = None
        device["age_s"] = age
    # Option ``serialize_control_writes``: writes skipped because an earlier write
    # to the same entity was still in flight. Always 0 while the option is off.
    guard = getattr(coordinator, "control_write_guard", None)
    skipped = {"skipped_overlapping_writes": int(getattr(guard, "skipped", 0) or 0)}
    if execution is report.get("execution"):
        return {**report, "device": device, **skipped}
    return {**report, "device": device, "execution": execution, **skipped}


#: Largest serialised pre-rebuild dashboard config shown in diagnostics (bytes).
_DASHBOARD_BACKUP_CAP_BYTES: Final = 200 * 1024


async def _dashboard_block(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry, coordinator: Any
) -> dict[str, Any]:
    """Dashboard sync outcome plus the presence of the pre-rebuild backup.

    The backed-up config is included redacted and bounded: over
    ``_DASHBOARD_BACKUP_CAP_BYTES`` it is replaced by a truncated marker. The
    ``backup_hash`` is of the unredacted config (same function as
    ``stored_hash`` and ``live_hash``), so the content can be matched.
    """
    block: dict[str, Any] = {
        "stored_hash": None,
        "live_hash": None,
        "generated_version": None,
        "stored_version": None,
        "language": None,
        "backup_present": False,
        "backup_version": None,
        "backup_saved_at": None,
        "backup_config": None,
        "backup_hash": None,
    }
    block.update(dashboard_state(coordinator))
    try:
        backup = await dashboard_backup_store(hass, entry.entry_id).async_load()
    except Exception:  # diagnostics must not fail on a broken store
        backup = None
    if isinstance(backup, dict) and backup.get("config"):
        block["backup_present"] = True
        block["backup_version"] = backup.get("version")
        block["backup_saved_at"] = backup.get("saved_at")
        _add_backup_config(block, backup["config"])
    return block


def _add_backup_config(block: dict[str, Any], config: object) -> None:
    """Add the redacted, size-capped backup config and its hash (read-only)."""
    if not isinstance(config, dict):
        return
    try:
        block["backup_hash"] = config_hash(config)
        size = len(json.dumps(config, sort_keys=True).encode("utf-8"))
        if size > _DASHBOARD_BACKUP_CAP_BYTES:
            block["backup_config"] = {
                "truncated": True,
                "size_bytes": size,
                "cap_bytes": _DASHBOARD_BACKUP_CAP_BYTES,
            }
        else:
            to_redact = _ENTRY_REDACT_FLOOR | _secret_like_keys(config)
            block["backup_config"] = async_redact_data(config, to_redact)
    except (TypeError, ValueError):  # a malformed backup must not break diagnostics
        block["backup_config"] = None
        block["backup_hash"] = None


def ev_write_evidence(ev_write: EvWriteState, now: datetime) -> dict[str, Any]:
    """Read-only evidence of the EV write path; nothing here steers a write."""
    written_at = ev_write.written_at
    readback = ev_write.last_readback
    written = ev_write.last_written
    return {
        "max_written_a": ev_write.max_written,
        "writes_over_16a": ev_write.writes_over_limit,
        "last_written_a": written,
        "last_readback_a": readback,
        "readback_at": (
            ev_write.readback_at.isoformat() if ev_write.readback_at else None
        ),
        "readback_matches_write": (
            None
            if written is None or readback is None
            else abs(readback - written) <= EV_LIMIT_TOLERANCE_A
        ),
        "ttl_age_min": (
            None
            if written_at is None
            else round((now - written_at).total_seconds() / 60, 1)
        ),
        "ttl_min": EV_WRITE_TIME_TO_LIVE_MINUTES,
    }


def _ev_shadow_exit_checks(coordinator: Any, ems_shadow: Any) -> list[dict[str, Any]]:
    """Read-only shadow-exit checklist; an unavailable source reports unknown."""
    inputs = getattr(ems_shadow, "ev_exit_check_inputs", None)
    write_state: Any = None
    outcome: Any = None
    if callable(inputs):
        try:
            write_state, outcome = inputs()
        except Exception:  # diagnostics never fail on the checklist
            write_state, outcome = None, None
    try:
        limit = ev_options(coordinator).get(CONF_EV_GRID_IMPORT_LIMIT_KW)
    except Exception:
        limit = object()  # unreadable options: reported as an invalid value
    return build_shadow_exit_checks(write_state, outcome, limit)


def _ev_switch_over(coordinator: Any, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Read-only shadow-to-live order and state; names the blocking check."""
    try:
        options = ev_options(coordinator)
        stage = options.get("ev_control_stage")
        gate = bool(options.get(CONF_EV_REQUIRE_EXIT_CHECKS))
    except Exception:
        stage, gate = None, False
    return build_switch_over(stage, checks, EV_WRITE_TIME_TO_LIVE_MINUTES, gate)


def _boiler_comfort_days(coordinator: Any, days: Any) -> list[dict[str, Any]] | None:
    """Comfort counters of the settled boiler days; ``None`` without a sensor."""
    try:
        if not getattr(coordinator.config, "boiler_temperature_entity", None):
            return None
        records = coordinator.store.days
        out: list[dict[str, Any]] = []
        for item in days if isinstance(days, list) else []:
            if not isinstance(item, dict) or item.get("coverage") is None:
                continue
            record = records.get(date.fromisoformat(str(item.get("day"))))
            if record is None:
                continue
            out.append(
                {
                    "elapsed_s": record.interval_count * 900,
                    "covered_s": record.comfort_covered_s,
                    "below_s": record.comfort_below_s,
                }
            )
        return out
    except Exception:  # diagnostics never fail on the checklist
        return None


def _boiler_other_writer(ems_shadow: Any) -> dict[str, Any]:
    """Yield windows of the last 7 days and whether another writer was seen."""
    try:
        now = dt_util.utcnow()
        writer = ems_shadow.boiler_write
        count = writer.yield_windows_7d(now)
        until = ems_shadow.boiler_ownership.yield_until
        open_now = until is not None and now < until
        return {
            "yield_windows_7d": count,
            "other_writer_seen": count > 0 or open_now,
        }
    except Exception:  # diagnostics never fail on the checklist
        return {"yield_windows_7d": None, "other_writer_seen": None}


def _boiler_shadow_exit_checks(
    coordinator: Any, ems_shadow: Any, settlement: dict[str, Any]
) -> list[dict[str, Any]]:
    """Read-only boiler release checklist; an unavailable source is unknown."""
    now = dt_util.utcnow()
    write_state: Any = None
    ownership: Any = None
    windows_7d: int | None = None
    with contextlib.suppress(Exception):
        windows_7d = ems_shadow.boiler_write.yield_windows_7d(now)
    try:
        writer = ems_shadow.boiler_write
        result = writer.last_result
        write_state = {
            "last_written_c": writer.last_written_c,
            "last_status": None if result is None else result.status,
        }
        ownership = {"yield_until": ems_shadow.boiler_ownership.yield_until}
    except Exception:  # diagnostics never fail on the checklist
        pass
    report: Any = None
    due: bool | None = None
    try:
        options = entry_options(coordinator)
        report = boiler_legionella_report(coordinator, options, now)
        due = boiler_legionella_due_in_horizon(coordinator, options, now)
    except Exception:
        pass
    return build_boiler_shadow_exit_checks(
        comfort_days=_boiler_comfort_days(coordinator, settlement.get("days")),
        settlement_days=settlement.get("days"),
        write_state=write_state,
        ownership=ownership,
        legionella_report=report,
        now=now,
        yield_windows_7d=windows_7d,
        legionella_due_in_horizon=due,
        legionella_planned_by_ems=(
            report.get("planned_by_ems") if isinstance(report, dict) else None
        ),
    )


def _sensor_states_block(coordinator: Any) -> dict[str, Any]:
    """Map every empty sensor key to its reason code and class (read only).

    Only sensor keys, reason codes and classes: no entity ids, no values.
    Never raises; a sensor that cannot be read is skipped.
    """
    from . import sensor as sensor_module
    from .sensor_provider import (
        CLASS_EXPECTED_EMPTY,
        CLASS_FAULT,
        classify_empty,
        unavailable_reason,
    )

    entries: dict[str, dict[str, Any]] = {}
    try:
        descriptions = (
            *sensor_module.SENSORS,
            *sensor_module.EV_PLAN_SENSORS,
            *sensor_module.EMERGENCY_RESERVE_SENSORS,
            *sensor_module.STEERING_SENSORS,
            *sensor_module.OUTAGE_SENSORS,
            *sensor_module.EXPECTATION_SENSORS,
            *sensor_module.EXPECTATION_TOTAL_SENSORS,
            *sensor_module.EXPECTATION_EV_DAY_SENSORS,
            sensor_module.EXPECTATION_EV_SENSOR,
            sensor_module.EV_CONNECTION_STATUS_SENSOR,
            sensor_module.EXPECTATION_HEATING_COOLING_SENSOR,
            sensor_module.EXPECTATION_BOILER_SENSOR,
            *sensor_module.EXPECTATION_AIRCO_SENSORS,
            *sensor_module.FORECAST_ERROR_TREND_SENSORS,
        )
    except Exception:
        descriptions = ()
    try:
        # Only report sensors that setup creates; a sensor that does not exist
        # is not a fault. A bare coordinator keeps the unfiltered behaviour.
        created: set[str] | None = {
            d.key for d in sensor_module.created_sensor_descriptions(coordinator)
        }
    except Exception:
        created = None
    for description in descriptions:
        if description.key in sensor_module.DUPLICATE_SENSOR_KEYS:
            continue
        if created is not None and description.key not in created:
            continue
        try:
            available = description.available_fn is None or bool(
                description.available_fn(coordinator)
            )
            if available:
                try:
                    value = description.value_fn(coordinator)
                except Exception:
                    value = None
                if value is not None:
                    continue
            code = None
            if available:
                attrs = (
                    {}
                    if description.attributes_fn is None
                    else dict(description.attributes_fn(coordinator))
                )
                code = attrs.get("unavailable_reason")
                if code is None:
                    reason = unavailable_reason(coordinator, description.key)
                    code = None if reason is None else reason["code"]
            if available:
                klass = classify_empty(coordinator, description.key, code)
            else:
                klass = CLASS_FAULT  # state unavailable
            entries[description.key] = {"reason": code, "classification": klass}
        except Exception:
            continue
    classes = [e["classification"] for e in entries.values()]
    return {
        "sensors": entries,
        "counts": {
            CLASS_EXPECTED_EMPTY: classes.count(CLASS_EXPECTED_EMPTY),
            CLASS_FAULT: classes.count(CLASS_FAULT),
        },
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for one config entry."""
    # Home Assistant deletes ``runtime_data`` on unload and offers the diagnostics
    # download regardless of entry state, so this must not assume a loaded entry.
    # The state that matters most is the one this release's migration guard
    # produces: a legacy v1 entry sits in MIGRATION_ERROR, and "download
    # diagnostics" is the first thing anyone asks such a user for. Reaching for
    # ``entry.runtime_data`` there raised AttributeError and returned HTTP 500.
    coordinator: AlphaEmsCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None:
        return {
            "entry": _entry_block(entry),
            "options": _options_block(entry),
            "integration": {
                "loaded": False,
                "state": entry.state.value,
                "config_entry_version": entry.version,
                "expected_config_entry_version": CONFIG_ENTRY_VERSION,
                "note": (
                    "This entry is not loaded, so no runtime data exists. A "
                    "config-entry version below the expected one means the entry "
                    "predates the Phase 1 source model and cannot be migrated; "
                    "remove the integration and add it again."
                ),
            },
            "price_source": {"enabled": False},
            "health": None,
            "installation_profile": None,
            "register_probe": register_probe_block(None),
            "backup_reserve": backup_reserve_block(None),
            "practice_evidence": practice_evidence_block(None),
        }

    config = coordinator.config
    store = coordinator.store
    oldest, newest = store.span

    now = dt_util.now()
    tz = dt_util.get_default_time_zone()
    today_date = now.date()

    records = storage_reader.all_days(coordinator)
    days_by_date = {record.day: record for record in records}
    real_intervals = sum(record.interval_count for record in records)
    # Denominator for every *so-far* coverage figure. Counting a running day
    # against its whole civil length reports the unlived remainder of today as
    # missing data, so a healthy install looked broken all morning and recovered
    # by itself at midnight. Each record contributes its own elapsed count, in
    # the zone it was recorded in, so a finalised day still contributes its full
    # 92/96/100 and only today is measured against what has actually happened.
    occurred_intervals = sum(
        elapsed_quarters_for(record.day, record.tz, now) for record in records
    )
    measured_valid = sum(record.measured_valid_count for record in records)
    baseline_valid = sum(record.baseline_valid_count for record in records)

    today = coordinator.today_forecast
    tomorrow = coordinator.tomorrow_forecast
    # Today's *baseline* forecast, before same-day adaptation. This is the
    # object the Today entity gates its availability on, so reporting it is
    # what keeps diagnostics and the entity telling the same story.
    today_baseline = (coordinator.data or {}).get("today_baseline")
    confidence = coordinator.confidence
    # The published learned-day count, i.e. the Learning Days sensor's state.
    learned_days = (coordinator.data or {}).get("learning_days")
    if learned_days is None:
        # No successful refresh yet, so there is no published value to agree
        # with. Fall back to the same filtered computation the coordinator uses,
        # which keeps the field an integer rather than turning it null.
        learned_days = len(
            storage_reader.learned_days(coordinator, before=dt_util.now().date())
        )

    persisted_balance = storage_reader.balance_stats(coordinator)

    ems_shadow = getattr(coordinator, "ems_shadow", None)
    ems_shadow_report = None if ems_shadow is None else ems_shadow.diagnostics()

    report: dict[str, Any] = {
        "price_source": _price_source_report(coordinator),
        "health": summarize(getattr(coordinator, "health_results", None)),
        "sensor_states": _sensor_states_block(coordinator),
        "entry": _entry_block(entry),
        "options": _options_block(entry),
        "integration": {
            "version": entry.version,
            "entry_title": entry.title,
            "learning_interval_minutes": 15,
            "slots_per_day": SLOTS_PER_DAY,
        },
        "last_reload_reason": getattr(coordinator, "last_reload_reason", None),
        "installation_profile": _installation_profile(coordinator),
        "dashboard": await _dashboard_block(hass, entry, coordinator),
        "sources": {
            "house_load": _source_report(hass, config.house_load_entity),
            "daily_house_load_validation": _source_report(
                hass, config.daily_house_load_entity
            ),
            "ev_power": _source_report(hass, config.ev_power_entity),
            "battery_soc": _source_report(hass, config.battery_soc_entity),
            "battery_power": _source_report(hass, config.battery_power_entity),
            "pv_power": _source_report(hass, config.pv_power_entity),
            "grid_power": _source_report(hass, config.grid_power_entity),
        },
        "sign_conventions": {
            "battery_power": config.battery_power_sign,
            "grid_power": config.grid_power_sign,
            "canonical": (
                "house_load >= 0, pv >= 0, battery_charge >= 0, "
                "battery_discharge >= 0, grid_import >= 0, grid_export >= 0"
            ),
        },
        "normalized_flows_now": _flows_with_plausibility(coordinator),
        "daily_validation_kwh": coordinator.read_daily_house_load_kwh(),
        # Cross-check only. The validation entity is read here and nowhere else
        # in the integration: it cannot affect interval acceptance, day
        # acceptance, learned days, forecast training, confidence or adaptation,
        # and learning is never rejected because the vendor's daily total
        # disagrees.
        "daily_validation": {
            "role": (
                "diagnostic cross-check only; read by diagnostics and by no "
                "part of the learning, forecast or confidence path"
            ),
            "configured": bool(config.daily_house_load_entity),
            **(
                {"status": VALIDATION_NOT_CONFIGURED}
                if not config.daily_house_load_entity
                else _validation_report(
                    coordinator.read_daily_house_load_kwh(),
                    (coordinator.data or {}).get("measured_so_far_kwh"),
                    _fraction(
                        0
                        if days_by_date.get(today_date) is None
                        else days_by_date[today_date].measured_valid_count,
                        elapsed_quarters_for(today_date, tz, now),
                    ),
                )
            ),
        },
        "learning": {
            # Taken from the value the coordinator already published, which is
            # the same object the Learning Days sensor reads, rather than being
            # recomputed here. Recomputing it called ``learned_days()`` without
            # ``before``, so it counted the in-progress day from the moment its
            # baseline coverage crossed MIN_DAY_COMPLETENESS -- around 19:15 on a
            # clean day -- and a download taken that evening reported one more
            # learned day than the entity showed. Reading the published value
            # makes the two incapable of disagreeing.
            "learned_days": learned_days,
            "device_demand": _device_demand_report(coordinator),
            "learners": _learners_report(coordinator),
            "measurement_source": _measurement_source_report(coordinator),
            "retained_days": len(days_by_date),
            # Real quarter-hours, so a fall-back day contributes 100 and a
            # spring-forward day 92.
            "retained_real_intervals": real_intervals,
            "history_start": None if oldest is None else oldest.isoformat(),
            "history_end": None if newest is None else newest.isoformat(),
            # Intervals that have actually elapsed across the retained days.
            # This -- not ``retained_real_intervals`` -- is what the coverage
            # fractions below divide by.
            "occurred_intervals": occurred_intervals,
            "measured_valid_intervals": measured_valid,
            "measured_missing_intervals": max(0, occurred_intervals - measured_valid),
            "measured_coverage": _fraction(measured_valid, occurred_intervals),
            "baseline_valid_intervals": baseline_valid,
            "baseline_coverage": _fraction(baseline_valid, occurred_intervals),
            "coverage_basis": (
                "valid intervals / intervals that have already elapsed; a "
                "finalised day contributes its whole civil-day length "
                "(92/96/100) and the running day only the quarters that have "
                "closed, so the unlived remainder of today is never counted as "
                "missing data"
            ),
            # The same figures over finalised days only. These are the ones that
            # feed learned-day qualification and the confidence score; the block
            # above additionally includes whatever today has managed so far.
            "completed_days": _coverage_report(
                [record for record in records if record.day < today_date]
            ),
            # The running day, reported separately because it is judged by
            # nothing: it cannot be a learned day, cannot enter the confidence
            # score and cannot be an input to its own forecast until it is
            # finalised at midnight.
            "current_day": _current_day_report(
                days_by_date.get(today_date), today_date, tz, now
            ),
            "rejected_quarters": coordinator.rejected_quarters,
            # Why quarters were rejected, not merely how many. Every route to a
            # rejection ends in "coverage too low", so the bare count could not
            # tell a normal restart apart from a house-load entity that has been
            # publishing kWh instead of W since the day it was selected.
            "rejected_quarters_by_reason": dict(
                coordinator.rejected_quarters_by_reason
            ),
            "last_rejected_quarter": (
                None
                if coordinator.last_rejected_quarter is None
                else coordinator.last_rejected_quarter.isoformat()
            ),
            "last_rejected_reason": coordinator.last_rejected_reason,
            "open_quarter_coverage": round(coordinator.open_quarter_coverage, 3),
            "last_finalized_quarter": store.last_finalized,
            "min_quarter_coverage": MIN_QUARTER_COVERAGE,
            "min_day_completeness": MIN_DAY_COMPLETENESS,
        },
        "flexible_load": {
            "kind": "ev_charging",
            "configured": coordinator.ev_configured,
            "entity": _source_report(hass, config.ev_power_entity),
            "available_now": coordinator.ev_available,
            "current_power_w": coordinator.current_ev_power_w,
            "open_interval_coverage": coordinator.ev_open_quarter_coverage,
            "intervals_without_valid_data": coordinator.invalid_ev_quarters,
            "intervals_without_valid_data_by_reason": dict(
                coordinator.invalid_ev_quarters_by_reason
            ),
            "ev_energy_correction": ev_options(coordinator).get(
                CONF_EV_ENERGY_CORRECTION
            ),
            "baseline_rule": (
                "baseline = max(measured - flexible, 0); an interval with a "
                "configured but unreadable flexible load has no valid baseline"
            ),
        },
        # The two forecasts report the same fields, including *why* nothing is
        # published. A withheld forecast is usually correct, but "unknown" alone
        # cannot be told apart from a fault without this -- which is exactly how
        # a live installation ended up showing a day total here for a sensor
        # reading `unknown`. These figures now come from the same availability
        # rule the entities use, so the two can no longer disagree.
        "forecast": {
            "today_total_kwh": (
                None
                if today is None or today.forecast_total_kwh is None
                else round(today.forecast_total_kwh, 3)
            ),
            "today_remaining_kwh": (
                None
                if today is None or today.forecast_remaining_kwh is None
                else round(today.forecast_remaining_kwh, 3)
            ),
            "today_actual_so_far_kwh": (
                None if today is None else round(today.actual_so_far_kwh, 3)
            ),
            "today_adaptation_ratio": (
                None if today is None else round(today.adaptation_ratio, 3)
            ),
            "today_available": None if today is None else today.available,
            "tomorrow_total_kwh": (
                None
                if tomorrow is None or tomorrow.total_kwh is None
                else round(tomorrow.total_kwh, 3)
            ),
            "tomorrow_day_type": None if tomorrow is None else tomorrow.day_type,
            "tomorrow_day_type_pooled": (
                None if tomorrow is None else tomorrow.day_type_pooled
            ),
            "windows_used_days": (
                [] if tomorrow is None else list(tomorrow.windows_used)
            ),
            "forecast_today": _forecast_report(today_baseline),
            "forecast_tomorrow": _forecast_report(tomorrow),
        },
        # Note the population: every figure here is computed over *learned*
        # days only, so ``confidence.coverage`` and ``learning.baseline_coverage``
        # answer different questions and are expected to differ while today is
        # in progress or while a retained day fell short of being learned.
        "confidence": (
            None
            if confidence is None
            else {
                **confidence.as_dict(),
                "population": "learned days only, excluding the day in progress",
            }
        ),
        # Session-scoped counters plus the persisted tally. The session view is
        # what shows whether the sources are updating coherently right now; the
        # persisted pass rate is what feeds the confidence score.
        "energy_balance": {
            **coordinator.balance.as_dict(),
            "source_entities": coordinator.balance_source_entities,
            # Lifted out of the last sample, as advertised, so a residual can be
            # attributed to an operating mode without digging through the nested
            # payload -- and so this cannot contradict ``last_sample.mode``.
            #
            # It used to re-read the state machine instead. That labelled a mode
            # for snapshots ``evaluate_balance`` had refused to judge at all: a
            # partial snapshot returns no verdict, but ``infer_balance_mode``
            # happily describes whichever flows were present, so the payload
            # asserted an operating mode for a system with no balance verdict.
            "active_balance_mode": (
                None
                if coordinator.last_balance is None
                else coordinator.last_balance.mode
            ),
            "source_time_skew_seconds": (
                None
                if coordinator.last_balance is None
                or coordinator.last_balance.coherence is None
                else round(coordinator.last_balance.coherence.skew_seconds, 1)
            ),
            "persisted_pass_rate": persisted_balance.score,
            "persisted_samples": persisted_balance.total_samples,
            "persisted_pass_rate_basis": (
                "steady-state samples only (not within the command-transition "
                "window); feeds the confidence score. From this release the "
                "stored score no longer counts transition samples, so its "
                "history changes meaning"
            ),
        },
        "storage": {
            "schema_version": STORAGE_VERSION,
            "interval_identity": (
                "chronological index from local midnight; 92/96/100 per civil "
                "day so daylight-saving transitions are represented exactly"
            ),
            "retention_days": MAX_HISTORY_DAYS,
            "corrupt_on_load": store.corrupt,
            # True while the document could not be read. Writes are suspended
            # for the session so an empty in-memory history cannot overwrite a
            # file whose only problem may have been a transient I/O error.
            "writes_suspended": store.corrupt,
            # True when a pre-v2 document was discarded on load. Without this,
            # "the schema migration threw my history away" and "this is a fresh
            # install" are the same payload.
            "reset_by_schema_migration": store.reset_by_migration,
        },
        # Phase 2. Everything the evidence layer records beyond the two
        # published error figures: the inventory, the lifecycle counts, the
        # per-horizon and per-slot breakdowns and the storage health.
        "forecast_history": await _forecast_history_report(coordinator, today_date),
        # Phase 3. The decision and simulation layer: what it read, what it
        # concluded, which limit bound it, and what would have happened. Nothing
        # here is ever executed.
        "battery_plan": _battery_report(coordinator, tz),
        # Why the expected-boiler sensor shows nothing while planning is on.
        "boiler_plan": _boiler_plan_report(coordinator),
        # Configured, learned and effective round-trip efficiency (percent).
        "battery_efficiency": _battery_efficiency_report(coordinator),
        # Battery capacity: value, source, confidence and, when missing, why.
        "battery_capacity": _battery_capacity_report(coordinator),
        # The normal emergency reserve: value, source and confidence.
        "emergency_reserve_normal": _learned_reserve_report(coordinator),
        # Insight: plan summary, net return, forecast quality, missed value.
        # Aggregates and closed-enum strings only.
        "insight": _insight_report(coordinator),
        # Counts and the last masked messages of the integration's own log.
        "log_summary": log_summary(),
        # Neutral contract comparison: aggregate ranges, component status and
        # disclaimers. No per-quarter values, no ranking.
        "contract_comparison": await _comparison_report(hass, coordinator),
        # Phase 4. What the control pipeline made of that decision: which parts
        # of the control surface were found, what the inverter is doing, the
        # intent, the quantised command, the exact ordered command list, the
        # safety verdict and the authorization refusal. Populated identically in
        # shadow and active, which is what makes shadow worth reading: the
        # verdict and the command list below are the real ones. Nothing is sent.
        "control": _control_block(hass, coordinator),
        # Why a tick left a running dispatch alone and why a booking skipped
        # energy (#2232). Bounded, newest first; diagnostics only.
        "dispatch_gap_records": coordinator.dispatch_gap_report,
        # Grid-charge quarters published at a campaign boundary, per local day:
        # started / not started (memory only; diagnostics only).
        "campaign_boundary_quarters": coordinator.campaign_boundary_quarters_report,
        # Start deferred on a stale discharge-cutoff read-back after an own
        # reserve write (at most 60 s); diagnostics only.
        "reserve_readback_pending": coordinator.reserve_readback_report,
        # Shadow only (#4939): why a planned export of the running quarter was or
        # was not published (row class, hold reason, decision); null otherwise.
        "export_row_trace": _export_row_trace(coordinator),
        # Every reserve write, financial decision, refusal and not-started charge,
        # oldest first (#3257); see docs/ems-ng/RESERVE_DECISION_LOG.md.
        "reserve_decision_log": coordinator.reserve_decision_log,
        # Booked versus measured battery kWh per campaign, read-only (#2486).
        "campaign_booking": coordinator.campaign_booking_report,
        # Stage B, since beta.19. What the physical controller made of the
        # Stage-A target: what it measured, what it would ask the inverter for,
        # and why it is not asking for more. Every Stage-A expectation sits beside
        # the measured figure, so a deviation is readable rather than something a
        # reader has to compute.
        #
        # ``applied_kw`` is zero and ``executed`` is false on every path in this
        # release. A dict rather than another list entry, so the section ceiling is
        # untouched.
        "execution": _execution_block(coordinator),
        # Bounded in-memory log of published plan targets (record-only); empty
        # after a restart. Field names: docs/ems-ng/PLAN_PUBLICATIONS_FIELDS.md.
        "plan_publications": _plan_publications_block(coordinator),
        # Executed explicit hold quarters: written command against the read-back
        # (#2718). In memory, at most 96, oldest first.
        "quarter_history": _quarter_history_block(coordinator),
        "register_probe": register_probe_block(
            getattr(coordinator, "register_probe", None)
        ),
        "backup_reserve": backup_reserve_block(
            getattr(coordinator, "backup_reserve", None),
            dt_util.utcnow().isoformat(),
        ),
        "practice_evidence": practice_evidence_block(coordinator),
        "pv": {
            "enabled": config.use_pv_forecast,
            # Probed **now**, not read from the last refresh. The two are not the
            # same thing, and printing a stale capability beside live source
            # readings is what made the beta.9 defect look like a contradiction:
            # the block said the source was unusable while the field below it
            # said it was available, because they described different instants.
            "capability": discover_solcast(hass, config.solcast_entry_id).as_dict(),
            "capability_at_last_refresh": coordinator.pv_capability.as_dict(),
            "source": (
                None if coordinator.pv_facts is None else coordinator.pv_facts.as_dict()
            ),
            "sites": _pv_site_report(
                coordinator.pv_facts, config.selected_solcast_site_ids
            ),
            "selection_stored": config.solcast_selection_stored,
            "forecast_today": _pv_forecast_report(
                coordinator.pv_forecasts.get(today_date)
            ),
            "forecast_tomorrow": _pv_forecast_report(
                coordinator.pv_forecasts.get(today_date + timedelta(days=1))
            ),
            "mapping": (
                coordinator.pv_forecasts[today_date].mapping.as_dict()
                if today_date in coordinator.pv_forecasts
                else None
            ),
            "provenance": (
                coordinator.pv_forecasts[today_date].provenance.as_dict()
                if today_date in coordinator.pv_forecasts
                else None
            ),
            "absorption": (coordinator.data or {}).get("pv_absorption"),
            "actual_today": _pv_actual_report(
                days_by_date.get(today_date),
                elapsed_quarters_for(today_date, tz, now),
            ),
            "evidence": _pv_evidence_report(coordinator.history, today_date),
            # Shadow only: per-site day parts beside the live series.
            "pv_site_shadow": await _pv_site_shadow(
                hass, coordinator.pv_facts, today_date, tz
            ),
            # Shadow only: clear/cloudy ratio per day part, never fed to planning.
            "pv_cloud_shadow": _pv_cloud_shadow(coordinator.history, today_date),
            "quota": {
                "note": (
                    "the two actions Alpha EMS calls read the source's own cache "
                    "and consume none of the account's allowance, so a low "
                    "remaining count explains a stale forecast without being "
                    "caused by this integration"
                ),
            },
            # When the forecast blocks above were computed. Everything in them is
            # a snapshot from that instant; the capability above is not.
            "last_refresh_at": (
                None
                if coordinator.last_refresh_at is None
                else coordinator.last_refresh_at.isoformat()
            ),
            "daylight_note": (
                "the daylight window is advisory: it never modifies a forecast "
                "value and sits on no safety path. generation forecast outside it "
                "is the signature of a timezone or offset error, and is reported "
                "rather than clamped"
            ),
        },
        # Phase 6. What electricity costs, and the fact that it changes nothing.
        # Every field here is a fact or a named absence; none of it reaches a
        # decision, and the guards that make that structural are listed under
        # ``neutrality`` so this block can be read on its own.
        "price": {
            # Same truthiness rule as ``discover_frank``: an empty string is
            # "not selected", not a selected entry with a blank id.
            "entry_selected": bool(config.frank_entry_id),
            # True when the options hold an explicit ``None`` for the entry id,
            # which shadows the id still stored in ``entry.data``.
            "entry_cleared_in_options": (
                CONF_FRANK_ENTRY_ID in entry.options
                and entry.options[CONF_FRANK_ENTRY_ID] is None
            ),
            "entry_in_data": bool(entry.data.get(CONF_FRANK_ENTRY_ID)),
            **(
                {}
                if config.frank_entry_id
                else {
                    "cross_check_note": (
                        "no price entry is selected, so the price cross-check "
                        "and the recorder backfill are inactive; prices come "
                        "from the own archive"
                    )
                }
            ),
            # Probed **now**, like the PV capability beside it and for the same
            # reason: printing a stale capability next to live readings is what
            # made an earlier defect read as a contradiction.
            "capability": discover_frank(hass, config.frank_entry_id).as_dict(),
            "capability_at_last_refresh": coordinator.price_capability.as_dict(),
            "options": {
                "readable": coordinator.price_options.readable,
                "feed_in_adjustment": coordinator.price_options.adjustment,
                "apply_feed_in_vat": coordinator.price_options.apply_vat,
                "note": (
                    "read from the price integration's own entry, never "
                    "duplicated as an alpha ems setting: the return-price figure "
                    "on the user's dashboard is derived from these, and a second "
                    "copy here would drift away from it"
                ),
            },
            "watch": _price_watch_block(coordinator),
            "tariff_rules": {
                **_tariff_rules_block(config, dt_util.now().date()),
            },
            "tariff_registry": registry_health(config, dt_util.now().date()),
            "tariff_gate": _tariff_gate_block(coordinator, dt_util.now().date()),
            "import_price_breakdown": _import_price_breakdown_block(coordinator),
            "tariff_status_check": _tariff_status_check_block(coordinator),
            "tariff_status_check_all": _tariff_status_check_all_block(coordinator),
            "netting": _netting_block(coordinator),
            "strategy_season": getattr(
                getattr(coordinator, "ems_shadow", None), "strategy_season", None
            ),
            "curtailment": _curtailment_block(coordinator),
            "export_limit_shadow": _export_limit_shadow_block(coordinator),
            "source_in_use": _price_source_in_use(coordinator.price_leading_source),
            "leading_source": {
                day.isoformat(): source
                for day, source in sorted(coordinator.price_leading_source.items())
            },
            "own_rejected": {
                day.isoformat(): reason
                for day, reason in sorted(coordinator.price_own_rejected.items())
            },
            "today": _price_report(coordinator.price_forecasts.get(today_date)),
            "tomorrow": _price_report(
                coordinator.price_forecasts.get(today_date + timedelta(days=1))
            ),
            "mapping": (
                coordinator.price_forecasts[today_date].mapping.as_dict()
                if today_date in coordinator.price_forecasts
                else None
            ),
            "provenance": (
                coordinator.price_forecasts[today_date].provenance.as_dict()
                if today_date in coordinator.price_forecasts
                else None
            ),
            "evidence": _price_evidence_report(coordinator.history, today_date),
            "derived_source_data": _price_derived_report(
                hass, coordinator.price_capability
            ),
            "boundaries": (
                "the source publishes a market day -- midnight to midnight in "
                "the market's own zone -- while this integration plans a home "
                "assistant civil day. for anyone running outside the market zone "
                "those are different spans, so coverage below 1.0 is normal and "
                "part of the local day is priced by a market day that may not be "
                "published yet. mapping is by instant for exactly this reason"
            ),
            "neutrality": (
                "prices are known and change nothing. the price layer is not "
                "imported by plan, policy, simulation, battery, control or "
                "safety; no identifier in those modules is an economic term; and "
                "obtaining prices calls no service at all, so this integration "
                "cannot make the source fetch. all three are asserted "
                "structurally rather than by comparing behaviour"
            ),
        },
        "consumed_integrations": {
            "frank_entry_id": config.frank_entry_id,
            # Established from resolvable entities, never from that entry's setup
            # state. The lifecycle probe this used to call is gone; see the
            # ``price.capability`` block above for what is actually checked.
            "frank_available": coordinator.frank_available,
            "pv_forecast_enabled": config.use_pv_forecast,
            "solcast_entry_id": config.solcast_entry_id,
            "solcast_available": coordinator.solcast_available,
        },
    }
    # No postcode, key, coordinates or entity ids: levels, numbers, source health.
    battery_plan = (coordinator.data or {}).get("battery_plan")
    plan_reserve = getattr(battery_plan, "reserve", None)
    cutoff_percent, cutoff_class = read_discharge_cutoff_with_class(
        getattr(coordinator, "hass", None)
    )
    floor = physical_floor(
        coordinator.config.battery_min_soc_percent,
        entry_options(coordinator),
        cutoff_percent,
    )
    reserve_options = entry_options(coordinator)
    report["emergency_reserve"] = emergency_reserve_diagnostics(
        getattr(coordinator, "emergency_reserve", None),
        dt_util.utcnow(),
        reserve_source=getattr(
            getattr(getattr(coordinator, "ems_shadow", None), "_emergency", None),
            "reserve_source",
            None,
        ),
        protection_floor_percent=floor.percent,
        write_floor_percent=getattr(plan_reserve, "write_floor_percent", None),
        floor_source=floor.source,
        floor_confirmed=floor.confirmed,
        inverter_cutoff_percent=cutoff_percent,
        inverter_cutoff_entity_class=cutoff_class,
        backup_reserve_readback_percent=cutoff_percent,
        binding=floor.binding,
        manual_min_soc_ignored=emergency_enabled(reserve_options),
        manual_min_soc_stored_percent=coordinator.config.battery_min_soc_percent,
        option_enabled=emergency_enabled(reserve_options),
        gate_state=getattr(coordinator, "reserve_gate_state", None),
    )
    runtime = getattr(getattr(coordinator, "ems_shadow", None), "_emergency", None)
    report["reserve_gate"] = {
        "state": getattr(coordinator, "reserve_gate_state", None),
        "attempted": getattr(runtime, "_reserve_attempted", None),
        "reserve_source": getattr(runtime, "reserve_source", None),
    }
    trend = getattr(coordinator, "capacity_trend", None)
    trend = trend if isinstance(trend, CapacityTrendState) else None
    report["parameter_provenance"] = provenance_report(
        entry_options(coordinator),
        None if trend is None else trend.raise_factor(dt_util.utcnow().date()),
        None if trend is None else trend.status,
        # Deliberate: the provenance report shows the un-raised wear value.
        resolved_wear_dc(coordinator, apply_raise=False),
    )
    report["wear_cost"] = _wear_cost_block(coordinator)
    report["payback_window"] = _payback_window_block(coordinator)
    report["hold_value_shadow"] = _hold_value_shadow_block(coordinator)
    report["hold_amounts"] = _hold_amounts_block(coordinator)
    report["write_budget_shadow"] = _write_budget_shadow_block(coordinator)
    report["plan_meta"] = _plan_meta_block(coordinator)
    report["plan_residual_explain"] = _plan_residual_explain_block(coordinator)
    report["missed_night_charge"] = _missed_night_charge_block(coordinator)
    report["finance_days"] = _finance_days_block(coordinator)
    report["finance_days"]["import_energy_check"] = await _import_energy_check_block(
        coordinator, report["finance_days"]
    )
    report["finance_days"]["quarter_history_vs_day_row"] = (
        _quarter_history_vs_day_row_block(coordinator, report["finance_days"])
    )
    report["finance_days"]["cash_saving_reproduction"] = (
        _cash_saving_reproduction_block(coordinator, report["finance_days"])
    )
    report["finance_days"]["month_figures"] = _month_figures_block(
        coordinator, report["finance_days"].get("aggregates")
    )
    report["savings_definitions"] = _savings_definitions_block(
        coordinator, report["finance_days"]
    )
    report["savings_reconciliation"] = _savings_reconciliation_block(
        coordinator, report["finance_days"]
    )
    report["cycle_settlements"] = _cycle_settlements_block(coordinator)
    report["decision_days"] = _decision_days_block(coordinator)
    report["price_estimate_check"] = _price_estimate_check_block(coordinator)
    report["learning_journal"] = _learning_journal_block(coordinator)
    report["hold_settlements"] = _hold_settlements_block(coordinator)
    report["purchase_value"] = _purchase_value_block(coordinator)
    report["battery_flow_register"] = _battery_flow_register_block(coordinator)
    report["performance_windows"] = _performance_windows_block(coordinator)
    report["regret_attribution"] = _regret_attribution_block(coordinator)
    # Outage shadow validation evidence: counts, durations, modes, safety hits.
    outage_shadow = getattr(coordinator, "outage_shadow", None)
    report["outage"] = export_summary(getattr(outage_shadow, "summary", None))
    # Always present: where the grid status comes from and what it is. No status
    # (detection off, no source, a source without data) stays unknown.
    published = getattr(coordinator, "outage_status", None)
    grid = published.get("grid") if isinstance(published, dict) else None
    report["outage"]["grid"] = (
        {k: grid.get(k) for k in ("source", "status", "unknown")}
        | {"inputs": grid.get("inputs") or {}}
        if isinstance(grid, dict)
        else {"source": "none", "status": "unknown", "unknown": True, "inputs": {}}
    )
    report["outage"]["source_unknown"] = (
        published.get("source_unknown") is not False
        if isinstance(published, dict)
        else True
    )
    # Only while an effective grid import limit exists: what the guard allowed.
    guard = getattr(coordinator, "_grid_import_guard", None)
    if isinstance(guard, dict):
        report["grid_import_guard"] = dict(guard)
    report["outage"]["discovery"] = getattr(coordinator, "_outage_discovery", None)
    listener_state = getattr(coordinator, "outage_listener_state", None)
    report["outage"]["listener"] = (
        listener_state()
        if callable(listener_state)
        else {
            "subscribed": False,
            "watched_inputs": 0,
            "last_trigger_at": None,
            "last_step_result": None,
            "steps_handled": 0,
        }
    )
    report["outage"]["work_mode"] = _outage_work_mode_block(coordinator, hass)
    # Why control is not steering: the same blockers the steering_status sensor shows.
    report["steering"] = status_report(coordinator, hass.data.get(STEERING_TEXTS_KEY))
    if ems_shadow_report is not None:
        report["ems_shadow"] = ems_shadow_report
    # The frozen decision of the current quarter: what every consumer shows.
    decision_now = None
    for name in ("display_quarter_decision", "current_quarter_decision"):
        reader = getattr(coordinator, name, None)
        decision_now = reader() if callable(reader) else None
        if isinstance(decision_now, QuarterDecision):
            break
    if isinstance(decision_now, QuarterDecision):
        reserve_writer = getattr(coordinator, "backup_reserve", None)
        readback_now = getattr(reserve_writer, "fresh_readback_pct", None)
        soc_now = getattr(coordinator, "read_soc_percent", None)
        charge_now = getattr(coordinator, "read_battery_charge_kw", None)
        report["quarter_decision"] = decision_view(
            decision_now,
            effective_hold_label(
                decision_now.hold_reason,
                readback_now() if callable(readback_now) else None,
                soc_now() if callable(soc_now) else None,
                battery_charge_kw=charge_now() if callable(charge_now) else None,
            ),
        )
        report["quarter_plan_mismatch"] = _quarter_plan_mismatch(
            coordinator, decision_now
        )
    weather_status = getattr(getattr(coordinator, "weather", None), "status", None)
    if weather_status is not None:
        report["ems_weather"] = {
            "step": weather_status.step,
            "source": weather_status.source,
            "age_h": weather_status.age_h,
            "points": weather_status.points,
            "partial": weather_status.partial,
            "sigma": _sigma_source(coordinator),
            "cop_status": _cop_status(coordinator),
        }
    report["ev_sessions"] = _ev_sessions_block(coordinator)
    report["ev_plan_inputs"] = ev_input_summary(
        getattr(getattr(coordinator, "ems_shadow", None), "ev_input_days", None)
    )
    learned = getattr(coordinator, "ems_learned", None)
    gate = read_gate(learned) if isinstance(learned, LearnedState) else None
    if gate is not None:
        try:
            promotion = promotion_status(gate["recent"], dt_util.now().date())
        except Exception:
            promotion = {"reason": "unavailable"}
        report["ems_load_gate"] = {
            "streak": gate["streak"],
            "last_day": gate["last_day"],
            "switched": gate["switched"],
            "promotion": promotion,
            "active_source": getattr(
                getattr(coordinator, "ems_shadow", None), "load_source", None
            ),
        }
    report["ems_forecast_error_trend"] = forecast_error_trend_diagnostics(coordinator)
    report["ems_runtime_store"] = runtime_store_diagnostics(coordinator)
    power_state = getattr(coordinator, "achievable_power", None)
    report["achievable_power"] = (
        None
        if power_state is None
        else power_state.diagnostics(
            dt_util.utcnow(),
            getattr(
                getattr(coordinator, "config", None), "battery_max_charge_kw", None
            ),
        )
    )
    report["charge_ceiling"] = _charge_ceiling_block(coordinator)
    report["dwell_smoothing"] = _dwell_smoothing_block(coordinator)
    report["planned_vs_feasible"] = _planned_vs_feasible_block(coordinator)
    report["write_feasibility"] = _write_feasibility_block(coordinator)
    report["hold_gate_comparison"] = _hold_gate_comparison_block(coordinator)
    wear_state = getattr(coordinator, "wear_exposure", None)
    report["wear_exposure"] = (
        None
        if wear_state is None
        else wear_state.summary(
            getattr(coordinator.config, "battery_capacity_kwh", None)
        )
    )
    trend_state = getattr(coordinator, "capacity_trend", None)
    report["capacity_trend"] = (
        trend_state.diagnostics(dt_util.utcnow().date())
        if isinstance(trend_state, CapacityTrendState)
        else None
    )
    advice_state = getattr(coordinator, "advice_state", None)
    report["advice"] = (
        advice_state.diagnostics(dt_util.utcnow())
        if isinstance(advice_state, AdviceState)
        else None
    )
    raise_state = getattr(coordinator, "reserve_raise", None)
    report["reserve_raise"] = (
        raise_state.diagnostics(dt_util.utcnow())
        if isinstance(raise_state, ReserveRaiseState)
        else None
    )
    bias_state = getattr(coordinator, "bias_correction", None)
    report["bias_correction"] = (
        bias_state.diagnostics(
            dt_util.utcnow().date(),
            flex_load=bool(
                flex_roles(resolve_device_roles(entry_options(coordinator)))
            ),
        )
        if isinstance(bias_state, BiasCorrectionState)
        else None
    )
    report["bias_evidence"] = bias_evidence_block(
        coordinator,
        flex=bool(flex_roles(resolve_device_roles(entry_options(coordinator)))),
    )
    report["flex_bias_shadow"] = flex_shadow_block(
        coordinator,
        flex=bool(flex_roles(resolve_device_roles(entry_options(coordinator)))),
        forecast_load_eur=_forecast_load_eur_by_day(coordinator),
    )
    role_overlay = getattr(coordinator, "_role_backfill_overlay", None)
    if not isinstance(role_overlay, dict):
        role_overlay = {}
    report["role_backfill"] = overlay_diagnostics(role_overlay)
    report["heating_fit_backfill_shadow"] = _heating_fit_backfill_shadow(
        coordinator, role_overlay, today_date
    )
    alignment_rows = load_alignment_rows(coordinator)
    report["load_forecast_alignment"] = [
        {k: v for k, v in row.items() if k != "base_quarters"}
        if isinstance(row, dict)
        else row
        for row in alignment_rows
    ]
    try:
        airco_block: dict[str, Any] | None = learned_base_airco_shadow(
            storage_reader.learned_days(coordinator, before=today_date),
            today_date,
            role_overlay,
        )
    except Exception:  # diagnostics never fail on the shadow figure
        airco_block = None
    report["learned_base_airco_shadow"] = airco_block
    try:
        gap_block: dict[str, Any] | None = role_gap_report(
            storage_reader.learned_days(coordinator, before=today_date),
            flex_roles(resolve_device_roles(entry_options(coordinator))),
            today_date,
        )
    except Exception:  # diagnostics never fail on the record-only gap report
        gap_block = None
    report["role_gap_report"] = gap_block
    report["tolerant_shadow"] = _tolerant_shadow_block(
        coordinator, today_date, alignment_rows, airco_block
    )
    report["load_double_count_check"] = double_count_verdict(
        alignment_rows,
        rejections=load_alignment_rejections(coordinator),
        airco_block=airco_block,
    )
    report["load_forecast_metric"] = build_load_forecast_metric(
        getattr(coordinator, "forecast_error_trend", None),
        _history_summaries(coordinator),
        today_date,
    )
    try:
        learner_stats = _load_learner(coordinator).bucket_stats()
    except Exception:  # diagnostics never fail on the learner
        learner_stats = None
    report["load_forecast_metric"]["gap_breakdown"] = build_gap_breakdown(
        alignment_rows,
        dict(getattr(coordinator, "_ems_issued_champion", None) or {}),
        dict(getattr(coordinator, "_ems_issued_load", None) or {}),
        learner_stats,
        report["load_forecast_metric"]["cross_check"].get("b_bias_pct"),
    )
    report["load_forecast_metric"]["gap_breakdown"] = _bound_gap_per_quarter(
        report["load_forecast_metric"]["gap_breakdown"]
    )
    report["load_forecast_metric"]["shadow_base_native"] = build_shadow_base_native(
        alignment_rows
    )
    try:
        restore_since_install(coordinator)
        report["load_forecast_metric"]["since_install"] = build_since_install(
            dict(getattr(coordinator, "_ems_since_install", None) or {}),
            _manifest_version(coordinator),
            since_install_start(dt_util.get_default_time_zone()),
        )
    except Exception:  # diagnostics never fail on the since-install block
        report["load_forecast_metric"]["since_install"] = None
    ev_block = getattr(ems_shadow, "ev_shadow_diagnostics", None)
    ev_shadow = ev_block(coordinator) if callable(ev_block) else None
    if ev_shadow is not None:
        report["ev_shadow"] = ev_shadow
    if ev_options(coordinator).get("ev_shadow_joint_enabled"):
        report["ev_shadow_joint"] = shadow_joint_block(
            getattr(ems_shadow, "shadow_joint", None)
        )
    report["ev_shadow_exit_checks"] = _ev_shadow_exit_checks(coordinator, ems_shadow)
    report["ev_switch_over"] = _ev_switch_over(
        coordinator, report["ev_shadow_exit_checks"]
    )
    report["boiler_shadow_exit_checks"] = _boiler_shadow_exit_checks(
        coordinator, ems_shadow, _boiler_settlement_7d(coordinator)
    )
    report["boiler_other_writer"] = _boiler_other_writer(ems_shadow)
    executed_import = getattr(ems_shadow, "executed_import", None)
    if isinstance(executed_import, dict):
        report["ev_executed_import"] = dict(executed_import)
    report["climate_rooms"] = _climate_rooms_report(coordinator)
    report["shadow_log"] = _shadow_log_block(coordinator)
    would_write = getattr(ems_shadow, "would_write", None)
    if isinstance(would_write, dict) and would_write:
        report["would_write"] = {k: dict(v) for k, v in would_write.items()}
    ev_write = getattr(ems_shadow, "ev_write", None)
    last = ev_write.last_result if isinstance(ev_write, EvWriteState) else None
    report["ev_write"] = {
        "contract": easee_contract_report(hass, ev_options(coordinator)),
        "planned_release_failure": getattr(
            ems_shadow, "ev_planned_release_failure", None
        ),
    }
    if isinstance(ev_write, EvWriteState):
        # What the EMS does with a session that was already running: left
        # running untouched or adopted by its first write (memory only).
        since = ev_write.session_since
        report["ev_write"]["session"] = {
            "decision": ev_write.session_decision,
            "since": since.isoformat() if since else None,
        }
        report["ev_write"]["readback"] = "none" if ev_write.readback_none else None
        report["ev_write"]["evidence"] = ev_write_evidence(ev_write, dt_util.utcnow())
    if last is not None:
        report["ev_write"].update(
            {
                "status": last.status,
                "detail": last.detail,
                "restored_at": (
                    ev_write.restored_at.isoformat() if ev_write.restored_at else None
                ),
            }
        )
    return report
