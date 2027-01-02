"""Sensor platform for Alpha EMS Manager.

Seventeen sensors: the four Phase-1 forecast and learning ones, the two Phase-2
forecast-error ones, the three Phase-3 battery ones, the single Phase-4 control
state, the single Phase-7 dynamic reserve, and the six Phase-8 ones -- the economic
action, the next planned action, the economic value, and beta.42's battery return
and two campaign lifecycle rows. (The eighteenth entity in the contract is the
control-mode select, which lives on another platform.)

Every other quantity the integration computes -- per-slot profiles, window means,
balance residuals, coverage statistics, per-horizon error breakdowns, the snapshot
inventory, the simulated battery trajectory, the per-interval reserve curve, the
economic counterfactuals and every planned run -- is available through diagnostics
instead. Ninety-six quarter sensors and five window averages would be technically
easy and practically awful.

The three Phase-3 sensors describe a plan that is never executed, the Phase-4 one
describes what the control pipeline made of that plan -- including whether it
would have been safe to carry out -- and the Phase-8 one describes what the
optimizer would *want* to do, beside what implemented actuators could achieve and
why nothing is sent. Nothing in this integration issues a command to a battery:
all of it is published so it can be watched for weeks before anything is allowed
to act on any of it.

The two Phase-2 sensors measure error that has already happened, so unlike the
forecast sensors they do carry a state class: a record of how wrong last week
was belongs in long-term statistics, while a prediction does not. Neither
carries an energy device class. The yesterday figure is signed, and labelling a
quantity that is routinely negative as energy would offer it to the Energy
dashboard alongside real consumption.

Entity names are literal English rather than translation keys, matching the
sibling Frank Quarter Prices integration. Home Assistant derives an entity id
from the *translated* name, so a translation key would hand a Dutch user
``sensor.alpha_ems_verwachte_huisbelasting_vandaag``. Stable ids that automations
can rely on are worth more here than a translated default name the user can
override in the UI anyway.

The four EMS-NG enum sensors (next action, decision reason, active strategy and
fallback reason) are the one exception: they keep a ``translation_key`` only so
their *states* are translated. Their translation blocks deliberately carry no
``name``, so the English description name still decides the entity id.
"""

from __future__ import annotations

import contextlib
import logging
import math
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CURRENCY_EURO,
    EVENT_LOGBOOK_ENTRY,
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import AlphaEmsConfigEntry, sensor_provider
from .activity import (
    ActivityEntry,
    ActivityState,
    ExecutionView,
    RunIdentity,
    TerminalView,
    direction_of,
    logbook_payload,
    next_activity,
)
from .alphaess_device import DISPATCH_MODE_LABELS, GATED_DISPATCH_MODE_LABELS
from .backup_reserve import reserve_holds_soc
from .boiler_write import boiler_control_status
from .const import (
    ACCOUNTING_BASIS_LP,
    BATTERY_KW_PRECISION,
    BATTERY_KWH_PRECISION,
    BATTERY_OWNER_MANUAL,
    BATTERY_OWNER_OPTIONS,
    BATTERY_SOC_PRECISION,
    BOILER_DISPLAY_GUARD_K,
    BOILER_HEAT_UP_REASON_LEGIONELLA,
    CAMPAIGN_OUTCOMES,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BOILER_DEVICE,
    CONF_BOILER_FORECAST_ENABLED,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_EV_CONTROL_STAGE,
    CONF_EV_PLANNING_ENABLED,
    CONF_HORIZON_EXTENDED_ENABLED,
    CONF_PERMIT_BOILER,
    CONF_WEATHER_ENTITY,
    CONTROL_MODE_ACTIVE,
    CONTROL_STATE_OPTIONS,
    DECISION_MODEL_SELF_CONSUME,
    DEFAULT_EMERGENCY_RESERVE_ENABLED,
    DEFAULT_EV_CONTROL_STAGE,
    DOMAIN,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_HOLD,
    ECONOMIC_ACTION_IDLE,
    ECONOMIC_ACTION_MIXED_BUY,
    ECONOMIC_ACTION_OPTIONS,
    ECONOMIC_BLOCKED_EXECUTION_UNAVAILABLE,
    ECONOMIC_EUR_PRECISION,
    EV_CONTROL_STAGE_SHADOW,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_STATE_ARMED,
    EXECUTION_STATE_PREPARED,
    EXECUTION_STATE_RUNNING,
    EXPORT_BASIS_MARGINAL_NETTING_BLEND,
    EXPORT_BASIS_NETTING_IMPORT_PRICE,
    EXPORT_BASIS_SUPPLIER_FEED_IN,
    HOLD_NOT_EXECUTABLE,
    HOLD_NOT_EXECUTED_NO_BENEFIT,
    HOLD_NOT_EXECUTED_WRITE_BUDGET,
    LEDGER_BASIS_UNCLASSIFIED,
    LP_NO_LOAD_SHIFTING_REASON,
    NAME,
    NG_ACTION_OPTIONS,
    NG_FALLBACK_REASON_OPTIONS,
    NG_STRATEGY_OPTIONS,
    OWNERSHIP_OWNED,
    PRICE_SENSOR_PRECISION,
    REASON_BELOW_RESERVE,
    SENSOR_ACTUAL_LOAD_SO_FAR,
    SENSOR_BATTERY_EFFICIENCY,
    SENSOR_BATTERY_GRID_CHARGED_TODAY,
    SENSOR_BATTERY_OWNER,
    SENSOR_BATTERY_PLANNED_POWER,
    SENSOR_BATTERY_POWER,
    SENSOR_BATTERY_PV_CHARGED_TODAY,
    SENSOR_BATTERY_ROI,
    SENSOR_BATTERY_SOC,
    SENSOR_BATTERY_THROUGHPUT,
    SENSOR_BATTERY_USABLE_ENERGY,
    SENSOR_BOILER_LEGIONELLA_NEXT,
    SENSOR_CAMPAIGN_STARTS_TODAY,
    SENSOR_CONTROL_STATE,
    SENSOR_ECONOMIC_ACTION,
    SENSOR_ECONOMIC_VALUE,
    SENSOR_EMERGENCY_BACKUP_HOURS,
    SENSOR_EMERGENCY_INTERRUPTIONS,
    SENSOR_EMERGENCY_RESERVE_COST,
    SENSOR_EMERGENCY_RESERVE_KWH,
    SENSOR_EMERGENCY_RESERVE_PERCENT,
    SENSOR_EMERGENCY_RESERVE_REASON,
    SENSOR_EMERGENCY_SOURCES,
    SENSOR_EMERGENCY_WEATHER_WARNINGS,
    SENSOR_EV_CHARGE_PLAN,
    SENSOR_EV_CONNECTION_STATUS,
    SENSOR_EV_DECISION_REASON,
    SENSOR_EV_EXPECTED_COST,
    SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
    SENSOR_EV_STATUS,
    SENSOR_EXPECTED_AIRCO_TODAY,
    SENSOR_EXPECTED_AIRCO_TOMORROW,
    SENSOR_EXPECTED_BASE,
    SENSOR_EXPECTED_BASE_TODAY,
    SENSOR_EXPECTED_BASE_TOMORROW,
    SENSOR_EXPECTED_BOILER,
    SENSOR_EXPECTED_ENERGY_COST,
    SENSOR_EXPECTED_EV,
    SENSOR_EXPECTED_EV_TODAY,
    SENSOR_EXPECTED_EV_TOMORROW,
    SENSOR_EXPECTED_HEATING_COOLING,
    SENSOR_EXPECTED_LOAD_TODAY,
    SENSOR_EXPECTED_LOAD_TOMORROW,
    SENSOR_EXPECTED_NET_EXPORT,
    SENSOR_EXPECTED_NET_IMPORT,
    SENSOR_EXPECTED_PV,
    SENSOR_EXPECTED_REMAINING_LOAD,
    SENSOR_EXPORT_PRICE,
    SENSOR_FORECAST_RELIABILITY,
    SENSOR_GRID_POWER,
    SENSOR_HOUSE_LOAD_POWER,
    SENSOR_IMPORT_PRICE,
    SENSOR_LP_PLAN_SERIES,
    SENSOR_MEASURED_LOAD_SO_FAR,
    SENSOR_MINIMUM_SOC_FORECAST,
    SENSOR_NET_RETURN_AFTER_WEAR,
    SENSOR_NEXT_PLANNED_ACTION,
    SENSOR_NG_ACTIVE_STRATEGY,
    SENSOR_NG_DECISION_EXPLANATION,
    SENSOR_NG_DECISION_REASON,
    SENSOR_NG_DESTINATION_EXPLANATION,
    SENSOR_NG_EQUIVALENT_CYCLES_TODAY,
    SENSOR_NG_FALLBACK_REASON,
    SENSOR_NG_NET_RETURN_MONTH,
    SENSOR_NG_NET_RETURN_TODAY,
    SENSOR_NG_NET_RETURN_WEEK,
    SENSOR_NG_NET_RETURN_YEAR,
    SENSOR_NG_NEXT_ACTION,
    SENSOR_NG_PLAN_HORIZON,
    SENSOR_NG_PLAN_NET_COST,
    SENSOR_NG_SOLVE_TIME,
    SENSOR_NG_START_ADVICE_TIME,
    SENSOR_NG_TARIFFS_UPDATED,
    SENSOR_PAYBACK_BATTERY,
    SENSOR_PAYBACK_BOILER,
    SENSOR_PAYBACK_HEAT_PUMP,
    SENSOR_PAYBACK_PV,
    SENSOR_PAYBACK_TOTAL,
    SENSOR_SAVINGS_VS_NO_BATTERY,
    SENSOR_SAVINGS_VS_SELF_CONSUMPTION,
    SENSOR_SOLAR_POWER,
    SENSOR_SYSTEM_STATUS,
    SYSTEM_STATUS_OPTIONS,
    PurchaseClass,
    canonical_reserve_reason,
)
from .coordinator import AlphaEmsCoordinator
from .data_provider.measured import measured_load_today
from .data_provider.reasons import (
    REASON_CHARGER_NO_DATA,
    REASON_DESTINATION_EXPLANATION_MISSING,
    REASON_EV_SHADOW_ONLY,
    REASON_NO_REALISED_SOURCE,
    REASON_NOT_CONNECTED,
    REASON_NOT_PLANNED,
    REASON_SHADOW_JOINT_FAILED,
    REASON_SHADOW_JOINT_PENDING,
    REASON_TOO_FEW_SESSIONS,
)
from .ems.assets.boiler_legionella import next_cycle_due
from .ems.emergency_reserve.runtime import next_change_status
from .ems.energy.airco_expectation import day_quarter_starts, expected_airco_kwh
from .ems.energy.plan_totals import period_costs, period_totals
from .ems.ev.expectation import (
    REASON_FEW_SESSIONS,
    REASON_PATTERN_UNRELIABLE,
    SOURCE_NEED,
    SOURCE_PATTERN,
    SOURCE_PLAN,
    SOURCE_SESSIONS,
    day_part_kwh,
    expected_ev_kwh,
    session_expectation_low_confidence,
    sessions_in_window,
)
from .ems.ev.plan_compare import compare_session, session_actual_cost
from .ems.ev.plan_view import DECISION_REASONS as EV_DECISION_REASONS
from .ems.ev.plan_view import REASON_DISABLED
from .ems.ev.plan_view import SOC_FALLBACK_CODES as EV_SOC_FALLBACK_CODES
from .ems.ev.plan_view import STATUS_NO_PLAN as EV_STATUS_NO_PLAN
from .ems.ev.plan_view import STATUS_NOT_CONFIGURED as EV_STATUS_NOT_CONFIGURED
from .ems.ev.plan_view import STATUS_STATES as EV_STATUS_STATES
from .ems.ev.plan_view import derive_status as ev_derive_status
from .ems.ev.plan_view import target_mismatch as ev_target_mismatch
from .ems.execution.decision import (
    QuarterDecision,
    effective_hold_label,
    signed_power_kw,
)
from .ems.execution.decision import as_view as decision_view
from .ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_CURTAIL,
    ACTION_DISCHARGE,
    ACTION_EXPORT,
    ACTION_HOLD,
    ACTION_SELF_CONSUME,
    BELOW_MINIMUM,
    MIN_DELIVERY_KWH,
    PV_CHARGE_NOT_STEERABLE,
    plan_to_quarter_rows,
)
from .ems.forecast.device_roles import has_deferrable_device, resolve_device_roles
from .ems.forecast.error_trend import MAX_WEEKS
from .ems.forecast.error_trend import QUANTITIES as TREND_QUANTITIES
from .ems.forecast.load_components import (
    HEATING_NO_SLOPE,
    HEATING_OK,
    HEATING_TOO_FEW_DAYS,
    MIN_CLEAN_DAYS,
)
from .ems.forecast.types import ForecastSeries
from .ems.insight.accounting import equivalent_cycles
from .ems.insight.battery_charge_split import split_day
from .ems.insight.decision_benefit import NO_ALTERNATIVE_REASON
from .ems.insight.decision_text import (
    HELD_OVERRIDE_ACTIONS,
    HOLD_ALTERNATIVE,
    SELF_CONSUME_ALTERNATIVE,
    DecisionExplanation,
    explain_native_mode,
    explain_refused_charge,
    full_text,
)
from .ems.insight.destination_explainer import (
    DestinationExplanation,
    explain_destination,
)
from .ems.insight.explain import REASON_KEYS
from .ems.insight.finance_gaps import (
    missing_days_attributes,
    unfigured_days_attributes,
)
from .ems.insight.plan_execution import (
    RING_SIZE,
    STEERING_RECOVERY_GATE,
    daily_not_executed,
)
from .ems.insight.shadow_joint import (
    REASON_NO_EV_SPEC as SHADOW_JOINT_REASON_NO_EV_SPEC,
)
from .ems.insight.shadow_joint import (
    REASON_RECOGNITION_NOT_OK as SHADOW_JOINT_REASON_RECOGNITION_NOT_OK,
)
from .ems.insight.shadow_joint import STATUS_OK as SHADOW_JOINT_STATUS_OK
from .ems.insight.shadow_joint import STATUS_SKIPPED as SHADOW_JOINT_STATUS_SKIPPED
from .ems.outage.const import (
    CONF_OUTAGE_AREAS,
    CONF_OUTAGE_DEVICES,
    OUTAGE_MODE_NORMAL,
    OUTAGE_MODES,
    SENSOR_OUTAGE_AUTONOMY,
    SENSOR_OUTAGE_MODE,
    SENSOR_OUTAGE_SAVINGS,
    SENSOR_OUTAGE_STATUS,
)
from .ems.outage.publisher import outage_detection_configured
from .ems.outage.report import build_report, build_status
from .ems.tariffs.rules import netting_active_at
from .ems_bridge import (
    MAX_STEPS,
    MAX_STEPS_EXTENDED,
    STEP_H,
    WEAR_APPLY_RAISE,
    entry_options,
    resolve_coordinator_efficiency,
    resolved_wear_dc,
)
from .ems_history import (
    FLEX_ROLES,
    ROLE_MEAN_DAYS,
    flex_roles,
    profiled_role_means,
    role_quarter_means,
)
from .ems_plan_view import (
    LP_SERIES_QUANTITIES,
    PLAN_BASIS_LP,
    PLAN_SOURCE_LP,
    LpPlanView,
    advice_action,
    iso_utc,
    lp_series_rows,
)
from .ems_purchase_value_store import purchase_value_view
from .ems_runner import _add_back_temperatures, _live_steering, ev_options
from .ems_runtime.health_collect import summarize
from .ems_runtime.tariff_applied import candidate_version, last_applied
from .entity_cleanup import remove_sensor_registry_entries
from .plan import BatteryPlan
from .realized import _basis_map
from .sensor_provider import (
    EV_EXPECTED_KEYS,
    EV_PLAN_KEYS,
    SAVINGS_LEVEL_AFTER_WEAR,
    _applied_wear_rate_now,
    battery_efficiency,
    device_investments,
    ev_no_data,
    ev_not_connected,
    household_load_today,
    measured_sealed_days,
    net_return_after_wear_reading,
    no_measured_minute_today,
    payback_attributes,
    payback_reading,
    realised_savings,
    realised_savings_attributes,
    reason_payload,
    sealed_wear_rate_range,
    six_figures_attributes,
    unavailable_reason,
    unconfirmed_components,
    unrecorded_six_figure_attributes,
)
from .steering_status import (
    STATE_OPTIONS as STEERING_STATE_OPTIONS,
)
from .steering_status import (
    STEERING_TEXTS_KEY,
)
from .steering_status import (
    TEXT_PREFIX as STEERING_TEXT_PREFIX,
)
from .steering_status import (
    status_report as steering_report,
)
from .storage import interval_start_utc
from .storage_reader import learned_days

_LOGGER = logging.getLogger(__name__)

#: Duplicate sensors, disabled by default and by a one-off registry migration
#: (#5314). Kept instead: ``actual_load_so_far``, ``net_return_after_wear`` and
#: the EV status sensors. The outage trio stays: the dashboard reads it.
DUPLICATE_SENSOR_KEYS: frozenset[str] = frozenset(
    {
        SENSOR_MEASURED_LOAD_SO_FAR,
        SENSOR_ECONOMIC_VALUE,
        SENSOR_NG_DESTINATION_EXPLANATION,
    }
)


@dataclass(frozen=True, kw_only=True)
class AlphaEmsSensorDescription(SensorEntityDescription):
    """Describes one Alpha EMS sensor and how to derive it."""

    value_fn: Callable[[AlphaEmsCoordinator], float | int | str | datetime | None]
    attributes_fn: Callable[[AlphaEmsCoordinator], dict[str, Any]] | None = None
    #: Optional, and set on exactly one sensor. Given the previous entry, returns
    #: the Activity line this refresh deserves -- or ``None``, which is the
    #: overwhelmingly common answer. Declared on the description rather than
    #: subclassing the entity so the twelve sensors stay one class.
    activity_fn: (
        Callable[[AlphaEmsCoordinator, ActivityState | None], ActivityEntry | None]
        | None
    ) = None
    #: Optional. Home Assistant reads ``last_reset`` from the entity, so the
    #: description carries the hook; only the insight net-return sensors set it.
    last_reset_fn: Callable[[AlphaEmsCoordinator], datetime | None] | None = None
    #: Optional. When set and false, the entity is unavailable (not just unknown).
    available_fn: Callable[[AlphaEmsCoordinator], bool] | None = None
    #: When true the entity is an ``AlphaEmsUnrecordedSensor``: the names in
    #: ``UNRECORDED_ATTRIBUTES`` stay out of the recorder (#530).
    unrecorded: bool = False

    def __post_init__(self) -> None:
        """Default the translation key to the sensor key and fill the precision.

        Every sensor is named through ``translation_key`` (en and nl), so a
        description never has to repeat it. ``suggested_display_precision`` is
        taken from ``_DISPLAY_PRECISION`` when the description sets none: it is
        display only, the state keeps the value the value function returns.
        """
        if self.translation_key is None:
            object.__setattr__(self, "translation_key", self.key)
        if self.suggested_display_precision is None and self.key in _DISPLAY_PRECISION:
            object.__setattr__(
                self, "suggested_display_precision", _DISPLAY_PRECISION[self.key]
            )


#: Decimals the value function rounds to, per sensor key, for the display.
_DISPLAY_PRECISION: dict[str, int] = {
    **dict.fromkeys(
        (
            "expected_house_load_today",
            "expected_house_load_tomorrow",
            "expected_base_load",
            "expected_pv",
            "measured_load_so_far",
            "actual_load_so_far",
            "expected_remaining_load",
            "expected_net_import",
            "expected_net_export",
            "expected_energy_cost",
            "expected_heating_cooling",
            "expected_boiler",
            "expected_ev_need",
            "battery_usable_energy",
        ),
        2,
    ),
    **dict.fromkeys(
        (
            "battery_planned_power",
            "house_load_power",
            "solar_power",
            "grid_power",
            "battery_power",
            "battery_throughput",
            "ng_equivalent_cycles_today",
        ),
        3,
    ),
    "battery_soc": 1,
    **dict.fromkeys(
        (
            "ng_net_return_today",
            "ng_net_return_week",
            "ng_net_return_month",
            "ng_net_return_year",
            "net_return_after_wear",
        ),
        2,
    ),
    "economic_value": 4,
    # Display precision is deliberately separate from the state rounding
    # (PRICE_SENSOR_PRECISION).
    "import_price": 3,
    "export_price": 3,
}


def _insight(coordinator: AlphaEmsCoordinator) -> Any:
    """Return the insight snapshot, or ``None`` when there is none."""
    return getattr(coordinator, "insight", None)


def _ng_field(name: str) -> Callable[[AlphaEmsCoordinator], Any]:
    """Build a value function that delegates to one snapshot field."""

    def value(coordinator: AlphaEmsCoordinator) -> Any:
        snapshot = _insight(coordinator)
        return None if snapshot is None else getattr(snapshot, name, None)

    return value


def _ng_enum(
    name: str, options: tuple[str, ...]
) -> Callable[[AlphaEmsCoordinator], str | None]:
    """Like ``_ng_field``, but a value outside ``options`` is ``None``."""
    field = _ng_field(name)

    def value(coordinator: AlphaEmsCoordinator) -> str | None:
        raw = field(coordinator)
        raw = None if raw is None else str(raw)
        return raw if raw in options else None

    return value


def _ng_fallback_reason_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """The fallback reason; ``none`` while the LP plan is in use and nothing applies."""
    raw = _ng_enum("fallback_reason", NG_FALLBACK_REASON_OPTIONS)(coordinator)
    if raw is not None:
        return raw
    if _ng_field("active_strategy")(coordinator) == "lp":
        return "none"
    return None


def _fallback_cause_counters(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Cause counters of the open recovery while the reason is ``recovery_timed_out``.

    ``ok_solves`` and ``reloads`` are counts, ``last_failure`` the last failing
    reason code; nothing else is published and the dict is empty otherwise.
    """
    snapshot = _insight(coordinator)
    if getattr(snapshot, "fallback_reason", None) != "recovery_timed_out":
        return {}
    cause = getattr(getattr(coordinator, "ems_live", None), "recovery_cause", None)
    if cause is None:
        return {}
    return {
        "ok_solves": getattr(cause, "ok_solves", None),
        "reloads": getattr(cause, "reloads", None),
        "last_failure": getattr(cause, "last_failure", None),
    }


def _ng_fallback_reason_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Recovery cause counters plus the reason code and text while unknown."""
    attrs = _fallback_cause_counters(coordinator)
    if _ng_fallback_reason_value(coordinator) is not None:
        return attrs
    return _with_value_reason(
        coordinator, SENSOR_NG_FALLBACK_REASON, attrs, _ng_fallback_reason_value
    )


def _system_status(coordinator: AlphaEmsCoordinator) -> str | None:
    """Worst health result; ``None`` until the first run."""
    summary = summarize(getattr(coordinator, "health_results", None))
    return None if summary is None else summary["status"]


def _system_status_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Counts per severity and the failing check ids; plain values only."""
    summary = summarize(getattr(coordinator, "health_results", None))
    if summary is None:
        return {}
    return {k: v for k, v in summary.items() if k != "status"}


def _battery_efficiency_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Round-trip efficiency in percent that the plan applies.

    The source (``learned``, ``configured`` or ``default``) is the
    ``applied_source`` attribute; the raw learned value stays in ``learned``.
    """
    return battery_efficiency(coordinator)["applied_pct"]


def _battery_efficiency_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Configured, learned, applied value and source, rejected value and gap."""
    report = battery_efficiency(coordinator)
    attrs: dict[str, Any] = {
        "configured": report["configured_pct"],
        "learned": report["learned_pct"],
        "gap_pct": report["gap_pct"],
        "source": report["source"],
        "applied_pct": report["applied_pct"],
        "applied_source": report["applied_source"],
        "confidence": report["confidence"],
        "learned_rejected": report["learned_rejected"],
        "rejected_reason": report["rejected_reason"],
    }
    reason = (
        unavailable_reason(coordinator, SENSOR_BATTERY_EFFICIENCY)
        if report["applied_pct"] is None
        else None
    )
    attrs["unavailable_reason"] = reason["code"] if reason else None
    attrs["unavailable_reason_text"] = reason["text"] if reason else None
    return attrs


def _blocked_reason(coordinator: AlphaEmsCoordinator) -> str | None:
    """The selector's refusal reason of the last cycle, if it is a known key."""
    reason = getattr(getattr(coordinator, "ems_live", None), "blocked_reason", None)
    return reason if reason in REASON_KEYS else None


def _lp_not_steering(coordinator: AlphaEmsCoordinator) -> bool:
    """True while the live selector hands the battery to the native mode."""
    return (
        getattr(getattr(coordinator, "ems_live", None), "own_mode_active", False)
        is True
    )


def _reserve_held(coordinator: AlphaEmsCoordinator) -> bool | None:
    """Fresh read-back verdict: does the managed reserve hold the SoC?"""
    read_soc = getattr(coordinator, "read_soc_percent", None)
    soc = read_soc() if callable(read_soc) else None
    return reserve_holds_soc(getattr(coordinator, "backup_reserve", None), soc)


def _hold_not_executed_now(coordinator: AlphaEmsCoordinator) -> Any:
    """The not-executed hold record when it covers the current hold row, else None.

    Display only. The window check is by quarter, so a record whose window has
    passed no longer covers the current quarter.
    """
    record = getattr(coordinator, "hold_not_executed_record", None)
    if record is None or record.decision != DECISION_MODEL_SELF_CONSUME:
        return None
    lp_view = getattr(coordinator, "lp_plan_view", None)
    view = lp_view() if callable(lp_view) else None
    k = _lp_current_index(view)
    if k is None:
        return None
    if not record.covers(iso_utc(view.anchor + timedelta(hours=view.step_h * k))):
        return None
    row = _lp_current_row(coordinator, view)
    if row is None or row.action != "hold":
        return None
    return record


def _modelled_current_action(coordinator: AlphaEmsCoordinator) -> str | None:
    """``self_consume`` while the outage/EPS record or the cap models the hold."""
    capped = _financial_cap_active(coordinator)
    record = getattr(coordinator, "hold_execution_record", None)
    if not capped and (
        record is None or record.decision != DECISION_MODEL_SELF_CONSUME
    ):
        return None
    lp_view = getattr(coordinator, "lp_plan_view", None)
    view = lp_view() if callable(lp_view) else None
    k = _lp_current_index(view)
    if k is None:
        return None
    # A capped financial hold is self-consumption in every quarter, whether or
    # not this quarter's record exists yet (no hold/self_consume flapping).
    if not capped and record.quarter_start != iso_utc(
        view.anchor + timedelta(hours=view.step_h * k)
    ):
        return None
    row = _lp_current_row(coordinator, view)
    if row is None or row.action != "hold":
        return None
    return ACTION_SELF_CONSUME


def _modelled_display_action(coordinator: AlphaEmsCoordinator) -> str | None:
    """``self_consume`` while the current quarter's hold is modelled, else None.

    Display only: execution keeps reading the translated ``hold`` row. The
    outage/EPS record and the not-executed window both give ``self_consume``.
    """
    modelled = _modelled_current_action(coordinator)
    if modelled is not None:
        return modelled
    if _hold_not_executed_now(coordinator) is not None:
        return ACTION_SELF_CONSUME
    return None


def _recovery_reason(coordinator: AlphaEmsCoordinator) -> str | None:
    """The live reason while the selector is in a restart-recovery gate, else None."""
    if _live_steering(coordinator) != STEERING_RECOVERY_GATE:
        return None
    return str(getattr(getattr(coordinator, "ems_live", None), "reason", None))


def _recovery_marker(coordinator: AlphaEmsCoordinator) -> str | None:
    """The recovery reason while the read-back does not (freshly) hold the SoC.

    Display only: the ``recovery`` marker of ``next_action``.
    """
    reason = _recovery_reason(coordinator)
    if reason is None or _reserve_held(coordinator) is True:
        return None
    return reason


def _ng_next_action_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """The effective action: ``native`` while the LP does not steer.

    ``hold`` only when the reserve's fresh read-back holds the SoC. During a
    recovery gate without a fresh read-back, the last known intent (display
    only, in memory) instead of ``native``.

    Otherwise the leading plan's translated row of the current quarter, and
    without an LP plan view the insight's action.
    """
    if _recovery_marker(coordinator) is not None:
        return _last_known_intent(coordinator)
    value = _ng_next_action_normal(coordinator)
    if _recovery_reason(coordinator) is None:
        # Outside recovery: remember it; this also clears the recovery state.
        with contextlib.suppress(AttributeError, TypeError):
            coordinator._next_action_last_intent = value
    return value


def _last_known_intent(coordinator: AlphaEmsCoordinator) -> str:
    """Last value published outside recovery, else the LP row action, else native."""
    last = getattr(coordinator, "_next_action_last_intent", None)
    if isinstance(last, str) and last:
        return last
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    if row is not None:
        return advice_action(row.action)
    return "native"


def _ng_next_action_normal(coordinator: AlphaEmsCoordinator) -> str | None:
    target = _active_target(coordinator)
    if target is not None:
        # Display only: the executing target outranks the LP quarter row.
        return _LP_INTENT_ACTION[target["intent"]]
    if _lp_not_steering(coordinator):
        return "hold" if _reserve_held(coordinator) is True else "native"
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    if row is None:
        return _ng_enum("next_action", NG_ACTION_OPTIONS)(coordinator)
    if _refused_charge_decision(coordinator) is not None:
        return "hold"
    modelled = _modelled_display_action(coordinator)
    effective = (
        modelled if modelled is not None else advice_action(_display_row_action(row))
    )
    if _held_overrides(coordinator, effective):
        return "hold"
    if effective == ACTION_CHARGE and _charge_impossible_now(coordinator):
        return ACTION_SELF_CONSUME
    return effective


def _refused_charge_decision(
    coordinator: AlphaEmsCoordinator,
) -> tuple[QuarterDecision, str] | None:
    """The frozen decision and its displayed reason when execution refused a charge.

    Only while the LP row of the current quarter is a charge and the decision is a
    hold with the blocked purchase class or the ``below_minimum_delivery`` reason
    (a run execution treats as target met) or the ``below_reserve`` reason (an
    explicit allow-list: other frozen hold reasons keep their own display).
    ``refusal`` is ``None`` for the tiny top-up, so the reason is
    ``decision.refusal or decision.reason``. Display only.
    """
    if _lp_not_steering(coordinator):
        return None
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    if row is None or row.action != ACTION_CHARGE:
        return None
    decision = _quarter_decision(coordinator)
    if (
        decision is None
        or decision.action != "hold"
        or (
            decision.purchase_class is not PurchaseClass.PRECAUTIONARY_BLOCKED
            and decision.reason not in (BELOW_MINIMUM, REASON_BELOW_RESERVE)
        )
    ):
        return None
    return decision, str(decision.refusal or decision.reason)


def _lp_row_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The raw LP row beside a refused charge: ``lp_row_action``, top-up in kWh."""
    if _refused_charge_decision(coordinator) is None:
        return {}
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    return {
        "lp_row_action": row.action,
        "planned_top_up_kwh": float(row.battery_kwh),
    }


def _held_overrides(coordinator: AlphaEmsCoordinator, action: str | None) -> bool:
    """True when the battery is held at the reserve and ``action`` is a discharge.

    Shared by ``next_action`` and ``next_planned_action``; both judge the
    current quarter. The verdict is the reserve read-back (``_reserve_held``);
    only an unknown read-back falls back to ``battery_held_at_floor``.
    """
    if action not in {a.value for a in HELD_OVERRIDE_ACTIONS}:
        return False
    return _held_at_reserve(coordinator)


def _held_at_reserve(coordinator: AlphaEmsCoordinator) -> bool:
    """The one reserve-hold verdict of ``next_action`` and ``next_planned_action``.

    The reserve read-back when it is known, else ``battery_held_at_floor``.
    """
    verdict = _reserve_held(coordinator)
    if verdict is not None:
        return verdict
    held = getattr(coordinator, "battery_held_at_floor", None)
    return callable(held) and held() is True


#: Display only: at or above this SoC (percent) a charge cannot take energy.
_CHARGE_CEILING_SOC_PERCENT = 99.0
#: Display only: a planned battery power at or below this (kW) counts as zero.
_PLANNED_POWER_ZERO_KW = 0.005


def _charge_impossible_now(coordinator: AlphaEmsCoordinator) -> bool:
    """True when a displayed ``charge`` cannot physically happen right now.

    Display only, never read by planning or execution. Either the SoC is at the
    charge ceiling, or the current row is a charge with a planned battery power
    of 0 while the measured PV is below the house load. Unknown inputs give
    False, so the value stays what it was.
    """
    try:
        soc = coordinator.read_soc_percent()
    except Exception:
        soc = None
    if (
        isinstance(soc, int | float)
        and not isinstance(soc, bool)
        and soc >= _CHARGE_CEILING_SOC_PERCENT
    ):
        return True
    try:
        row = _lp_current_row(coordinator, coordinator.lp_plan_view())
        flows = coordinator.read_flows()
        pv_w, load_w = flows.pv_w, flows.house_load_w
    except Exception:
        return False
    if row is None or row.action != ACTION_CHARGE:
        return False
    if not isinstance(pv_w, int | float) or not isinstance(load_w, int | float):
        return False
    return row.battery_kwh / STEP_H <= _PLANNED_POWER_ZERO_KW and pv_w < load_w


def _ng_reason_value(coordinator: AlphaEmsCoordinator) -> str | None:
    blocked = _blocked_reason(coordinator)
    if blocked is not None:
        return blocked
    if _lp_not_steering(coordinator):
        return "lp_not_steering"
    refused = _refused_charge_decision(coordinator)
    if refused is not None:
        return refused[1] if refused[1] in REASON_KEYS else None
    not_executed = _hold_not_executed_now(coordinator)
    if not_executed is not None:
        return not_executed.reason
    snapshot = _insight(coordinator)
    reason = None if snapshot is None else snapshot.next_action_reason
    key = None if reason is None else reason.reason_key
    key = None if key is None else canonical_reserve_reason(key)
    if _reason_held_at_reserve(coordinator, key):
        return "held_at_reserve"
    return key if key in REASON_KEYS else None


def _reason_held_at_reserve(coordinator: AlphaEmsCoordinator, key: str | None) -> bool:
    """Display only: a discharge label while the battery sits at the reserve."""
    return key in (
        "discharge_high_price",
        "self_consume_flat_price",
    ) and _held_overrides(coordinator, "discharge")


def _ng_reason_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    if _blocked_reason(coordinator) is not None:
        live = coordinator.ems_live
        return {"binding": [], "missing": list(live.blocked_missing)}
    if _lp_not_steering(coordinator):
        return {
            "binding": [],
            "missing": [],
            "fallback_reason": getattr(coordinator.ems_live, "reason", None),
            "reserve_held": _reserve_held(coordinator),
        }
    snapshot = _insight(coordinator)
    reason = None if snapshot is None else snapshot.next_action_reason
    if reason is None:
        return {}
    attributes = {"binding": list(reason.binding), **dict(reason.params)}
    original = canonical_reserve_reason(reason.reason_key)
    if _reason_held_at_reserve(coordinator, original):
        attributes["original_reason"] = original
    return attributes


_HOLD_NOT_EXECUTED_TEXT_EN = (
    "Now: the battery covers the house. Holding earns nothing, so the plan "
    "does not hold the battery. Alternative: the battery covers the house."
)
_HOLD_NOT_EXECUTED_TEXT_NL = (
    "Nu: de batterij dekt het huis. Vasthouden levert niets op, dus het plan "
    "houdt de batterij niet vast. Alternatief: de batterij dekt het huis."
)
_HOLD_WRITE_BUDGET_TEXT_EN = (
    "Now: the battery covers the house. Holding would earn money, but the "
    "daily budget for writes to the inverter is spent. Alternative: the "
    "battery covers the house."
)
_HOLD_WRITE_BUDGET_TEXT_NL = (
    "Nu: de batterij dekt het huis. Vasthouden zou geld opleveren, maar het "
    "dagbudget voor schrijfacties naar de omvormer is op. Alternatief: de "
    "batterij dekt het huis."
)


def _target_explanation(
    coordinator: AlphaEmsCoordinator, target: dict[str, Any]
) -> DecisionExplanation:
    """Explain the executing target (display only), keeping the stored facts."""
    found = getattr(coordinator, "decision_explanation", None)
    found = found if isinstance(found, DecisionExplanation) else None
    export = target["intent"] == EXECUTION_INTENT_NET_EXPORT
    power = target.get("power_kw")
    shown = "" if power is None else f" ({abs(power):.1f} kW)"
    how_en = "exporting to the grid" if export else "charging from the grid"
    how_nl = "exporteert naar het net" if export else "laadt van het net"
    en = (
        f"Now: the battery is {how_en}{shown}. "
        "The active execution target takes precedence over the LP quarter row."
    )
    nl = (
        f"Nu: de batterij {how_nl}{shown.replace('.', ',')}. "
        "Het actieve uitvoeringsdoel gaat voor op de LP-kwartierrij."
    )
    action = _LP_INTENT_ACTION[target["intent"]]
    if found is not None:
        return replace(
            found,
            action=action,
            text_en=en,
            text_nl=nl,
            text_full_en=en,
            text_full_nl=nl,
        )
    return DecisionExplanation(
        action=action,
        text_en=en,
        text_nl=nl,
        text_full_en=en,
        text_full_nl=nl,
        benefit_eur=None,
        alternative=HOLD_ALTERNATIVE,
        tariffs_confirmed=False,
        reasons=(),
    )


def _decision_explanation(coordinator: AlphaEmsCoordinator) -> Any:
    target = _active_target(coordinator)
    if target is not None:
        return _target_explanation(coordinator, target)
    if _lp_not_steering(coordinator):
        return explain_native_mode(_reserve_held(coordinator))
    found = getattr(coordinator, "decision_explanation", None)
    found = found if isinstance(found, DecisionExplanation) else None
    skipped = _hold_not_executed_now(coordinator)
    if found is not None and skipped is not None:
        reason = getattr(skipped, "reason", HOLD_NOT_EXECUTED_NO_BENEFIT)
        budget = reason == HOLD_NOT_EXECUTED_WRITE_BUDGET
        text_en = _HOLD_WRITE_BUDGET_TEXT_EN if budget else _HOLD_NOT_EXECUTED_TEXT_EN
        text_nl = _HOLD_WRITE_BUDGET_TEXT_NL if budget else _HOLD_NOT_EXECUTED_TEXT_NL
        return replace(
            found,
            action=ACTION_SELF_CONSUME,
            text_en=text_en,
            text_nl=text_nl,
            text_full_en=text_en,
            text_full_nl=text_nl,
            reasons=(*found.reasons, reason),
            # Display only: no amount, the alternative is the house cover.
            display_benefit_eur=None,
            display_alternative=SELF_CONSUME_ALTERNATIVE,
            display_alternative_cost_eur=None,
            display_chosen_cost_eur=None,
            display_reasons=(
                *(r for r in found.reasons if r != NO_ALTERNATIVE_REASON),
                reason,
            ),
            best_alternative=None,
            best_alternative_benefit_eur=None,
            best_alternative_cost_eur=None,
            best_alternative_reason=None,
        )
    if found is not None and _pv_charge_not_steerable_now(coordinator):
        # Display only: the stored explanation keeps its facts, the text no
        # longer promises a charge the plan does not steer.
        return replace(
            found,
            action=ACTION_HOLD,
            text_en=_PV_CHARGE_TEXT_EN,
            text_nl=_PV_CHARGE_TEXT_NL,
            text_full_en=_PV_CHARGE_TEXT_EN,
            text_full_nl=_PV_CHARGE_TEXT_NL,
        )
    refused = _refused_charge_decision(coordinator)
    if refused is not None and found is not None:
        # Keep the reserve facts of the stored explanation: only the text,
        # action and money terms describe the refusal.
        return replace(
            explain_refused_charge(
                refused[1], tariffs_confirmed=found.tariffs_confirmed
            ),
            recovery_mode=found.recovery_mode,
            reserve_level=found.reserve_level,
            level_source=found.level_source,
            held_at_reserve=found.held_at_reserve,
        )
    return found


def _decision_language(coordinator: AlphaEmsCoordinator) -> str:
    language = getattr(getattr(coordinator.hass, "config", None), "language", "en")
    return "nl" if str(language or "en").lower().startswith("nl") else "en"


def _ng_decision_explanation_value(coordinator: AlphaEmsCoordinator) -> str | None:
    found = _decision_explanation(coordinator)
    if found is None:
        return None
    return found.text_nl if _decision_language(coordinator) == "nl" else found.text_en


def _ng_decision_explanation_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    gate = getattr(getattr(coordinator, "ems_shadow", None), "tariff_gate", None)
    gate_attrs: dict[str, Any] = (
        {}
        if gate is None
        else {
            "tariff_status": str(gate.tariff_status),
            "gate_reasons": sorted(str(r) for r in gate.reasons),
            "safe_behaviour": str(gate.safe_behaviour),
        }
    )
    found = _decision_explanation(coordinator)
    if found is None:
        return gate_attrs
    decision = _display_quarter_decision(coordinator)
    # A hold's display values (one amount, one alternative) replace the stored
    # ones here only; the stored values stay the gates' inputs.
    shown = found.display_alternative is not None
    return {
        **gate_attrs,
        "purchase_value": purchase_value_view(coordinator),
        **_lp_row_attributes(coordinator),
        "action": found.action,
        "benefit_eur": found.display_benefit_eur if shown else found.benefit_eur,
        "alternative": found.display_alternative if shown else found.alternative,
        "estimate": True,
        "tariffs_confirmed": found.tariffs_confirmed,
        "reasons": list(
            found.display_reasons
            if shown and found.display_reasons is not None
            else found.reasons
        ),
        "chosen_cost_eur": (
            found.display_chosen_cost_eur if shown else found.chosen_cost_eur
        ),
        "alternative_cost_eur": (
            found.display_alternative_cost_eur if shown else found.alternative_cost_eur
        ),
        "best_alternative": found.best_alternative,
        "best_alternative_benefit_eur": found.best_alternative_benefit_eur,
        "best_alternative_cost_eur": found.best_alternative_cost_eur,
        "best_alternative_reason": found.best_alternative_reason,
        "text_en": found.text_en,
        "text_nl": found.text_nl,
        "text_full_en": full_text(found, "en"),
        "text_full_nl": full_text(found, "nl"),
        "recovery_mode": found.recovery_mode,
        "reserve_level": found.reserve_level,
        "level_source": found.level_source,
        "held_at_reserve": found.held_at_reserve,
        **_executed_display_attributes(
            found.action,
            None if decision is None else _decision_display(coordinator, decision),
        ),
        "reserve_readback_pct": _reserve_readback_pct(coordinator),
        "write_floor_pct": _plan_reserve_pct(coordinator),
    }


#: Attribute keys of the destination sensor, documented field by field in
#: ``docs/ems-ng/DESTINATION_EXPLANATION_FIELDS.md`` (a test keeps them equal).
DESTINATION_ATTRIBUTE_KEYS: tuple[str, ...] = (
    "reason_en",
    "reason_nl",
    "runner_up",
    "battery_eur_per_kwh",
    "boiler_eur_per_kwh",
    "ev_eur_per_kwh",
    "export_eur_per_kwh",
    "shadow_net_cost_eur",
    "shadow_ev_kwh",
    "shadow_boiler_kwh",
    "shadow_battery_charge_kwh",
    "shadow_battery_discharge_kwh",
    "shadow_export_kwh",
)


def _shadow_joint_ok(coordinator: AlphaEmsCoordinator) -> Any:
    """The shadow joint result when the option is on and its status is ok."""
    if not ev_options(coordinator).get("ev_shadow_joint_enabled"):
        return None
    result = getattr(getattr(coordinator, "ems_shadow", None), "shadow_joint", None)
    if getattr(result, "status", None) != SHADOW_JOINT_STATUS_OK:
        return None
    return result


def _boiler_heat_cost_eur_per_kwh(coordinator: AlphaEmsCoordinator) -> float | None:
    """Boiler alternative value: unsteered heat cost per kWh of the newest day.

    ``boiler_flat_cost_eur / boiler_kwh`` of the most recent finance day row
    with ``boiler_kwh > 0`` and both fields set (the day's mean import price,
    efficiency 1 for an electric element). ``None`` when boiler planning is
    off, there is no store or no qualifying row; never 0 or negative.
    """
    if not getattr(getattr(coordinator, "config", None), "has_boiler_plan", False):
        return None
    store = getattr(coordinator, "finance_day_store", None)
    if store is None:
        return None
    for row in reversed(list(store.rows())):
        kwh = row.get("boiler_kwh")
        cost = row.get("boiler_flat_cost_eur")
        if isinstance(kwh, bool) or isinstance(cost, bool):
            continue
        if not isinstance(kwh, (int, float)) or not isinstance(cost, (int, float)):
            continue
        if not (math.isfinite(kwh) and math.isfinite(cost)) or kwh <= 0:
            continue
        value = cost / kwh
        return value if math.isfinite(value) and value > 0 else None
    return None


def _destination_explanation(
    coordinator: AlphaEmsCoordinator,
) -> DestinationExplanation | None:
    if _shadow_joint_ok(coordinator) is None:
        return None
    efficiency = battery_efficiency(coordinator).get("applied_pct")
    return explain_destination(
        export_price=_export_price_value(coordinator),
        import_price=_import_price_value(coordinator),
        round_trip_efficiency=None if efficiency is None else efficiency / 100.0,
        battery_wear_eur_per_kwh=_applied_wear_rate_now(coordinator),
        boiler_heat_cost_eur_per_kwh=_boiler_heat_cost_eur_per_kwh(coordinator),
    )


def _destination_available(coordinator: AlphaEmsCoordinator) -> bool:
    """Available while the option is on: an unavailable entity shows no reason."""
    return bool(ev_options(coordinator).get("ev_shadow_joint_enabled"))


def _destination_reason(coordinator: AlphaEmsCoordinator) -> dict[str, str]:
    """Why the destination sensor holds no value (call only without one)."""
    result = getattr(getattr(coordinator, "ems_shadow", None), "shadow_joint", None)
    status = getattr(result, "status", None)
    if result is None:
        code = REASON_SHADOW_JOINT_PENDING
    elif status == SHADOW_JOINT_STATUS_OK:
        code = REASON_DESTINATION_EXPLANATION_MISSING
    elif status == SHADOW_JOINT_STATUS_SKIPPED and getattr(result, "reason", None) in (
        SHADOW_JOINT_REASON_RECOGNITION_NOT_OK,
        SHADOW_JOINT_REASON_NO_EV_SPEC,
    ):
        code = result.reason
    else:
        code = REASON_SHADOW_JOINT_FAILED
    return reason_payload(code)


def _destination_value(coordinator: AlphaEmsCoordinator) -> str | None:
    if ev_not_connected(coordinator):
        return _ev_status_text(coordinator, "not_connected")
    found = _destination_explanation(coordinator)
    return None if found is None else found.chosen


def _destination_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    attrs = _destination_detail_attributes(coordinator)
    if ev_not_connected(coordinator):
        attrs["status"] = "not_connected"
        attrs["status_text"] = _ev_status_text(coordinator, "not_connected")
    return attrs


def _destination_detail_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    found = _destination_explanation(coordinator)
    result = _shadow_joint_ok(coordinator)
    if found is None or result is None:
        attrs: dict[str, Any] = {}
        _write_reason(attrs, _destination_reason(coordinator))
        return attrs
    per_kwh = {a.destination: a.value_eur_per_kwh for a in found.alternatives}
    return {
        "reason_en": found.reason_en,
        "reason_nl": found.reason_nl,
        "runner_up": found.runner_up,
        "battery_eur_per_kwh": per_kwh["battery"],
        "boiler_eur_per_kwh": per_kwh["boiler"],
        "ev_eur_per_kwh": per_kwh["ev"],
        "export_eur_per_kwh": per_kwh["export"],
        "shadow_net_cost_eur": result.net_cost_eur,
        "shadow_ev_kwh": result.ev_kwh,
        "shadow_boiler_kwh": result.boiler_kwh,
        "shadow_battery_charge_kwh": result.battery_charge_kwh,
        "shadow_battery_discharge_kwh": result.battery_discharge_kwh,
        "shadow_export_kwh": result.export_kwh,
    }


def _ng_plan_horizon_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The longest horizon the current options allow; the state is the planned one."""
    extended = entry_options(coordinator).get(CONF_HORIZON_EXTENDED_ENABLED) is True
    steps = MAX_STEPS_EXTENDED if extended else MAX_STEPS
    return {"max_horizon_h": steps * STEP_H}


def last_campaign_trade_fields(coordinator: Any) -> dict[str, Any]:
    """The last finished campaign's trade result and end time (``None`` if none).

    Read from the terminal payload the coordinator keeps (``trade_result_eur``,
    ``finished_at``); it does not survive a restart, so an empty value is not
    proof that no campaign ever ran.
    """
    payload = getattr(coordinator, "_last_campaign_result", None)
    if not isinstance(payload, dict):
        payload = {}
    return {
        "last_campaign_trade_result_eur": payload.get("trade_result_eur"),
        "last_campaign_ended_at": payload.get("finished_at"),
    }


NET_RETURN_BASELINE = "house_without_battery"
_NG_NET_RETURN_BASIS_NOTE = (
    "The figure is the saving against a house without a battery, not import "
    "minus export and not a cash balance. soc_adjust_eur and "
    "soc_revaluation_eur are a theoretical stored-energy value, not cash."
)
_NET_RETURN_AFTER_WEAR_BASIS_NOTE = (
    "The figure is the saving against a house without a battery. Battery wear "
    "is included; no stored-energy value is. It is not a cash balance."
)


_NG_WEAR_BASIS_NOTE = (
    "wear_eur = wear rate x DC discharge kWh; equivalent cycles count charge "
    "and discharge, so cost per cycle assumes an equal split"
)


def _round3(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


NET_RETURN_MONTH_WEAR_BASIS = "sealed_per_day+current_rate_open_days"
#: Week and year are sums of sealed days (stored wear each) plus the open day.
NET_RETURN_PERIOD_BASIS = "sealed_days+open_day"
NET_RETURN_PERIOD_WEAR_BASIS = "sealed_per_day+open_day_cash"
_NET_RETURN_KEYS_BY_FIELD = {
    "net_today": SENSOR_NG_NET_RETURN_TODAY,
    "net_month": SENSOR_NG_NET_RETURN_MONTH,
    "net_week": SENSOR_NG_NET_RETURN_WEEK,
    "net_year": SENSOR_NG_NET_RETURN_YEAR,
}


def _ng_net_return_attributes(
    field: str,
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    key = _NET_RETURN_KEYS_BY_FIELD[field]
    value_fn = _ng_field(f"{field}_eur")

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        return _with_value_reason(
            coordinator, key, _net_return_base(coordinator), value_fn
        )

    def _net_return_base(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        # Campaign money is a monthly-scale figure: shown on the month sensor only.
        extra = last_campaign_trade_fields(coordinator) if field == "net_month" else {}
        if field == "net_month":
            extra = {**extra, "wear_basis": NET_RETURN_MONTH_WEAR_BASIS}
        if field in ("net_week", "net_year"):
            extra = {
                "wear_basis": NET_RETURN_PERIOD_WEAR_BASIS,
                "basis": NET_RETURN_PERIOD_BASIS,
            }
        snapshot = _insight(coordinator)
        if snapshot is None:
            return extra
        incomplete = getattr(snapshot, f"incomplete_minutes_{field[4:]}", 0.0)
        attrs: dict[str, Any] = {
            "incomplete_minutes": float(incomplete or 0.0),
            "baseline": NET_RETURN_BASELINE,
            "basis_note": _NG_NET_RETURN_BASIS_NOTE,
        }
        soc = getattr(snapshot, f"soc_revaluation_{field[4:]}_eur", None)
        if soc is not None:
            attrs["soc_revaluation_eur"] = soc
            cash = getattr(snapshot, f"{field}_eur", None)
            if cash is not None:
                attrs["cash_result_eur"] = cash
                attrs["net_incl_stored_value_eur"] = cash + soc
        net = getattr(snapshot, field, None)
        if net is not None:
            attrs |= {
                "import_saving_eur": net.import_saving_eur,
                "export_gain_eur": net.export_gain_eur,
                "wear_eur": net.wear_eur,
                "soc_adjust_eur": net.soc_adjust_eur,
                "total_eur": net.total_eur,
                "discharge_dc_kwh": _round3(net.discharge_dc_kwh),
                "throughput_dc_kwh": _round3(net.throughput_dc_kwh),
                "wear_basis_note": _NG_WEAR_BASIS_NOTE,
            }
        return attrs | extra

    return attributes


def _ng_start_advice_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    snapshot = _insight(coordinator)
    advice = None if snapshot is None else snapshot.start_advice
    start = None if snapshot is None else snapshot.start_advice_at
    attrs: dict[str, Any] = {}
    if advice is not None and start is not None:
        length = advice.end_step - advice.start_step
        attrs = {
            "end": start + length * timedelta(minutes=15),
            "cost_eur": advice.cost_eur,
            "saving_eur": advice.saving_eur,
        }
    return _with_value_reason(
        coordinator, SENSOR_NG_START_ADVICE_TIME, attrs, _ng_field("start_advice_at")
    )


def _ng_tariffs_updated(coordinator: AlphaEmsCoordinator) -> datetime | None:
    """When the last supplier period was auto-applied, or ``None`` before any."""
    record = last_applied(coordinator.hass, coordinator.entry.entry_id)
    try:
        return datetime.fromisoformat(record["applied_at"]) if record else None
    except (KeyError, TypeError, ValueError):
        return None


def _ng_tariffs_updated_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Effective period and ids of the last applied period; never an amount."""
    record = last_applied(coordinator.hass, coordinator.entry.entry_id)
    pending = candidate_version(coordinator.hass, coordinator.entry.entry_id)
    extra = {} if pending is None else {"registry_update_version": pending}
    if record is None:
        attrs = _with_value_reason(
            coordinator, SENSOR_NG_TARIFFS_UPDATED, {}, lambda c: None
        )
        return {**attrs, **extra}
    return {
        **extra,
        "effective_from": record.get("valid_from"),
        "effective_to": record.get("valid_to"),
        "supplier_id": record.get("supplier_id"),
        "contract_id": record.get("contract_id"),
        "profile_version": record.get("version"),
        "catalogue_data_version": record.get("catalogue_data_version"),
    }


def _ng_throughput_today(coordinator: AlphaEmsCoordinator) -> float | None:
    """Today's DC throughput in kWh, or ``None`` when not measured.

    Unknown without a snapshot or when no minute of the local day was measured
    (every elapsed minute incomplete); a measured idle day stays 0.0.
    """
    snapshot = _insight(coordinator)
    net = None if snapshot is None else getattr(snapshot, "net_today", None)
    if net is None or net.throughput_dc_kwh is None:
        return None
    if no_measured_minute_today(snapshot):
        return None
    return round(net.throughput_dc_kwh, 3)


def _ng_nominal_kwh(coordinator: AlphaEmsCoordinator) -> float | None:
    """Nominal (rated) capacity; unlike usable energy it ignores SoC limits."""
    config = getattr(coordinator, "config", None)
    configured = getattr(config, "battery_capacity_kwh", None)
    if isinstance(configured, (int, float)) and configured > 0:
        return float(configured)
    plan = getattr(coordinator, "battery_plan", None)
    inputs = None if plan is None else getattr(plan, "inputs", None)
    return None if inputs is None else getattr(inputs, "capacity_kwh", None)


def _ng_equivalent_cycles_today(coordinator: AlphaEmsCoordinator) -> float | None:
    """Today's equivalent full cycles, or ``None`` without throughput or capacity."""
    cycles = equivalent_cycles(
        _ng_throughput_today(coordinator), _ng_nominal_kwh(coordinator)
    )
    return None if cycles is None else round(cycles, 3)


def _ng_cycles_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """State the divisor: cycles are a proxy, not a battery-health measure."""
    return {"nominal_capacity_kwh": _ng_nominal_kwh(coordinator)}


def _ng_cycles_reason_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The divisor plus the reason attributes of the cycles sensor."""
    return _with_value_reason(
        coordinator,
        SENSOR_NG_EQUIVALENT_CYCLES_TODAY,
        _ng_cycles_attributes(coordinator),
        _ng_equivalent_cycles_today,
    )


def _battery_throughput_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Cycles and the divisor behind them, as a proxy and not a health measure."""
    attrs = {
        "equivalent_cycles": _ng_equivalent_cycles_today(coordinator),
        **_ng_cycles_attributes(coordinator),
    }
    snapshot = _insight(coordinator)
    net = None if snapshot is None else getattr(snapshot, "net_today", None)
    estimated = getattr(net, "estimated_quarters", None)
    if isinstance(estimated, int) and estimated > 0:
        attrs["estimated_quarters"] = estimated
    return _with_value_reason(
        coordinator, SENSOR_BATTERY_THROUGHPUT, attrs, _ng_throughput_today
    )


def _ng_last_reset(
    monthly: bool | str,
) -> Callable[[AlphaEmsCoordinator], datetime | None]:
    """Local midnight of today, Monday, the first of the month or of the year.

    ``monthly`` is a bool (month or day) or ``"week"`` / ``"year"``.

    Read from the insight snapshot, where it is set in the same cycle as the
    value; never derived from the clock at read time.
    """
    if isinstance(monthly, str):
        field = f"net_{monthly}_reset"
    else:
        field = "net_month_reset" if monthly else "net_today_reset"

    def last_reset(coordinator: AlphaEmsCoordinator) -> datetime | None:
        snapshot = _insight(coordinator)
        return None if snapshot is None else getattr(snapshot, field, None)

    return last_reset


def _round(value: float | None, digits: int = 2) -> float | None:
    """Round a forecast, preserving ``None``."""
    return None if value is None else round(value, digits)


def _today_split(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Today's whole-day load split into base, EV and other components (kWh).

    The measured part comes from the household load provider (EV included, the
    house meter contains it); the LP remainder is added on top and never lowers
    the state, so it cannot drop below the measured total. Base, EV and the
    components sum to ``total``. ``None`` without an LP view.
    """
    day = _expectation_day(coordinator, 0)
    if day is None:
        return None
    load = household_load_today(coordinator)
    measured = max(0.0, load.total_kwh or 0.0)
    remainder = max(0.0, day.total_kwh)
    lp_ev = max(0.0, day.components_kwh.get("ev", 0.0))
    ev = max(0.0, load.ev_kwh or 0.0) + min(lp_ev, remainder)
    components = {k: max(0.0, v) for k, v in day.components_kwh.items() if k != "ev"}
    total = measured + remainder
    # Base is what is left, so the shares always add up to the state.
    return {
        "total": total,
        "measured": measured,
        "remainder": remainder,
        "base": total - ev - sum(components.values()),
        "ev": ev,
        "components": components,
    }


def _today_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return today's expected total household consumption, EV included.

    The LP expectation is the source once a plan exists: measured total so far
    (provider) plus the plan remainder. The legacy forecast only answers while
    there is no plan: measured so far (EV included) plus the forecast remainder,
    the same definition as the plan path.
    """
    split = _today_split(coordinator)
    if split is not None:
        return _round(split["total"])
    fallback = _fallback_split(coordinator, 0)
    return None if fallback is None else _round(fallback["total"])


def _fallback_split(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> dict[str, Any] | None:
    """Two-track fallback of one day without a plan: base track plus EV track.

    Today is the measured total so far (EV included) plus the base remainder
    plus the EV remainder; tomorrow is the learned base forecast plus the EV
    expectation (zero without a plan or a reliable pattern). ``None`` while the
    base track is not publishable.
    """
    ev_expected = _ev_expectation(coordinator, day_offset)
    if day_offset == 0:
        forecast = coordinator.today_forecast
        baseline = (coordinator.data or {}).get("today_baseline")
        if forecast is None or baseline is None or not baseline.available:
            return None
        load = household_load_today(coordinator)
        measured = max(0.0, load.total_kwh or 0.0)
        measured_ev = max(0.0, load.ev_kwh or 0.0)
        base_remainder = max(0.0, forecast.forecast_remaining_kwh)
        ev_kwh = max(0.0, ev_expected.kwh)
        # A plan covers only the rest of today; a pattern covers the whole day,
        # of which the measured EV is already part.
        ev_remainder = (
            ev_kwh if ev_expected.source == "plan" else max(0.0, ev_kwh - measured_ev)
        )
        return {
            "total": measured + base_remainder + ev_remainder,
            "measured": measured,
            "ev": measured_ev + ev_remainder,
            "base": measured - measured_ev + base_remainder,
        }
    forecast = coordinator.tomorrow_forecast
    if forecast is None or not forecast.available:
        return None
    ev = max(0.0, ev_expected.kwh)
    return {
        "total": forecast.total_kwh + ev,
        "measured": 0.0,
        "ev": ev,
        "base": forecast.total_kwh,
    }


def _expectation_day(coordinator: AlphaEmsCoordinator, day_offset: int) -> Any:
    """Return the central expectation of today (0) or tomorrow (1), else None."""
    view = coordinator.display_plan_view()
    expectation = None if view is None else view.expectation
    if expectation is None:
        return None
    return expectation.today if day_offset == 0 else expectation.tomorrow


@dataclass(frozen=True)
class _ForecastDay:
    """A forecast-only day: load and PV forecasts, no plan, no cost."""

    base_kwh: float
    total_kwh: float
    pv_kwh: float
    net_import_kwh: float
    components_kwh: dict[str, float]
    cost_eur: float | None = None


def _forecast_only_day(coordinator: AlphaEmsCoordinator, day_offset: int) -> Any:
    """Expectation of a day from the load and PV forecasts alone, else None.

    Independent of the plan and of tariff confirmation. Today covers the part
    still to come (as the plan expectation does), tomorrow the whole day. No
    battery contribution and no cost are claimed.
    """
    data = coordinator.data or {}
    if day_offset == 0:
        load = coordinator.today_forecast
        base = None if load is None else load.forecast_remaining_kwh
        pv = data.get("pv_today")
        start = data.get("elapsed_intervals")
    else:
        load = coordinator.tomorrow_forecast
        base = load.total_kwh if load is not None and load.available else None
        pv = data.get("pv_tomorrow")
        start = 0
    if base is None:
        return None
    pv_kwh = 0.0
    if pv is not None and getattr(pv, "available", False):
        first = start if isinstance(start, int) and start > 0 else 0
        pv_kwh = sum(v for v in pv.intervals[first:] if v is not None)
    base = max(0.0, base)
    return _ForecastDay(base, base, pv_kwh, base - pv_kwh, {})


def _expectation_day_or_forecast(coordinator: AlphaEmsCoordinator, day_offset: int):
    """The plan expectation of a day, else the forecast-only day."""
    day = _expectation_day(coordinator, day_offset)
    if day is not None:
        return day
    return _forecast_only_day(coordinator, day_offset)


#: The names a house-load scope is built from: the keys of ``components_kwh`` plus
#: ``base``. Heating and cooling only ever appears as ``airco``.
_LOAD_SCOPE_NAMES = ("base", "ev", "boiler", "airco", "other")


def _scope_attributes(
    covers: str, includes: list[str], flexible_kwh: float
) -> dict[str, Any]:
    """The self-describing scope shared by the three house-load sensors."""
    return {
        "covers": covers,
        "includes": includes,
        "excludes": [n for n in _LOAD_SCOPE_NAMES if n not in includes],
        "flexible_kwh": _round(flexible_kwh),
    }


def _day_residual_kwh(day: Any) -> float:
    """Sum of the load-flow residual of a plan day (0.0 without one)."""
    flow = getattr(day, "flow", None)
    residual = getattr(flow, "residual", ())
    return sum(r for r in residual if r is not None)


def _legacy_source_attributes(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> dict[str, Any]:
    """Source and shares of the legacy fallback, when its state is available.

    Both days are base plus EV (see :func:`_fallback_split`), so both include
    the EV.
    """
    attrs: dict[str, Any] = {"source": "legacy_forecast"}
    split = _fallback_split(coordinator, day_offset)
    if split is None:
        return attrs
    attrs.update(
        _scope_attributes(
            "plan_remaining_today" if day_offset == 0 else "whole_day",
            ["base", "ev"],
            split["ev"],
        ),
        residual_kwh=0.0,
        base_kwh=_round(split["base"]),
        ev_kwh=_round(split["ev"]),
        components={},
        measured_so_far_kwh=_round(split["measured"]),
    )
    return attrs


def _source_attributes(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> dict[str, Any]:
    """Say where the state comes from and which loads it includes.

    ``base_load_kwh`` and ``components_kwh`` cover the plan only: for today that
    is the remaining part of the day, for tomorrow the whole day. ``base_kwh``,
    ``ev_kwh`` and ``components`` are shares of the state itself (for today:
    measured so far + plan remaining) and add up to it.
    """
    day = _expectation_day(coordinator, day_offset)
    if day is None:
        return _legacy_source_attributes(coordinator, day_offset)
    attrs: dict[str, Any] = {
        "source": "lp",
        "includes": ["base", *sorted(day.components_kwh)],
        "base_load_kwh": _round(day.base_kwh),
        "components_kwh": {k: _round(v) for k, v in day.components_kwh.items()},
    }
    if day_offset == 0:
        split = _today_split(coordinator)
        assert split is not None
        if split["ev"] > 0 and "ev" not in attrs["includes"]:
            # The measured total contains the EV, so the scope says so.
            attrs["includes"] = sorted([*attrs["includes"], "ev"])
        attrs["measured_ev_so_far_kwh"] = _round(
            max(0.0, household_load_today(coordinator).ev_kwh or 0.0)
        )
        attrs["plan_remaining_kwh"] = _round(day.total_kwh)
        attrs["state_actual_so_far_kwh"] = _round(split["measured"])
        attrs["base_kwh"] = _round(split["base"])
        attrs["ev_kwh"] = _round(split["ev"])
        attrs["components"] = {k: _round(v) for k, v in split["components"].items()}
        residual = _day_residual_kwh(day)
        # The state is base + flexible + residual: the residual is not base.
        attrs["base_kwh"] = _round(split["base"] - residual)
        flexible = split["ev"] + sum(split["components"].values())
    else:
        residual = _day_residual_kwh(day)
        flexible = sum(day.components_kwh.values())
        attrs["base_kwh"] = attrs["base_load_kwh"]
        attrs["ev_kwh"] = _round(day.components_kwh.get("ev", 0.0))
        attrs["components"] = {
            k: _round(v) for k, v in day.components_kwh.items() if k != "ev"
        }
    attrs.update(
        _scope_attributes(
            "plan_remaining_today" if day_offset == 0 else "whole_day",
            attrs["includes"],
            flexible,
        ),
        residual_kwh=_round(residual),
    )
    return attrs


def _lp_load_attributes(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> dict[str, Any]:
    """Return the LP house-load series of one local day, empty without an LP view.

    The state comes from the central expectation (``_today_value``); these ``lp_``
    attributes are kept for one release and carry the load the LP planned on
    (#542). The day is a local date, so a DST day yields 92 or 100 quarters, and
    today starts at the plan anchor.
    """
    view = coordinator.lp_plan_view()
    if view is None:
        return {}
    day = dt_util.now().date() + timedelta(days=day_offset)
    step = timedelta(hours=view.step_h)
    energy = [
        kwh
        for k, kwh in enumerate(view.load_kwh)
        if dt_util.as_local(view.anchor + step * k).date() == day
    ]
    return {
        "lp_house_load_kw": [round(kwh / view.step_h, 3) for kwh in energy],
        "lp_house_load_total_kwh": round(sum(energy), 3),
        **_plan_meta(coordinator),
    }


def _today_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the small attribute set for today's forecast."""
    forecast = coordinator.today_forecast
    baseline = (coordinator.data or {}).get("today_baseline")
    confidence = coordinator.confidence
    source = _source_attributes(coordinator, 0)
    if forecast is None or baseline is None:
        if source["source"] != "lp":
            return {}
        # No baseline to publish, but the plan still has a whole-day total: the
        # attribute follows the state.
        return {
            "forecast_total_kwh": _today_value(coordinator),
            "baseline_forecast_total_kwh": None,
            "adapted_forecast_total_kwh": None,
            "unadapted_baseline_total_kwh": None,
            **source,
        }
    data = coordinator.data or {}
    # The same gate the state uses. Without it an unavailable forecast still
    # published `forecast_total_kwh: 0.0`, so a template reading the attribute
    # got a plausible-looking zero-kWh prediction instead of nothing -- the
    # "learned nothing must never read as zero" failure the storage layer goes to
    # such lengths to avoid, reintroduced one layer up.
    predicted = baseline.available
    return {
        # Baseline: measured household load minus any configured flexible load.
        "actual_so_far_kwh": _round(forecast.actual_so_far_kwh),
        "forecast_remaining_kwh": (
            _round(forecast.forecast_remaining_kwh) if predicted else None
        ),
        # Same basis as the state: whole-day house load as the planner uses it
        # (measured so far plus the plan remainder, EV included).
        "forecast_total_kwh": _today_value(coordinator),
        # Whole-day total of the learned forecast after today's adaptation
        # (measured so far plus the adapted remainder), EV excluded.
        "adapted_forecast_total_kwh": (
            _round(forecast.forecast_total_kwh) if predicted else None
        ),
        # Deprecated alias of `adapted_forecast_total_kwh`, kept so dashboards
        # keep working. Despite its name it is the ADAPTED total, not the
        # unadapted baseline.
        "baseline_forecast_total_kwh": (
            _round(forecast.forecast_total_kwh) if predicted else None
        ),
        # The truly unadapted whole-day baseline (`baseline_total_kwh` in the
        # plan diagnostics), EV excluded.
        "unadapted_baseline_total_kwh": (
            _round(baseline.total_kwh) if predicted else None
        ),
        # Measured ground truth, shown alongside so the two never get confused.
        "measured_so_far_kwh": _round(data.get("measured_so_far_kwh")),
        "flexible_load_so_far_kwh": (
            _round(data.get("ev_so_far_kwh")) if coordinator.ev_configured else None
        ),
        "model_days": baseline.source_days,
        "confidence_percent": (
            None if confidence is None else round(confidence.percent, 1)
        ),
        "adaptation_applied": forecast.adapted if predicted else False,
        "adaptation_ratio": round(forecast.adaptation_ratio, 3),
        "day_type": baseline.day_type,
        "intervals_today": baseline.interval_count,
        **source,
        **_lp_load_attributes(coordinator, 0),
    }


def _tomorrow_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return tomorrow's expected total household consumption, EV included."""
    day = _expectation_day(coordinator, 1)
    if day is not None:
        return _round(day.total_kwh)
    fallback = _fallback_split(coordinator, 1)
    return None if fallback is None else _round(fallback["total"])


def _tomorrow_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the small attribute set for tomorrow's forecast."""
    forecast = coordinator.tomorrow_forecast
    confidence = coordinator.confidence
    source = _source_attributes(coordinator, 1)
    if forecast is None:
        if source["source"] != "lp":
            return {}
        return {
            "forecast_total_kwh": _tomorrow_value(coordinator),
            "baseline_forecast_total_kwh": None,
            **source,
        }
    # The same gate today's attributes use. Without it a withheld forecast still
    # published the look-back windows and a day-type decision, so a
    # template reading the attributes saw a fully described model behind a
    # sensor reading `unknown` -- the two entities disagreeing about the same
    # question in opposite directions.
    predicted = forecast.available
    return {
        # Same basis as the state: whole-day house load as the planner uses it.
        "forecast_total_kwh": _tomorrow_value(coordinator),
        # The learned baseline alone, EV excluded and unadapted.
        "baseline_forecast_total_kwh": (
            _round(forecast.total_kwh) if predicted else None
        ),
        "model_days": forecast.source_days,
        "day_type": forecast.day_type,
        "day_type_pooled": forecast.day_type_pooled if predicted else None,
        "windows_used_days": list(forecast.windows_used) if predicted else [],
        # 92 / 96 / 100 depending on the target day's daylight-saving shape.
        "intervals_tomorrow": forecast.interval_count,
        "confidence_percent": (
            None if confidence is None else round(confidence.percent, 1)
        ),
        **source,
        **_lp_load_attributes(coordinator, 1),
    }


# -- Phase 3: the battery decision -------------------------------------------


#: Repeated on all three battery sensors, because the single most likely
#: misreading of any of them is that something acts on it.
def _plan(coordinator: AlphaEmsCoordinator) -> BatteryPlan | None:
    """Return this refresh's battery plan, or ``None``."""
    return (coordinator.data or {}).get("battery_plan")


def _campaign_starts_today_value(coordinator: AlphaEmsCoordinator) -> int:
    """Return how many charge campaigns started today, so pulsing is visible."""
    return coordinator.campaign_starts_today()


def _battery_flow_register_block(coordinator: Any) -> dict[str, Any]:
    """Delegate to the diagnostics register block.

    A module-level name so a test can patch it; imported lazily because
    ``diagnostics`` imports this module at load time.
    """
    from .diagnostics import _battery_flow_register_block as block

    return block(coordinator)


def _charge_split_today(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Today's register day entry run through ``split_day``, or ``None``.

    Rollover exception to the "never zero" rule (yesterday-only): when the block
    was read, holds no entry for today and its newest entry is exactly
    yesterday's, or today's entry has no recorded quarter yet, the figure is a
    true 0 kWh until the first quarter of the day lands. An older newest entry
    (a stalled writer), an unparseable date, a failing block or an empty
    register stay ``None`` so a broken writer is not hidden behind a 0.
    """
    try:
        days = _battery_flow_register_block(coordinator).get("days")
    except Exception:  # a sensor value must never raise
        return None
    if not isinstance(days, list) or not days:
        return None
    now_date = dt_util.now().date()
    today = now_date.isoformat()
    entry = next(
        (d for d in days if isinstance(d, Mapping) and d.get("date") == today), None
    )
    if entry is not None:
        split = split_day(entry)
        if split["quarters_recorded"] == 0:
            split["grid_kwh"] = split["pv_kwh"] = 0.0
        return split
    yesterday = (now_date - timedelta(days=1)).isoformat()
    parsed = []
    for d in days:
        raw = d.get("date") if isinstance(d, Mapping) else None
        try:
            parsed.append(date.fromisoformat(raw).isoformat())
        except (TypeError, ValueError):
            continue
    if not parsed or max(parsed) != yesterday:
        return None
    return {
        "grid_kwh": 0.0,
        "pv_kwh": 0.0,
        "quarters_recorded": 0,
        "quarters_expected": None,
        "coverage_ratio": None,
        "label": "estimated",
    }


def _battery_grid_charged_today(coordinator: AlphaEmsCoordinator) -> float | None:
    """Today's grid-charged battery energy in kWh, ``None`` when unknown."""
    split = _charge_split_today(coordinator)
    value = None if split is None else split["grid_kwh"]
    return None if value is None else round(value, 3)


def _battery_pv_charged_today(coordinator: AlphaEmsCoordinator) -> float | None:
    """Today's PV-charged battery energy in kWh, ``None`` when unknown."""
    split = _charge_split_today(coordinator)
    value = None if split is None else split["pv_kwh"]
    return None if value is None else round(value, 3)


def _charge_split_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Label the figure as an estimate and state how many quarters back it."""
    split = _charge_split_today(coordinator)
    return {
        "label": "estimated",
        "coverage_ratio": None if split is None else split["coverage_ratio"],
        "quarters_recorded": None if split is None else split["quarters_recorded"],
        "quarters_expected": None if split is None else split["quarters_expected"],
    }


def _battery_owner_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """Return who controls the battery, or ``None`` for an unknown owner state."""
    state = getattr(getattr(coordinator, "battery_owner", None), "state", None)
    return state if state in BATTERY_OWNER_OPTIONS else None


def _battery_owner_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the active external sources and, while manual, when it expires.

    ``manual_until`` is on the owner's monotonic timeline, so it is converted to
    wall time through the loop clock; the two reads may drift by a few
    microseconds, which is fine for display.
    """
    owner = getattr(coordinator, "battery_owner", None)
    if owner is None:
        return {}
    attributes: dict[str, Any] = {"sources": sorted(owner.sources)}
    manual_until = owner.manual_until
    if owner.state == BATTERY_OWNER_MANUAL and manual_until is not None:
        remaining = manual_until - coordinator.hass.loop.time()
        attributes["takeover_expires_at"] = (
            dt_util.utcnow() + timedelta(seconds=remaining)
        ).isoformat()
    return attributes


def _display_quarter_decision(
    coordinator: AlphaEmsCoordinator,
) -> QuarterDecision | None:
    """The quarter decision as shown: a not-executed hold reads self_consume."""
    found = getattr(coordinator, "display_quarter_decision", None)
    found = found() if callable(found) else None
    return (
        found if isinstance(found, QuarterDecision) else _quarter_decision(coordinator)
    )


def _quarter_decision(coordinator: AlphaEmsCoordinator) -> QuarterDecision | None:
    """Return the frozen decision of the current quarter, else ``None``."""
    found = getattr(coordinator, "current_quarter_decision", None)
    found = found() if callable(found) else None
    return found if isinstance(found, QuarterDecision) else None


def _reserve_readback_pct(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the fresh inverter reserve read-back, else ``None`` (display only).

    Uses the writer's freshness check like ``_effective_hold``: a stale read-back
    gives ``None`` and never falls back to the last written level or a target.
    """
    writer = getattr(coordinator, "backup_reserve", None)
    readback = getattr(writer, "fresh_readback_pct", None)
    value = readback() if callable(readback) else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return None if value != value else float(value)


def _effective_hold(
    coordinator: AlphaEmsCoordinator, decision: QuarterDecision
) -> str | None:
    """Return ``charge_tail_running`` or ``hold_by_reserve`` (display only)."""
    writer = getattr(coordinator, "backup_reserve", None)
    readback = getattr(writer, "fresh_readback_pct", None)
    read_soc = getattr(coordinator, "read_soc_percent", None)
    read_charge = getattr(coordinator, "read_battery_charge_kw", None)
    return effective_hold_label(
        decision.hold_reason,
        readback() if callable(readback) else None,
        read_soc() if callable(read_soc) else None,
        battery_charge_kw=read_charge() if callable(read_charge) else None,
    )


def _planned_power_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the frozen decision's battery power for the current quarter in kW.

    Positive for charging, negative for discharging: the sign convention is the
    plan's own and is unrelated to the configured ``battery_power_sign``. ``None``
    (``unknown``) when there is no decision. While an execution target is active
    and has a power, that signed target power instead (display only).
    """
    target = _active_target(coordinator)
    if target is not None and target["power_kw"] is not None:
        return target["power_kw"]
    decision = _quarter_decision(coordinator)
    if decision is None:
        return None
    return _round(signed_power_kw(decision), BATTERY_KW_PRECISION)


def _decision_display(
    coordinator: AlphaEmsCoordinator, decision: Any
) -> dict[str, object]:
    """Return the decision view plus the floor its ``below_reserve`` compares.

    Display only: names the rounded write floor (what the inverter stops at),
    never ``effective_min_soc_percent``, so ``below_reserve`` at a SoC above
    the policy reserve is explained. Reason, action and power stay unchanged.
    """
    effective_hold = _effective_hold(coordinator, decision)
    view = decision_view(decision, effective_hold)
    if (
        effective_hold == "hold_by_reserve"
        and getattr(decision, "reason", None) == HOLD_NOT_EXECUTABLE
    ):
        # Display only: ``action`` and ``reason`` keep the frozen decision's values.
        view["display_action"] = "hold"
        view["display_reason"] = "hold_by_reserve"
    elif (
        effective_hold is None
        and getattr(decision, "reason", None) == HOLD_NOT_EXECUTABLE
        and _reserve_readback_pct(coordinator) is None
    ):
        # Stale or missing read-back: do not claim the reserve is below the charge.
        view["display_reason"] = "hold_readback_unconfirmed"
    _limits, floor_pct = _plan_limits_and_executed_floor(coordinator)
    if floor_pct is not None:
        view["floor_pct"] = floor_pct
        view["floor_basis"] = "rounded_write_floor"
    return view


def _executed_display_attributes(
    planned_action: object, view: dict[str, object] | None
) -> dict[str, object]:
    """Return the decision view plus display-only executed-versus-planned fields.

    ``executed_action`` is what the quarter decision really does (``display_action``
    when a hold by reserve is shown as hold). ``plan_differs`` lets the card show
    the planned action as a secondary line. ``action``, ``reason`` and
    ``benefit_eur`` of the explanation stay the plan's own.
    """
    if view is None:
        # No quarter decision: nothing is executed that the card could contrast.
        return {
            "executed_action": None,
            "executed_reason": None,
            "planned_action": planned_action,
            "plan_differs": False,
        }
    executed = view.get("display_action") or view.get("action")
    code = (
        view.get("display_reason")
        or view.get("effective_hold")
        or view.get("hold_reason")
    )
    return {
        "decision": view,
        "executed_action": executed,
        "executed_reason": code,
        "planned_action": planned_action,
        "plan_differs": bool(executed and executed != planned_action),
    }


def _admitted_power_kw(
    coordinator: AlphaEmsCoordinator, step_start: datetime
) -> float | None:
    """Return the admitted row's average power for ``step_start`` in kW.

    Execution follows the frozen admitted plan, which a later LP solve can differ
    from. A row's ``battery_kwh`` is an unsigned magnitude, so the sign comes from
    the plan's intent. ``None`` without an executable row for that very quarter.
    """
    data = getattr(coordinator, "data", None) or {}
    report = (data.get("control") or {}).get("execution") or {}
    admitted = report.get("admitted_plan") or {}
    sign = {
        EXECUTION_INTENT_GRID_CHARGE: 1.0,
        EXECUTION_INTENT_NET_EXPORT: -1.0,
    }.get(admitted.get("intent"))
    if sign is None:
        return None
    for row in admitted.get("rows") or ():
        start = dt_util.parse_datetime(str(row.get("start")))
        if start != step_start:
            continue
        end = dt_util.parse_datetime(str(row.get("end")))
        energy = row.get("battery_kwh")
        if row.get("executable") is not True or end is None or energy is None:
            return None
        hours = (end - start).total_seconds() / 3600.0
        if hours <= 0.0:
            return None
        # Adding zero turns an exported ``-0.0`` into ``0.0``.
        return _round(sign * energy / hours + 0.0, BATTERY_KW_PRECISION)
    return None


def _planned_power_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the decision's power facts, or only the conventions without one."""
    decision = _quarter_decision(coordinator)
    if decision is None:
        return {
            "basis": _PLANNED_POWER_BASIS,
            "sign_convention": _SIGN_CONVENTION,
            "plan_source": PLAN_SOURCE_LP,
        }
    attrs = _planned_power_lp_attributes(coordinator, decision)
    target = _active_target(coordinator)
    if target is not None:
        # Added only while a target is active; the LP row keys stay as they are.
        attrs["display_source"] = "execution_target"
        attrs["target_intent"] = target["intent"]
        attrs["target_power_kw"] = target["power_kw"]
    elif (
        attrs["admitted_power_kw"] is not None
        and attrs["admitted_power_kw"] != attrs["planned_power_kw"]
    ):
        attrs["display_source"] = "admitted_plan"
    return attrs


def _planned_power_lp_attributes(
    coordinator: AlphaEmsCoordinator, decision: QuarterDecision
) -> dict[str, Any]:
    return {
        "planned_power_kw": _round(signed_power_kw(decision), BATTERY_KW_PRECISION),
        "admitted_power_kw": _admitted_power_kw(coordinator, decision.start),
        "step_start": decision.start.isoformat(),
        "sign_convention": _SIGN_CONVENTION,
        **_plan_meta(coordinator),
        "estimated_self_consume_kw": _self_consume_power_kw(coordinator),
        "estimated_self_consume_basis": _SELF_CONSUME_POWER_BASIS,
        "decision": _decision_display(coordinator, decision),
        **_display_only_meta(coordinator),
    }


def _operational_floor(
    coordinator: AlphaEmsCoordinator, plan: Any
) -> tuple[float, str]:
    """Return ``(floor_percent, source)`` the inverter really stops at.

    The fresh reserve read-back when it is above the policy (rounded write)
    floor, else the policy floor. A read-back below the policy floor never
    lowers it and a stale read-back is never used (display only).
    """
    policy = float(plan.reserve.rounded_write_floor_percent)
    readback = _reserve_readback_pct(coordinator)
    if readback is not None and readback > policy:
        return readback, "readback"
    return policy, "policy"


def _usable_above_floor_kwh(state: Any, floor_percent: float) -> float:
    """Return the AC energy above ``floor_percent``, never negative.

    Same derivation as ``BatteryState.deliverable_dischargeable_kwh`` with the
    floor given explicitly (never below the hard floor).
    """
    floor_energy = max(
        state.floor_energy_kwh, state.limits.energy_for_soc(floor_percent)
    )
    dc = max(0.0, state.energy_kwh - floor_energy)
    return dc * state.limits.discharge_efficiency


def _usable_energy_figures(
    coordinator: AlphaEmsCoordinator, plan: Any
) -> tuple[float | None, float | None, float, str]:
    """Return ``(usable_kwh, coverage_hours, floor_percent, source)``."""
    floor, source = _operational_floor(coordinator, plan)
    if source == "policy" or plan.state is None:
        return plan.usable_energy_kwh, plan.coverage_hours, floor, source
    usable = _usable_above_floor_kwh(plan.state, floor)
    return usable, plan.coverage_hours_for(usable), floor, source


def _usable_energy_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the AC energy available above the operational floor, in kWh.

    The operational floor is the fresh reserve read-back when above the rounded
    write floor, else the rounded write floor.

    Needs no forecast, so this survives a young installation where the forecast
    is still withheld -- which is why it is published and a projected state of
    charge is not.
    """
    plan = _plan(coordinator)
    if plan is None:
        return None
    usable, _hours, _floor, _source = _usable_energy_figures(coordinator, plan)
    return _round(usable, BATTERY_KWH_PRECISION)


def _usable_energy_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the derivation behind the usable figure."""
    plan = _plan(coordinator)
    if plan is None:
        return {"basis": _USABLE_ENERGY_BASIS}
    state = plan.state
    _usable, coverage, floor, source = _usable_energy_figures(coordinator, plan)
    return {
        "battery_soc_percent": (
            None if state is None else _round(state.soc_percent, BATTERY_SOC_PRECISION)
        ),
        "capacity_kwh": plan.inputs.capacity_kwh,
        "stored_energy_kwh": (
            None if state is None else _round(state.energy_kwh, BATTERY_KWH_PRECISION)
        ),
        "resolved_floor_percent": plan.reserve.write_floor_percent,
        # The level the state is measured above (ceil + 1 of the write floor).
        "rounded_write_floor_percent": plan.reserve.rounded_write_floor_percent,
        "policy_floor_percent": plan.reserve.rounded_write_floor_percent,
        # The level the state is really measured above: the fresh reserve
        # read-back when it is higher than the policy floor.
        "operational_floor_percent": floor,
        "operational_floor_source": source,
        "effective_min_soc_percent": plan.reserve.effective_min_soc_percent,
        "reserve_source": plan.reserve.source,
        # AC energy above the resolved floor before the ceil + 1 rounding step.
        "usable_above_resolved_floor_kwh": (
            None
            if state is None
            else _round(state.deliverable_energy_kwh, BATTERY_KWH_PRECISION)
        ),
        # ``None`` without a forecast rather than taking the entity with it.
        "coverage_hours": _round(coverage, 2),
        "basis": _USABLE_ENERGY_BASIS,
    }


def _active_target(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Return the target to display: the running one, or the one just stopped.

    While prepared or running the live target is remembered with the end of its
    quarter. After the stop (for example ``target_reached``) the remembered target
    stays until that ``window_end``, so the minutes left in the quarter do not fall
    back to a newer LP ``hold`` row. At and after the end the LP value takes over.
    Display only.
    """
    live = _live_target(coordinator)
    now = dt_util.utcnow()
    if live is not None:
        target, end = live
        coordinator._display_target_memory = (target, end)
        return target
    remembered = getattr(coordinator, "_display_target_memory", None)
    if remembered is not None:
        target, end = remembered
        if now < end:
            return target
        coordinator._display_target_memory = None
    return None


def _live_target(
    coordinator: AlphaEmsCoordinator,
) -> tuple[dict[str, Any], datetime] | None:
    """Return the active execution target ``{intent, power_kw}`` and quarter end.

    Active: execution state ``prepared`` or ``running`` and a ``grid_charge`` or
    ``net_export`` quarter intent. ``power_kw`` is signed in the plan's convention
    (charge positive, export negative): the admitted row of the quarter first,
    else the magnitude of ``power.applied_kw`` (the dispatch surface signs it the
    other way round, so only its magnitude is used) with the intent's sign, else
    ``None`` (the LP value stays). Display only.
    """
    report = ((getattr(coordinator, "data", None) or {}).get("control") or {}).get(
        "execution"
    )
    if not isinstance(report, dict):
        return None
    if report.get("state") not in (EXECUTION_STATE_PREPARED, EXECUTION_STATE_RUNNING):
        return None
    quarter = report.get("quarter") or {}
    intent = quarter.get("intent")
    if intent not in _LP_INTENT_ACTION:
        return None
    power: float | None = None
    start = dt_util.parse_datetime(str(quarter.get("quarter_start")))
    if start is None:
        decision = _quarter_decision(coordinator)
        start = None if decision is None else decision.start
    if start is not None:
        power = _admitted_power_kw(coordinator, start)
    if power is None:
        applied = (report.get("power") or {}).get("applied_kw")
        if (
            isinstance(applied, int | float)
            and not isinstance(applied, bool)
            and applied == applied
            and applied != 0.0
        ):
            sign = 1.0 if intent == EXECUTION_INTENT_GRID_CHARGE else -1.0
            power = _round(sign * abs(float(applied)), BATTERY_KW_PRECISION)
    end = dt_util.parse_datetime(str(quarter.get("quarter_end")))
    if end is None and start is not None:
        end = start + timedelta(minutes=15)
    if end is None:
        end = dt_util.utcnow()
    return {"intent": intent, "power_kw": power}, end


def _executing_view(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return what Stage B is acting on right now, or an empty mapping.

    **The layer that can answer the question, since beta.35.** Stage A cannot: its
    horizon head is ``elapsed + 1``, so the plan describes the *next* interval and
    structurally never the one in progress. beta.34 made ``Economic Action``
    present-tense on the plan, which moved the fault rather than fixing it -- on
    2026-08-29 a real owned 10 kW export was running and the entity read ``idle``,
    because no planned run happened to start at the head.

    What is executing is a Stage-B fact, and this reads it from the control report.

    **The open row is asked first, and the carried run last.** That order is the
    beta.29 authority model and getting it backwards is why a first draft of this
    still read ``idle`` through a live Sell: under quarter authority the carried
    run is ``None``, so ``execution.intent``, ``execution.target`` and
    ``execution.power`` are all ``None`` too, and every field this entity wants
    lives in the executing quarter and the admitted schedule instead. Those are
    the surfaces that describe what is running; the run block describes what Stage
    A is carrying, which is a different question and was empty at the exact moment
    the answer mattered.
    """
    control = (coordinator.data or {}).get("control") or {}
    report = control.get("execution") or {}
    if not report:
        return {}
    quarter = report.get("quarter") or {}
    admitted = report.get("admitted_plan") or {}
    target = report.get("target") or {}
    # Only the open quarter decides the intent: an admitted-plan or report
    # intent can be a stale ``grid_charge`` from an earlier round.
    intent = quarter.get("intent")
    if not isinstance(intent, str) or not intent:
        return {}
    ownership = report.get("ownership") or {}
    progress = report.get("progress") or {}
    campaign = report.get("open_campaign") or {}
    carried = (report.get("carried") or {}).get("run") or {}
    controller = report.get("controller") or {}
    export = intent == EXECUTION_INTENT_NET_EXPORT
    planned = campaign.get("frozen_target_kwh") if isinstance(campaign, dict) else None
    if planned is None:
        planned = (
            target.get("grid_target_kwh")
            if export
            else target.get("battery_target_kwh")
        )
    if planned is None:
        planned = (
            quarter.get("grid_target_this_quarter_kwh")
            if export
            else quarter.get("battery_target_this_quarter_kwh")
        )
    return {
        "intent": intent,
        "purpose": (
            report.get("purpose") or admitted.get("purpose") or target.get("purpose")
        ),
        "owned": ownership.get("state") == OWNERSHIP_OWNED,
        "mode": control.get("mode"),
        "state": report.get("state"),
        "campaign_id": (
            campaign.get("campaign_id") if isinstance(campaign, dict) else None
        ),
        "run_id": (
            carried.get("run_id") or admitted.get("run_id") or report.get("plan_id")
        ),
        "planned_kwh": planned,
        "realised_kwh": progress.get("objective_realized_kwh"),
        "power_kw": (
            (report.get("power") or {}).get("applied_kw")
            or controller.get("applied_setpoint_kw")
        ),
        "started_at": (
            campaign.get("started_at") if isinstance(campaign, dict) else None
        ),
    }


def _executing_action(view: dict[str, Any]) -> str:
    """Return the economic word for what is executing, or ``idle``.

    **``mixed_buy`` reaches the entity the same way, since beta.39.** A charge
    campaign with a compulsory *and* a discretionary component read as
    the safety-purchase label here, so the 7.22 discretionary kilowatt-hours of the live
    8.06 kWh campaign were presented to the user as compelled survival energy.
    Relayed rather than re-derived: the split is the solve's own attribution and
    this reads the word it produced.
    """
    if not view:
        return ECONOMIC_ACTION_IDLE
    purpose = view.get("purpose")
    if purpose == ECONOMIC_ACTION_MIXED_BUY:
        return purpose
    intent = view.get("intent")
    if intent == EXECUTION_INTENT_GRID_CHARGE:
        return ECONOMIC_ACTION_CHARGE
    if intent == EXECUTION_INTENT_NET_EXPORT:
        return ECONOMIC_ACTION_EXPORT
    # ``serve_load`` and everything else: natural inverter self-consumption is not
    # an economic execution, and never was.
    return ECONOMIC_ACTION_IDLE


#: ``RowSpec.action`` of the current LP step -> economic word (#534). Not the
#: intent mapping ``next_planned_action`` uses (``_LP_INTENT_ACTION``).
_LP_ROW_ACTION_TO_ECONOMIC = {
    ACTION_CHARGE: ECONOMIC_ACTION_CHARGE,
    ACTION_DISCHARGE: ECONOMIC_ACTION_DISCHARGE,
    ACTION_EXPORT: ECONOMIC_ACTION_EXPORT,
    ACTION_CURTAIL: ECONOMIC_ACTION_CURTAIL,
    ACTION_HOLD: ECONOMIC_ACTION_IDLE,
    ACTION_SELF_CONSUME: ECONOMIC_ACTION_IDLE,
}


def _lp_current_index(view: Any) -> int | None:
    """Index of the LP step that contains now (clamped to the horizon), or None."""
    steps = () if view is None else tuple(getattr(view.plan, "steps", ()) or ())
    if view is None or not steps or view.step_h <= 0:
        return None
    elapsed_h = (dt_util.utcnow() - view.anchor).total_seconds() / 3600.0
    return min(max(math.floor(elapsed_h / view.step_h), 0), len(steps) - 1)


def _plan_limits_and_executed_floor(
    coordinator: AlphaEmsCoordinator,
) -> tuple[Any, float | None]:
    """Return ``(state.limits, rounded_write_floor_percent)`` of the plan.

    Display only. Reads the rounded write floor (what the inverter really stops
    at), never ``effective_min_soc_percent``. Without a plan: ``(None, None)``.
    """
    plan = getattr(coordinator, "battery_plan", None)
    if plan is None:
        return None, None
    limits = getattr(getattr(plan, "state", None), "limits", None)
    reserve = getattr(plan, "reserve", None)
    if limits is None or reserve is None:
        return limits, None
    return limits, float(reserve.rounded_write_floor_percent)


def _finite_pct(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _realised_reserve_percent(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the reserve the inverter really holds (display only), or None.

    The read-back, falling back to the last written level; without either the
    desired ``target_pct``. Never ``effective_min_soc_percent``.
    """
    reserve = getattr(coordinator, "backup_reserve", None)
    readback = _finite_pct(getattr(reserve, "readback_pct", None))
    if readback is not None:
        return readback
    real = getattr(reserve, "_real", None)
    written = _finite_pct(getattr(real, "last_level", None))
    if written is not None:
        return written
    return _finite_pct(getattr(reserve, "target_pct", None))


def _financial_cap_active(coordinator: AlphaEmsCoordinator) -> bool:
    """True when the desired reserve is above the realised one and no raise is left."""
    reserve = getattr(coordinator, "backup_reserve", None)
    target = _finite_pct(getattr(reserve, "target_pct", None))
    realised = _realised_reserve_percent(coordinator)
    if target is None or realised is None or target <= realised:
        return False
    return getattr(reserve, "financial_hold_available", True) is False


def _self_consume_power_kw(coordinator: AlphaEmsCoordinator) -> float | None:
    """Planned (negative) discharge kW of a self_consume current quarter, else None.

    Display only: feeds the ``estimated_self_consume_kw`` attribute, never the
    sensor state. ``signed_power_kw`` stays 0 for self_consume because that value
    feeds execution; the LP series row keeps the modelled discharge power.
    """
    view = coordinator.display_plan_view()
    k = _lp_current_index(view)
    if k is None:
        return None
    rows = _lp_series(coordinator, view)
    if k >= len(rows) or rows[k]["action"] != ACTION_SELF_CONSUME:
        return None
    return _round(rows[k]["battery_kw"], BATTERY_KW_PRECISION)


def _ng_next_action_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """``planned_battery_kw`` (self_consume row, negative) and ``held_at_reserve``."""
    marker = _recovery_marker(coordinator)
    recovery = {
        "recovery": marker is not None,
        "recovery_reason": marker,
        "readback_age_s": _readback_age_s(coordinator),
    }
    if not callable(getattr(coordinator, "display_plan_view", None)):
        return {"planned_battery_kw": None, "held_at_reserve": False, **recovery}
    held = _ng_next_action_held(coordinator)
    return {
        "planned_battery_kw": None if held else _self_consume_power_kw(coordinator),
        "held_at_reserve": _held_at_reserve(coordinator),
        **recovery,
        **_lp_row_attributes(coordinator),
    }


def _readback_age_s(coordinator: AlphaEmsCoordinator) -> float | None:
    """Age of the managed reserve's last read-back in seconds, None when unknown."""
    snapshot = getattr(getattr(coordinator, "backup_reserve", None), "snapshot", None)
    if not callable(snapshot):
        return None
    try:
        age = snapshot().get("readback_age_s")
    except Exception:
        return None
    return age if isinstance(age, (int, float)) else None


def _ng_next_action_held(coordinator: AlphaEmsCoordinator) -> bool:
    """True when ``_ng_next_action_value`` replaced a discharge by ``hold``."""
    if _lp_not_steering(coordinator):
        return False
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    if row is None:
        return False
    modelled = _modelled_display_action(coordinator)
    effective = modelled if modelled is not None else advice_action(row.action)
    return _held_overrides(coordinator, effective)


def _lp_current_row(coordinator: AlphaEmsCoordinator, view: Any) -> Any:
    """The translated, smoothed row of ``view`` for the quarter that contains now.

    ``None`` without a view, steps or a positive step length. Before the anchor
    the first row, past the horizon the last one.
    """
    k = _lp_current_index(view)
    if k is None:
        return None
    config = getattr(coordinator, "config", None)
    rows = plan_to_quarter_rows(
        view.plan,
        view.anchor,
        bool(getattr(config, "allow_grid_charging", True)),
        dwell_run_shift=bool(getattr(config, "dwell_run_shift", False)),
    )
    return rows[k]


def _display_row_action(row: Any) -> str:
    """The row action as shown: non-steerable PV charge reads ``hold`` (PV surplus).

    Display only. The row itself (``action``, ``not_executable``) is never
    changed: execution still reads the stored row.
    """
    if row.action == ACTION_CHARGE and (
        getattr(row, "not_executable", None) == PV_CHARGE_NOT_STEERABLE
    ):
        return ACTION_HOLD
    return row.action


_PV_CHARGE_TEXT_EN = (
    "Now: the battery absorbs the PV surplus. The plan does not steer this "
    "charge and buys nothing from the grid. Alternative: hold."
)
_PV_CHARGE_TEXT_NL = (
    "Nu: de batterij neemt het PV-overschot op. Het plan stuurt deze lading "
    "niet en koopt niets van het net. Alternatief: vasthouden."
)


def _pv_charge_not_steerable_now(coordinator: AlphaEmsCoordinator) -> bool:
    """True when the current LP row is charge shown as hold (display only)."""
    lp_view = getattr(coordinator, "lp_plan_view", None)
    row = _lp_current_row(coordinator, lp_view() if callable(lp_view) else None)
    return (
        row is not None
        and row.action == ACTION_CHARGE
        and _display_row_action(row) == ACTION_HOLD
    )


def _lp_current_row_action(coordinator: AlphaEmsCoordinator) -> str:
    """Return the economic word for the LP step that contains now, or ``idle``."""
    row = _lp_current_row(coordinator, coordinator.lp_plan_view())
    if row is None:
        return ECONOMIC_ACTION_IDLE
    if row.action == ACTION_EXPORT and not (
        row.grid_export_caused_kwh >= max(row.battery_kwh, MIN_DELIVERY_KWH)
    ):
        # Export below the discharge: part of the battery energy served the house
        # load, so the quarter is not a sale (``export``) but the battery is still
        # discharging, so it reads ``discharge`` (like ``next_action``), not
        # ``idle``. Export at least the discharge stays ``export``; the row
        # energies cannot tell PV surplus from battery energy, so only a discharge
        # above MIN_DELIVERY_KWH counts; otherwise (PV-only export) ``idle``.
        if row.battery_kwh > MIN_DELIVERY_KWH:
            return ECONOMIC_ACTION_DISCHARGE
        return ECONOMIC_ACTION_IDLE
    return _LP_ROW_ACTION_TO_ECONOMIC.get(
        _display_row_action(row), ECONOMIC_ACTION_IDLE
    )


def _lp_current_row_flows_kw(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Grid export and battery discharge (kW) of the current LP row, shown apart."""
    row = _lp_current_row(coordinator, coordinator.lp_plan_view())
    if row is None:
        return {"grid_export_kw": None, "battery_discharge_kw": None}
    discharging = row.action == ACTION_EXPORT
    return {
        "grid_export_kw": _round(row.grid_export_caused_kwh / STEP_H, 3),
        "battery_discharge_kw": _round(
            row.battery_kwh / STEP_H if discharging else 0.0, 3
        ),
    }


def _economic_action_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """Return what Alpha EMS is economically executing **now**.

    **beta.35 moved this off the plan and onto the execution surface, because the
    plan cannot see the present.** The horizon head is ``elapsed + 1``; the quarter
    in progress is behind it by construction. beta.34's ``current_run`` therefore
    reported a run that *starts* at the head -- which has not started, it begins in
    up to fifteen minutes -- and reported ``idle`` for a sale that was physically
    exporting 8.7 kW at that very moment.

    In **Live** this is what the inverter is doing under an owned dispatch. In
    **Shadow** it is the intent Stage B is acting on and would have sent, published
    with ``owned: false`` and ``mode: shadow`` beside it: Shadow exists to be
    watched, and an entity that reads ``idle`` all day cannot be watched. In
    **Off**, nothing is admitted, so ``idle``.

    ``unknown`` only when no plan could be built at all -- "nothing is happening"
    and "nothing could be worked out" are different answers.
    """
    if coordinator.lp_plan_view() is not None:
        # Under the LP the DP outcome is not consulted (#534): the execution
        # view first, else the action of the current LP step.
        if _refused_charge_decision(coordinator) is not None:
            return ECONOMIC_ACTION_IDLE
        row_action = _lp_current_row_action(coordinator)
        view = _executing_view(coordinator)
        action = row_action
        if view:
            exec_action = _executing_action(view)
            power = view.get("power_kw")
            running = (
                bool(view.get("owned"))
                and isinstance(power, int | float)
                and not isinstance(power, bool)
                and power != 0
            )
            # The current LP quarter wins unless an owned command really runs.
            action = exec_action if exec_action == row_action or running else row_action
            if running:
                return action if action in ECONOMIC_ACTION_OPTIONS else None
        if action == ECONOMIC_ACTION_CHARGE and _charge_impossible_now(coordinator):
            return (
                ECONOMIC_ACTION_HOLD
                if _reserve_held(coordinator) is True
                else ECONOMIC_ACTION_IDLE
            )
        return action if action in ECONOMIC_ACTION_OPTIONS else None
    return None


def _economic_action_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the facts behind what is executing. **The same execution.**

    beta.34 left this reading ``published_run`` while the state read the plan's
    current run, so on the live capture the state said ``idle`` while ``window``,
    ``energy_kwh``, ``price_eur_kwh`` and ``reason`` all described a sale planned
    for 21:00. An entity whose state and attributes describe different things is
    worse than one that describes neither.

    Every field here now comes from the execution view the state came from.
    """
    meta = _plan_meta(coordinator)
    lp_active = coordinator.lp_plan_view() is not None
    if not lp_active:
        # The fallback is named by ``execution_blocked_reason`` and
        # ``fallback_reason``; ``unavailable_reason`` stays off this entity.
        fallback = _fallback_meta(coordinator)
        meta.pop("unavailable_reason", None)
        return {
            "execution_blocked_reason": (
                "lp_not_steering"
                if fallback
                else ECONOMIC_BLOCKED_EXECUTION_UNAVAILABLE
            ),
            **meta,
        }
    view = _executing_view(coordinator)
    refused = _refused_charge_decision(coordinator)
    return {
        "owned": bool(view.get("owned")),
        "mode": view.get("mode"),
        "purpose": view.get("purpose"),
        "campaign_id": view.get("campaign_id"),
        "run_id": view.get("run_id"),
        "planned_kwh": _round(view.get("planned_kwh"), BATTERY_KWH_PRECISION),
        "realised_kwh": _round(view.get("realised_kwh"), BATTERY_KWH_PRECISION),
        "power_kw": _round(view.get("power_kw"), BATTERY_KW_PRECISION),
        "started_at": view.get("started_at"),
        "capability_action": None,
        **_lp_current_row_flows_kw(coordinator),
        "execution_blocked_reason": (
            _economic_blocked_reason(coordinator) if refused is None else refused[1]
        ),
        **_lp_row_attributes(coordinator),
        **meta,
    }


_LP_INTENT_ACTION = {
    "grid_charge": ECONOMIC_ACTION_CHARGE,
    "net_export": ECONOMIC_ACTION_EXPORT,
}


def _fallback_meta(coordinator: AlphaEmsCoordinator) -> dict[str, str | None]:
    """Name the fallback state while the LP hands the battery to the native mode.

    Empty otherwise. ``unavailable_reason`` is ``lp_not_steering`` and
    ``fallback_reason`` is the runner's reason (for example ``lp_recovering``,
    ``lp_gate_pending`` or ``recovery_timeout``).
    """
    if not _lp_not_steering(coordinator):
        return {}
    return {
        "unavailable_reason": "lp_not_steering",
        "fallback_reason": getattr(coordinator.ems_live, "reason", None),
    }


def _plan_meta(coordinator: AlphaEmsCoordinator) -> dict[str, str | None]:
    """Return ``plan_source`` and ``basis``: ``lp`` exactly when the LP view exists.

    Without an LP view there is no plan to name, so both are ``None``; while the
    fallback is active the reason attributes name it.
    """
    if coordinator.lp_plan_view() is not None:
        return {"plan_source": PLAN_SOURCE_LP, "basis": PLAN_BASIS_LP}
    return {"plan_source": None, "basis": None, **_fallback_meta(coordinator)}


_PLAN_DISPLAY_REASON_TARIFFS_UNCONFIRMED = "tariffs_unconfirmed"


def _display_only_meta(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Flag a value shown from the display-only plan (tariffs unconfirmed).

    Set only while the LP is not steering (``lp_plan_view()`` is None) and the
    display view exists. Distinct from ``unavailable_reason``, which stays
    reserved for unknown states.
    """
    if (
        coordinator.lp_plan_view() is None
        and coordinator.display_plan_view() is not None
    ):
        return {
            "plan_executed": False,
            "plan_display_reason": _PLAN_DISPLAY_REASON_TARIFFS_UNCONFIRMED,
        }
    return {}


def _lp_next_target(
    coordinator: AlphaEmsCoordinator, view: LpPlanView
) -> dict[str, Any] | None:
    """Return the earliest LP target that does not start before the plan anchor."""
    best: tuple[datetime, dict[str, Any]] | None = None
    for target in coordinator.execution_targets or ():
        if target.get("plan_source") != PLAN_SOURCE_LP:
            continue
        if target.get("intent") not in _LP_INTENT_ACTION:
            continue
        try:
            start = datetime.fromisoformat(str(target["window_start"]))
        except (KeyError, ValueError):
            continue
        if start < view.anchor:
            continue
        if best is None or start < best[0]:
            best = (start, target)
    return None if best is None else best[1]


_SELF_CONSUME_NET_VALUE_BASIS = (
    "own-use discharge: expected_value_eur is the discharged energy at the import "
    "price it avoids buying (price_eur_kwh is the kWh-weighted average); "
    "net_value_eur subtracts battery wear on the DC energy; no terminal or hold "
    "value; planned_kwh covers the first contiguous stretch only; an estimate"
)
_SELF_CONSUME_NET_VALUE_BASIS_NO_WEAR = (
    "own-use discharge: expected_value_eur is the discharged energy at the import "
    "price it avoids buying (price_eur_kwh is the kWh-weighted average); no wear "
    "rate is available, so net_value_eur equals expected_value_eur; no terminal "
    "or hold value; planned_kwh covers the first contiguous stretch only; an estimate"
)


def _lp_next_self_consume(
    coordinator: AlphaEmsCoordinator, view: LpPlanView, *, held: bool = False
) -> tuple[datetime, dict[str, Any]] | None:
    """Return the earliest self_consume stretch at or after the current quarter.

    While the battery is ``held`` at the floor the current quarter never counts
    and the stretch must start at a later self_consume row that discharges: the
    LP only plans that from a held floor when it lowered the floor for the row.

    Consecutive self_consume quarters merge into one start/end. Display only: it
    never creates or changes an execution target (self_consume has no command).
    """
    k = _lp_current_index(view)
    if k is None:
        return None
    config = getattr(coordinator, "config", None)
    rows = plan_to_quarter_rows(
        view.plan,
        view.anchor,
        bool(getattr(config, "allow_grid_charging", True)),
        dwell_run_shift=bool(getattr(config, "dwell_run_shift", False)),
    )
    # Under a capped financial hold the inverter discharges, so hold rows count
    # as self-consumption, like the plan overlay.
    own = {ACTION_SELF_CONSUME}
    if _financial_cap_active(coordinator):
        own.add(ACTION_HOLD)
    steps = view.plan.steps

    def starts_stretch(i: int) -> bool:
        if rows[i].action not in own:
            return False
        if not held:
            return True
        return (
            rows[i].action == ACTION_SELF_CONSUME
            and i < len(steps)
            and float(steps[i].discharge_ac_kwh) > 0
        )

    first = next(
        (i for i in range(k + 1 if held else k, len(rows)) if starts_stretch(i)),
        None,
    )
    if first is None:
        return None
    last = first
    while last + 1 < len(rows) and rows[last + 1].action in own:
        last += 1
    step = timedelta(hours=view.step_h)
    start = view.anchor + step * first
    kwh = sum(
        float(view.plan.steps[i].discharge_ac_kwh) for i in range(first, last + 1)
    )
    # Value of the stretch: the avoided grid purchase of the discharged energy,
    # over the quarters that really discharge (hold rows add nothing).
    steps_all = view.plan.steps
    limit = min(last + 1, len(steps_all), len(view.import_price))
    value = ac = dc = 0.0
    first_price: float | None = None
    for i in range(first, limit):
        out = float(steps_all[i].discharge_ac_kwh)
        if out <= 1e-9:
            continue
        if first_price is None:
            first_price = float(view.import_price[i])
        prev = float(view.soc0_kwh) if i == 0 else float(steps_all[i - 1].soc_kwh)
        ac += out
        value += out * float(view.import_price[i])
        dc += max(0.0, prev - float(steps_all[i].soc_kwh))
    if first_price is None and first < len(view.import_price):
        first_price = float(view.import_price[first])
    price = value / ac if ac > 1e-9 else first_price
    wear = _applied_wear_rate_now(coordinator)
    net = value if wear is None else value - float(wear) * dc
    return start, {
        "starts_at": iso_utc(start),
        "ends_at": iso_utc(view.anchor + step * (last + 1)),
        "planned_kwh": _round(kwh, BATTERY_KWH_PRECISION),
        "price_eur_kwh": None if price is None else _round(price, 5),
        "expected_value_eur": _round(value, ECONOMIC_EUR_PRECISION),
        "net_value_eur": _round(net, ECONOMIC_EUR_PRECISION),
        "net_value_basis": _SELF_CONSUME_NET_VALUE_BASIS
        if wear is not None
        else _SELF_CONSUME_NET_VALUE_BASIS_NO_WEAR,
        "reason": coordinator.ems_live.reason,
    }


_NET_VALUE_BASIS = (
    "net_value_eur is expected_value_eur (gross value of the action window) minus, "
    "for an export window, the grid-import cost of the energy bought before the "
    "window and exported in it, attributed newest purchase first; PV charge is "
    "free, an earlier export window ends the attribution, round-trip loss is "
    "ignored; an estimate"
)


def _export_import_cost(view: LpPlanView, first: int, last: int) -> float:
    """Return the estimated import cost of the energy an export window sells."""
    steps = view.plan.steps
    limit = min(len(steps), len(view.import_price))
    window_kwh = sum(
        float(steps[i].export_kwh) for i in range(max(first, 0), min(last, limit))
    )
    cost = 0.0
    covered = 0.0
    for i in range(min(first, limit) - 1, -1, -1):
        if covered >= window_kwh or float(steps[i].export_kwh) > 0:
            break
        take = min(float(steps[i].grid_charge_kwh), window_kwh - covered)
        cost += take * view.import_price[i]
        covered += take
    return cost


_ENERGY_BASIS = (
    "planned_kwh is AC energy from the grid (charge) or to the grid (export) over "
    "the action's own quarters, never the target room to full (null with "
    "planned_kwh_reason when those quarters carry none, e.g. a charge from PV "
    "only); expected_value_eur is that energy at the gross import or export price "
    "(a charge is a negative cost); battery_kwh_dc is the DC energy change of the "
    "battery over the same quarters"
)


def _action_quarters_energy(
    view: LpPlanView, first: int, last: int, action: str
) -> tuple[float, float, float] | None:
    """Return ``(ac_kwh, value_eur, dc_kwh)`` over the action's own quarters.

    Charge quarters have grid charge, export quarters have export energy; hold
    quarters inside the execution window are ignored. ``None`` when no quarter
    of the window qualifies.
    """
    steps = view.plan.steps
    limit = min(last, len(steps), len(view.import_price), len(view.export_price))
    charge = action == ECONOMIC_ACTION_CHARGE
    ac = value = dc = 0.0
    found = False
    for i in range(max(first, 0), limit):
        row = steps[i]
        kwh = float(row.grid_charge_kwh if charge else row.export_kwh)
        if kwh <= 1e-9:
            continue
        found = True
        prev = float(view.soc0_kwh) if i == 0 else float(steps[i - 1].soc_kwh)
        delta = float(row.soc_kwh) - prev
        ac += kwh
        if charge:
            value -= view.import_price[i] * kwh
            dc += max(0.0, delta)
        else:
            value += view.export_price[i] * kwh
            dc += max(0.0, -delta)
    return (ac, value, dc) if found else None


def _window_is_pv_charge_only(
    coordinator: AlphaEmsCoordinator, view: LpPlanView, first: int, last: int
) -> bool:
    """True when every LP row of the window is non-steerable PV charge."""
    config = getattr(coordinator, "config", None)
    rows = plan_to_quarter_rows(
        view.plan,
        view.anchor,
        bool(getattr(config, "allow_grid_charging", True)),
        dwell_run_shift=bool(getattr(config, "dwell_run_shift", False)),
    )
    window = rows[max(first, 0) : min(last, len(rows))]
    return bool(window) and all(
        r.action == ACTION_CHARGE and _display_row_action(r) == ACTION_HOLD
        for r in window
    )


def _lp_next_action(
    coordinator: AlphaEmsCoordinator, view: LpPlanView, *, held: bool = False
) -> tuple[str, dict[str, Any]]:
    """Return ``(state, attributes)`` of the next planned action from the LP.

    A command target wins; a self_consume stretch (discharge for own use) is
    reported when there is no target or when it starts earlier. While the
    battery is ``held`` at the reserve only a later reserve-lowering discharge
    counts, never the current quarter.
    """
    target = _lp_next_target(coordinator, view)
    stretch = _lp_next_self_consume(coordinator, view, held=held)
    if stretch is not None and (
        target is None
        or stretch[0] < datetime.fromisoformat(str(target["window_start"]))
    ):
        return ECONOMIC_ACTION_DISCHARGE, stretch[1]
    if target is None:
        return ECONOMIC_ACTION_IDLE, {
            "starts_at": None,
            "ends_at": None,
            "planned_kwh": None,
            "price_eur_kwh": None,
            "expected_value_eur": None,
            "net_value_eur": None,
            "reason": coordinator.ems_live.reason,
        }
    action = _LP_INTENT_ACTION[target["intent"]]
    start = datetime.fromisoformat(str(target["window_start"]))
    end = datetime.fromisoformat(str(target["window_end"]))
    step = timedelta(hours=view.step_h)
    first = round((start - view.anchor) / step)
    last = max(first + 1, round((end - view.anchor) / step))
    if action == ECONOMIC_ACTION_CHARGE and _window_is_pv_charge_only(
        coordinator, view, first, last
    ):
        # Display only: no steerable grid charge in the window, so it reads hold.
        return ECONOMIC_ACTION_HOLD, {
            "starts_at": iso_utc(start),
            "ends_at": iso_utc(end),
            "planned_kwh": None,
            "price_eur_kwh": None,
            "expected_value_eur": None,
            "net_value_eur": None,
            "planned_kwh_reason": "pv_surplus_charge_not_steerable",
            "reason": coordinator.ems_live.reason,
        }
    prices = (
        view.import_price if action == ECONOMIC_ACTION_CHARGE else view.export_price
    )
    price = prices[first] if 0 <= first < len(prices) else None
    value = 0.0
    for index in range(max(first, 0), last):
        if index >= len(view.plan.steps) or index >= len(view.import_price):
            break
        row = view.plan.steps[index]
        value += (
            view.export_price[index] * row.export_kwh
            - view.import_price[index] * row.import_kwh
        )
    planned_kwh = _round(target.get("battery_target_kwh"), BATTERY_KWH_PRECISION)
    extra: dict[str, Any] = {}
    own = _action_quarters_energy(view, first, last, action)
    if own is None and 0 <= first < len(view.plan.steps):
        # LP rows exist but none of the action's quarters carries the energy:
        # never show the target room as an energy plan.
        planned_kwh = None
        value = 0.0
        extra = {"planned_kwh_reason": "no_planned_energy_in_window"}
    if own is not None:
        planned_kwh = _round(own[0], BATTERY_KWH_PRECISION)
        value = own[1]
        extra = {
            "energy_basis": _ENERGY_BASIS,
            "battery_kwh_dc": _round(own[2], BATTERY_KWH_PRECISION),
        }
    net = value
    if action == ECONOMIC_ACTION_EXPORT:
        net = value - _export_import_cost(view, first, last)
    return action, {
        "starts_at": iso_utc(start),
        "ends_at": iso_utc(end),
        "planned_kwh": planned_kwh,
        "price_eur_kwh": price,
        "expected_value_eur": _round(value, ECONOMIC_EUR_PRECISION),
        "net_value_eur": _round(net, ECONOMIC_EUR_PRECISION),
        "net_value_basis": _NET_VALUE_BASIS,
        **extra,
        "reason": coordinator.ems_live.reason,
    }


def _battery_held(coordinator: AlphaEmsCoordinator) -> bool:
    return _held_at_reserve(coordinator)


def _next_planned_action_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """Return the action of the nearest campaign that has not started yet."""
    view = coordinator.display_plan_view()
    if view is None:
        return None
    return _lp_next_action(coordinator, view, held=_battery_held(coordinator))[0]


def _next_planned_action_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    """Return the attributes of the next planned action, from the LP plan."""
    view = coordinator.display_plan_view()
    if view is None:
        return {**_plan_meta(coordinator)}
    held = _battery_held(coordinator)
    return {
        **_lp_next_action(coordinator, view, held=held)[1],
        "held_at_reserve": held,
        **_plan_meta(coordinator),
        **_display_only_meta(coordinator),
    }


def _ev_view(coordinator: AlphaEmsCoordinator) -> Any:
    """Return the runner's EV plan view, or ``None`` without EV planning."""
    return getattr(getattr(coordinator, "ems_shadow", None), "ev_view", None)


def _ev_charge_plan_value(coordinator: AlphaEmsCoordinator) -> datetime | None:
    """Return when the next planned EV charge block starts, or None (#1007)."""
    view = _ev_view(coordinator)
    return None if view is None else view.next_start


def _ev_last_session(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Planned versus actual of the newest EV session, or None; never raises."""
    try:
        sessions = getattr(coordinator, "ev_sessions", None) or []
        if not sessions:
            return None
        session = max(sessions, key=lambda s: s.start)
        cost, basis = session_actual_cost(
            session, getattr(coordinator, "price_history", None)
        )
        cmp = compare_session(session, actual_cost_eur=cost, cost_basis=basis)
        out: dict[str, Any] = {"session_start": session.start.isoformat()}
        for name, metric in cmp.items():
            entry = {k: metric.get(k) for k in ("planned", "actual", "delta")}
            if metric.get("reason") is not None:
                entry["reason"] = metric["reason"]
            out[name] = entry
        return out
    except Exception:
        return None


def _ev_charge_plan_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the next block, the plan total in kWh (grid side), last session."""
    view = _ev_view(coordinator)
    last_session = _ev_last_session(coordinator)
    if view is None:
        return _with_value_reason(
            coordinator,
            SENSOR_EV_CHARGE_PLAN,
            {"last_session": last_session},
            _ev_charge_plan_value,
        )
    attrs: dict[str, Any] = {
        "last_session": last_session,
        "next_start": None if view.next_start is None else view.next_start.isoformat(),
        "next_kwh": view.next_kwh,
        "planned_total_kwh": view.total_kwh,
        "running_since": (
            None if view.running_since is None else view.running_since.isoformat()
        ),
    }
    return _with_value_reason(
        coordinator, SENSOR_EV_CHARGE_PLAN, attrs, _ev_charge_plan_value
    )


def _ev_expected_cost_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the expected cost of the shadow EV plan in EUR; unknown, never 0."""
    view = _ev_view(coordinator)
    return None if view is None else view.expected_cost_eur


def _ev_expected_cost_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The reason code and text while the expected cost is unknown."""
    return _with_value_reason(
        coordinator, SENSOR_EV_EXPECTED_COST, {}, _ev_expected_cost_value
    )


def _ev_expected_soc_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the expected EV SoC at departure in percent; unknown, never 0."""
    view = _ev_view(coordinator)
    return None if view is None else view.expected_soc_percent


def _ev_expected_soc_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """The reason code and text while the expected SoC is unknown."""
    return _with_value_reason(
        coordinator,
        SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
        {},
        _ev_expected_soc_value,
    )


def _ev_decision_reason_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the raw reason code behind the enum state."""
    view = _ev_view(coordinator)
    if view is not None:
        return {"detail": view.detail}
    if _ev_decision_reason_value(coordinator) is None:
        return {
            "unavailable_reason": "no_ev_plan",
            "unavailable_reason_text": (
                "EV planning is on but no EV plan is available yet."
            ),
        }
    return {}


def _ev_decision_reason_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """Return why the EV charger is on or off now.

    ``disabled`` when EV planning is configured off; ``None`` while planning is
    on but there is no view (planner failed, blocked or not run yet).
    """
    view = _ev_view(coordinator)
    if view is not None:
        return view.reason
    if entry_options(coordinator).get(CONF_EV_PLANNING_ENABLED, False) is not True:
        return REASON_DISABLED
    return None


REASON_NOT_CONFIGURED = "not_configured"
#: The same code ev_decision_reason names while planning is on without a plan.
REASON_NO_EV_PLAN = "no_ev_plan"


def _ev_status_parts(coordinator: AlphaEmsCoordinator) -> tuple[str | None, str | None]:
    """The combined EV state and reason code from the view and last write result."""
    result = getattr(
        getattr(getattr(coordinator, "ems_shadow", None), "ev_write", None),
        "last_result",
        None,
    )
    view = _ev_view(coordinator)
    if view is None:
        # Never ``unknown``: without a view the state says why there is none.
        # Planning off is an install without an EV (like ev_decision_reason's
        # ``disabled``); planning on means no plan yet or a failed EV cycle.
        if entry_options(coordinator).get(CONF_EV_PLANNING_ENABLED, False) is True:
            return EV_STATUS_NO_PLAN, REASON_NO_EV_PLAN
        return EV_STATUS_NOT_CONFIGURED, REASON_NOT_CONFIGURED
    return ev_derive_status(
        view,
        getattr(result, "status", None),
        getattr(result, "detail", None),
    )


def _ev_status_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """Return the combined EV state; never ``None``.

    Without a plan view: ``not_configured`` when EV planning is off, ``no_plan``
    while planning is on (first cycle after a restart, or a failed EV cycle).
    """
    return _ev_status_parts(coordinator)[0]


def _ev_status_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Planned start, expected end, energy needed, expected cost and the reason."""
    reason = _ev_status_parts(coordinator)[1]
    view = _ev_view(coordinator)
    if view is None:
        return {"reason": reason, "soc_fallback": False}
    _mismatch = ev_target_mismatch(view.car_limit_pct, view.planned_target_pct)
    attrs: dict[str, Any] = {
        "reason": reason,
        "soc_fallback": reason in EV_SOC_FALLBACK_CODES,
        "planned_start": (
            None if view.next_start is None else view.next_start.isoformat()
        ),
        "expected_end": None if view.plan_end is None else view.plan_end.isoformat(),
        "energy_needed_kwh": view.total_kwh,
        "expected_cost_eur": view.expected_cost_eur,
        "running_since": (
            None if view.running_since is None else view.running_since.isoformat()
        ),
        "target_source": view.target_source,
        "car_limit_pct": view.car_limit_pct,
        "planned_target_pct": view.planned_target_pct,
        "plan_car_limit_pct": view.plan_car_limit_pct,
        "plan_target_source": view.plan_target_source,
        "target_mismatch": _mismatch[0],
        "target_mismatch_reason": _mismatch[1],
        "need_source": view.need_source,
        "soc_unchanged_min": view.soc_unchanged_min,
        "soc_source": view.soc_source,
        "soc_reason": view.soc_reason,
    }
    return _with_value_reason(coordinator, SENSOR_EV_STATUS, attrs, _ev_status_value)


def _minimum_soc_forecast_value(coordinator: AlphaEmsCoordinator) -> datetime | None:
    """Return when the active plan reaches the minimum SoC, or None (#529)."""
    raw = (coordinator.plan_projection() or {}).get("reserve_floor_reached_at")
    if not raw:
        return None
    parsed = dt_util.parse_datetime(str(raw))
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = dt_util.as_utc(parsed)
    return parsed


def _minimum_soc_forecast_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    """Return the countdown and the reason beside the minimum-SoC instant (#529)."""
    projection = coordinator.plan_projection() or {}
    return {
        "minutes_until": projection.get("minutes_until_reserve_floor"),
        "reason": projection.get("reserve_floor_reason"),
        **_plan_meta(coordinator),
    }


#: One ``(inputs, rows)`` entry per coordinator: the series is rebuilt only when
#: an input of ``lp_series_rows`` changes, not on every state write (#3102).
_LP_SERIES_MEMO: weakref.WeakKeyDictionary[Any, tuple[tuple[Any, ...], list]] = (
    weakref.WeakKeyDictionary()
)


def _lp_series(
    coordinator: AlphaEmsCoordinator, view: Any = None
) -> list[dict[str, Any]]:
    """Return the per-quarter LP series, empty without a plan view (#530).

    ``view`` overrides the coordinator's display view (the runner books the
    plan it just solved before the source is chosen, #3278).

    Memoised per coordinator on all nine ``lp_series_rows`` inputs: the plan view
    by identity (a new solve replaces it), the others by equality. Callers only
    read the returned list.
    """
    if view is None:
        view = coordinator.display_plan_view()
    if view is None:
        return []
    config = getattr(coordinator, "config", None)
    limits, floor = _plan_limits_and_executed_floor(coordinator)
    allow_grid = bool(getattr(config, "allow_grid_charging", True))
    dwell = bool(getattr(config, "dwell_run_shift", False))
    hold = getattr(coordinator, "hold_execution_record", None)
    not_executed = getattr(coordinator, "hold_not_executed_record", None)
    max_kw = getattr(config, "battery_max_discharge_kw", None)
    # Realised reserve (read-back, then last written level, then target_pct),
    # never the policy floor.
    reserve = _realised_reserve_percent(coordinator)
    cap = _financial_cap_active(coordinator)
    inputs = (
        limits,
        allow_grid,
        hold,
        not_executed,
        max_kw,
        floor,
        reserve,
        cap,
        dwell,
    )
    try:
        cached = _LP_SERIES_MEMO.get(coordinator)
    except TypeError:  # not weak-referenceable (a bare stub): no memo
        cached = None
    if cached is not None and cached[0][0] is view and cached[0][1:] == inputs:
        return cached[1]
    rows = lp_series_rows(
        view,
        limits,
        allow_grid,
        hold_execution=hold,
        not_executed=not_executed,
        max_discharge_kw=max_kw,
        executed_floor_percent=floor,
        effective_reserve_percent=reserve,
        financial_cap=cap,
        dwell_run_shift=dwell,
    )
    with contextlib.suppress(TypeError):
        _LP_SERIES_MEMO[coordinator] = ((view, *inputs), rows)
    return rows


def _lp_plan_series_value(coordinator: AlphaEmsCoordinator) -> int | None:
    """Return the number of quarters in the LP plan, or None without one (#530)."""
    return len(_lp_series(coordinator)) or None


def _plan_reserve_pct(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the SoC floor the LP planned against, or None without a plan (#2236).

    Display only: reads ``write_floor_percent``, the discharge floor of the plan
    (the larger of the protection floor and the emergency reserve) that the LP and
    the writer use. It is the nominal floor, not the level the device stops at
    (``rounded_write_floor_percent``), and not the policy field
    ``effective_min_soc_percent``, which can sit below it. Never computes or
    writes a floor.
    """
    reserve = getattr(getattr(coordinator, "battery_plan", None), "reserve", None)
    if reserve is None:
        return None
    return _round(reserve.write_floor_percent, BATTERY_SOC_PRECISION)


def _lp_plan_series_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the quarter series and what it means (#530)."""
    view = coordinator.display_plan_view()
    return {
        "quarters": _lp_series(coordinator),
        "battery_kw_sign": "positive = charging, negative = discharging",
        "series_quantities": {k: dict(v) for k, v in LP_SERIES_QUANTITIES.items()},
        "soc_basis": "end_of_quarter_dc",
        "step_minutes": None if view is None else round(view.step_h * 60.0),
        "reserve_pct": _plan_reserve_pct(coordinator),
        "not_executed_today": _not_executed_today(coordinator),
        "plan_vs_executed": _plan_vs_executed(coordinator),
        **_plan_meta(coordinator),
        **_display_only_meta(coordinator),
    }


def _not_executed_today(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Planned-but-not-executed quarters of today; None without a trace ring."""
    ring = getattr(
        getattr(getattr(coordinator, "ems_shadow", None), "plan_execution", None),
        "traces",
        None,
    )
    if ring is None:
        return None
    try:
        now = dt_util.now()
        spec = getattr(
            getattr(getattr(coordinator, "ems_shadow", None), "plan_execution", None),
            "battery_spec",
            None,
        )
        return daily_not_executed(ring, now.date(), now.tzinfo or UTC, spec)
    except Exception:  # a diagnostic attribute never breaks the sensor
        return None


def _plan_vs_executed(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Planned and executed battery kWh of today's closed quarters, aligned.

    Charge is positive. ``executed_kwh`` is None for a quarter without a
    measurement. At most ``RING_SIZE`` entries (the newest); None without a
    trace ring. Never recorded (``UNRECORDED_ATTRIBUTES``).
    """
    ring = getattr(
        getattr(getattr(coordinator, "ems_shadow", None), "plan_execution", None),
        "traces",
        None,
    )
    if ring is None:
        return None
    try:
        now = dt_util.now()
        tz = now.tzinfo or UTC
        day = now.date()
        todays = sorted(
            (t for t in ring if t.slot_start.astimezone(tz).date() == day),
            key=lambda t: t.slot_start,
        )[-RING_SIZE:]
        return {
            "day": day.isoformat(),
            "quarter_start": [t.slot_start.astimezone(tz).isoformat() for t in todays],
            "planned_kwh": [round(t.planned_battery_kwh, 3) for t in todays],
            "executed_kwh": [
                None
                if t.measured_battery_kwh is None
                else round(t.measured_battery_kwh, 3)
                for t in todays
            ],
        }
    except Exception:  # a diagnostic attribute never breaks the sensor
        return None


_PRICE_STEP = timedelta(minutes=15)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

#: Columns of ``AlphaEmsCoordinator.priced_quarters``.
_IMPORT_COL = 2
PRICE_SOURCE_PUBLISHED = "published"
PRICE_SOURCE_MIXED = "mixed"
PRICE_SOURCE_LOCAL_FORECAST = "local_forecast"
PRICE_SOURCE_NONE = "none"
_EXPORT_COL = 3


def _price_rows(
    coordinator: AlphaEmsCoordinator,
) -> list[tuple[datetime, float | None, float | None, float | None]]:
    """Return the priced quarters from the current one on, in start order (#551)."""
    now = dt_util.utcnow().astimezone(UTC)
    floor = now - (now - _EPOCH) % _PRICE_STEP
    return [r for r in coordinator.display_price_rows() if r[0] >= floor]


def _round_price(value: float | None) -> float | None:
    return None if value is None else round(value, PRICE_SENSOR_PRECISION)


def _price_value(coordinator: AlphaEmsCoordinator, column: int) -> float | None:
    """Return the current quarter's all-in price; ``None`` (unknown) if not known."""
    rows = _price_rows(coordinator)
    if not rows:
        return None
    now = dt_util.utcnow().astimezone(UTC)
    if rows[0][0] > now:
        return None
    return _round_price(rows[0][column])


def _price_source_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return ``price_source`` and ``forecast_quarters`` of the planning horizon.

    Read from the bridge snapshot's fill record: quarters beyond the supplier's
    published prices are local forecast. Scalars only (#1422).
    """
    fill = getattr(getattr(coordinator, "ems_shadow", None), "price_fill", None)
    total = int(fill.get("total_quarters") or 0) if isinstance(fill, dict) else 0
    filled = int(fill.get("filled_quarters") or 0) if total else 0
    if total == 0:
        source = PRICE_SOURCE_NONE
    elif filled >= total:
        source = PRICE_SOURCE_LOCAL_FORECAST
    elif filled == 0:
        source = PRICE_SOURCE_PUBLISHED
    else:
        source = PRICE_SOURCE_MIXED
    estimated = fill.get("prices_estimated") is True if total else False
    first = fill.get("first_estimated_start") if total else None
    return {
        "price_source": source,
        "forecast_quarters": filled,
        "prices_estimated": estimated,
        "first_estimated_start": first if isinstance(first, str) else None,
    }


def _price_attributes(coordinator: AlphaEmsCoordinator, column: int) -> dict[str, Any]:
    """Return ``known_until`` and ``prices`` for the current and future quarters."""
    source = _price_source_attributes(coordinator)
    rows = _price_rows(coordinator)
    known = [r[0] for r in rows if r[column] is not None]
    if not known:
        return {"known_until": None, "prices": None, **source}
    first = rows[0][0]
    by_start = {r[0]: r[column] for r in rows}
    count = int((known[-1] - first) / _PRICE_STEP) + 1
    until = (known[-1] + _PRICE_STEP).isoformat()
    return {
        **source,
        "known_until": until,
        "prices": {
            "start": first.isoformat(),
            "step_minutes": 15,
            "known_until": until,
            "values": [
                _round_price(by_start.get(first + _PRICE_STEP * k))
                for k in range(count)
            ],
        },
    }


def _import_price_value(coordinator: AlphaEmsCoordinator) -> float | None:
    return _price_value(coordinator, _IMPORT_COL)


def _export_price_value(coordinator: AlphaEmsCoordinator) -> float | None:
    return _price_value(coordinator, _EXPORT_COL)


def _write_reason(attrs: dict[str, Any], reason: dict[str, str] | None) -> None:
    """Write the two flat reason attributes; both ``None`` without a reason."""
    attrs["unavailable_reason"] = reason["code"] if reason else None
    attrs["unavailable_reason_text"] = reason["text"] if reason else None


def _with_value_reason(
    coordinator: AlphaEmsCoordinator,
    key: str,
    attrs: dict[str, Any],
    value_fn: Callable[[AlphaEmsCoordinator], Any],
) -> dict[str, Any]:
    """Add the reason attributes while ``value_fn`` gives ``None``."""
    reason = None
    if value_fn(coordinator) is None:
        reason = unavailable_reason(coordinator, key)
    _write_reason(attrs, reason)
    _mark_ev_not_applicable(key, attrs, reason)
    _mark_ev_status(coordinator, key, attrs, reason)
    return attrs


#: Reason code of the ``not_applicable_reason`` attribute of the EV sensors.
EV_NOT_APPLICABLE_REASON = "ev_not_connected"


def _mark_ev_not_applicable(
    key: str, attrs: dict[str, Any], reason: dict[str, str] | None
) -> None:
    """Say ``applicable: false`` on an unknown EV sensor while no car is connected.

    State and types stay as they are; connected, the attributes are absent.
    """
    if (
        reason is not None
        and reason["code"] in (REASON_NOT_CONNECTED, REASON_TOO_FEW_SESSIONS)
        and (key in EV_EXPECTED_KEYS or key in EV_PLAN_KEYS)
    ):
        attrs["applicable"] = False
        attrs["not_applicable_reason"] = EV_NOT_APPLICABLE_REASON


#: Connection states of the EV (``ev_connection_status`` state values).
EV_CONNECTION_STATES: tuple[str, ...] = ("connected", "not_connected", "no_data")
_EV_STATUS_TEXT: dict[str, tuple[str, str]] = {
    "not_connected": ("Not connected", "Niet aangesloten"),
    "no_data": ("Charger delivers no data", "Lader levert geen gegevens"),
}


def _ev_status_text(coordinator: AlphaEmsCoordinator, status: str) -> str:
    """The status text in the Home Assistant language (nl, else en)."""
    en, nl = _EV_STATUS_TEXT[status]
    try:
        return nl if _decision_language(coordinator) == "nl" else en
    except AttributeError:
        return en


def _ev_connection_state(coordinator: AlphaEmsCoordinator) -> str | None:
    """``not_connected``, ``no_data`` or ``connected``; ``None`` without a view."""
    if ev_not_connected(coordinator):
        return "not_connected"
    if ev_no_data(coordinator):
        return "no_data"
    return "connected" if _ev_view(coordinator) is not None else None


def _mark_ev_status(
    coordinator: AlphaEmsCoordinator,
    key: str,
    attrs: dict[str, Any],
    reason: dict[str, str] | None,
) -> None:
    """Say ``status`` and ``status_text`` on an empty EV sensor."""
    if reason is None or key not in EV_EXPECTED_KEYS | EV_PLAN_KEYS:
        return
    status = {
        REASON_NOT_CONNECTED: "not_connected",
        # No car and too few sessions: still the not-connected status.
        REASON_TOO_FEW_SESSIONS: "not_connected",
        REASON_CHARGER_NO_DATA: "no_data",
    }.get(reason["code"])
    if status is not None:
        attrs["status"] = status
        attrs["status_text"] = _ev_status_text(coordinator, status)


def _ev_connection_status_value(coordinator: AlphaEmsCoordinator) -> str | None:
    return _ev_connection_state(coordinator)


def _ev_connection_status_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    state = _ev_connection_state(coordinator)
    if state in _EV_STATUS_TEXT:
        attrs["status_text"] = _ev_status_text(coordinator, state)
    return _with_value_reason(
        coordinator, SENSOR_EV_CONNECTION_STATUS, attrs, _ev_connection_status_value
    )


def _with_reason(
    coordinator: AlphaEmsCoordinator, key: str, attrs: dict[str, Any], column: int
) -> dict[str, Any]:
    """Add ``unavailable_reason`` (code) and its text while the state is unknown.

    Flat strings, like the Economic Value sensor's reason: no mapping attribute.
    """
    reason = None
    if _price_value(coordinator, column) is None:
        reason = unavailable_reason(coordinator, key)
    _write_reason(attrs, reason)
    open_kinds = unconfirmed_components(coordinator)
    unconfirmed = coordinator.price_rows_unconfirmed()
    attrs["unconfirmed"] = unconfirmed
    attrs["price_basis"] = "market" if unconfirmed else "all_in"
    attrs["uncertain"] = bool(open_kinds)
    attrs["uncertain_components"] = list(open_kinds)
    return attrs


def _market_price_now(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the bare market price of the current quarter, supplier-independent."""
    now = dt_util.utcnow().astimezone(UTC)
    current = now - (now - _EPOCH) % _PRICE_STEP
    for start, market in coordinator.market_quarters():
        if start == current:
            return _round_price(market)
    return None


def _import_price_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    attrs = _price_attributes(coordinator, _IMPORT_COL)
    attrs["market_eur_kwh"] = _market_price_now(coordinator)
    return _with_reason(coordinator, SENSOR_IMPORT_PRICE, attrs, _IMPORT_COL)


def _shown_quarter_start(coordinator: AlphaEmsCoordinator) -> datetime:
    """Start of the quarter the price sensors show (the current one)."""
    rows = _price_rows(coordinator)
    if rows:
        return rows[0][0]
    now = dt_util.utcnow().astimezone(UTC)
    return now - (now - _EPOCH) % _PRICE_STEP


def _supplier_feed_in_price(
    coordinator: AlphaEmsCoordinator, quarter: datetime
) -> float | None:
    """Return the supplier's return price of ``quarter``; ``None`` if unknown."""
    try:
        value = coordinator.current_prices(quarter)[1]
    except (AttributeError, TypeError, ValueError):
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return _round_price(float(value))


def _export_price_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    attrs = _price_attributes(coordinator, _EXPORT_COL)
    # Name both export valuations. Under netting the state is the import price,
    # so the basis says so and the supplier return price is shown beside it. The
    # planner uses the marginal netting blend when year totals are known.
    quarter = _shown_quarter_start(coordinator)
    local_date = quarter.astimezone(dt_util.get_default_time_zone()).date()
    netting = netting_active_at(local_date)
    attrs["export_basis"] = (
        EXPORT_BASIS_NETTING_IMPORT_PRICE if netting else EXPORT_BASIS_SUPPLIER_FEED_IN
    )
    attrs["supplier_feed_in_eur_kwh"] = _supplier_feed_in_price(coordinator, quarter)
    # The plan basis follows the shown quarter too: no blend once netting ends.
    attrs["plan_export_basis"] = (
        EXPORT_BASIS_MARGINAL_NETTING_BLEND
        if netting
        else EXPORT_BASIS_SUPPLIER_FEED_IN
    )
    return _with_reason(coordinator, SENSOR_EXPORT_PRICE, attrs, _EXPORT_COL)


def _kw(watts: float | None) -> float | None:
    return None if watts is None else round(watts / 1000, 3)


def _net_kw(positive_w: float | None, negative_w: float | None) -> float | None:
    """Return ``positive - negative`` in kW; unknown if either side is unknown."""
    if positive_w is None or negative_w is None:
        return None
    return _kw(positive_w - negative_w)


#: Sign convention of the measured mirror sensors (#553), in words.
_GRID_SIGN = "positive = importing from the grid, negative = exporting to the grid"
_BATTERY_SIGN = "positive = charging the battery, negative = discharging the battery"
_UNSIGNED_SIGN = "always zero or positive; no sign convention applies"


def _house_load_power_value(coordinator: AlphaEmsCoordinator) -> float | None:
    return _kw(coordinator.read_flows().house_load_w)


def _solar_power_value(coordinator: AlphaEmsCoordinator) -> float | None:
    return _kw(coordinator.read_flows().pv_w)


def _grid_power_value(coordinator: AlphaEmsCoordinator) -> float | None:
    flows = coordinator.read_flows()
    return _net_kw(flows.grid_import_w, flows.grid_export_w)


def _battery_power_value(coordinator: AlphaEmsCoordinator) -> float | None:
    flows = coordinator.read_flows()
    return _net_kw(flows.battery_charge_w, flows.battery_discharge_w)


def _battery_soc_value(coordinator: AlphaEmsCoordinator) -> float | None:
    return coordinator.read_soc_percent()


def _mirror_attributes(
    entity_attr: str, sign_convention: str
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    """Build the attributes of a mirror sensor: the user's entity and the signs."""

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        return {
            "source_entity": getattr(coordinator.config, entity_attr, None),
            "sign_convention": sign_convention,
        }

    return attributes


def _economic_activity(
    coordinator: AlphaEmsCoordinator, previous: ActivityState | None
) -> ActivityEntry | None:
    """Return the Activity line this refresh deserves, or ``None`` for silence.

    ``now`` is the instant the coordinator published, not a fresh clock reading.
    The lifecycle must describe the same moment the plan does, or a run could be
    judged imminent against one clock and rendered against another.

    ``shadow`` is true for both non-writing modes, and the reason it is one flag
    rather than the mode itself is that Activity has no business branching on
    three values when the only question it asks is "may anything be sent". Off and
    Shadow answer that identically; the difference between them is in
    diagnostics, where the pipeline's own report says which one refused.
    """
    issued = (coordinator.data or {}).get("issued_at")
    if issued is None:
        return None
    return next_activity(
        previous=previous,
        runs=(),
        now=dt_util.as_utc(issued),
        execution=_execution_view(coordinator),
        shadow=coordinator.control_mode != CONTROL_MODE_ACTIVE,
    )


def _execution_view(coordinator: AlphaEmsCoordinator) -> ExecutionView | None:
    """Return the few facts Activity needs about Stage B, or ``None``.

    Narrow on purpose. Activity is handed a summary rather than the controller's
    state, so it cannot start describing the rolling setpoint -- which is the one
    thing that must stay out of this surface, being arithmetic rather than a
    decision and the largest source of the old spam.
    """
    control = (coordinator.data or {}).get("control") or {}
    report = control.get("execution") or {}
    if not report:
        return None
    target = report.get("target") or {}
    progress = report.get("progress") or {}
    power = report.get("power") or {}
    # **The terminal is built before anything else, and the ordering is the fix.**
    # A campaign ends on the 60-second tick, which wipes the carriers and publishes
    # no plan; every beta.31 path returned ``None`` there for want of a live
    # ``intent``, so the ending was never described and the Planned line stayed
    # standing as though still true. That is R10, and this is why the incident's
    # 17:45 refresh could not speak.
    terminal = _terminal_view(report)
    intent = report.get("intent")
    if not isinstance(intent, str):
        # A terminal-only view: there is an ending to describe and nothing running.
        if terminal is None:
            return None
        return ExecutionView(executed=True, terminal=terminal)

    # **One objective pair, chosen where the objective is defined.** A charge aims
    # at the battery figure and an export at the meter figure; the other one is a
    # ceiling, and a ceiling in a sentence about an objective is what published
    # ``Tracking 0.25 kWh`` beside ``Planned ... 0.11 kWh``.
    # **The campaign figure is the public quantity, per the beta.32 lifecycle.**
    # Stage B necessarily sees a campaign as several separate windows, and quoting
    # whichever it currently holds is how one sale came to be announced at
    # 2.65 kWh and tracked at a segment's share of it. Frozen at Started, so it
    # cannot shrink under a replan either.
    campaign = report.get("open_campaign")
    if isinstance(campaign, dict) and campaign.get("frozen_target_kwh") is not None:
        objective_target = float(campaign["frozen_target_kwh"])
        objective_realized = float(campaign.get("campaign_realized_kwh") or 0.0)
    elif intent == EXECUTION_INTENT_NET_EXPORT:
        objective = target.get("grid_target_kwh")
        if objective is None:
            # **A fault, not a zero.** An export target with no meter figure cannot
            # be tracked, and announcing 0.00 kWh for it would invite a reader to
            # look for a shortfall where there is a missing field.
            return (
                None
                if terminal is None
                else ExecutionView(executed=True, terminal=terminal)
            )
        objective_target = float(objective)
        # **The run's own objective, at its own boundary. beta.35.**
        #
        # This read ``grid_export_realized_kwh``, and nothing in the package has
        # ever written that key -- one hit in the whole tree, and it was this
        # reader. ``.get(...) or 0.0`` therefore hard-coded 0.00 for every export
        # run whose campaign target had not frozen, which is how a sale that moved
        # 1.92 kWh was published as ``0.00 / 5.05``. The coordinator now publishes
        # ``objective_realized_kwh`` beside the boundary it was measured at, from
        # the same accumulator the campaign uses.
        objective_realized = float(progress.get("objective_realized_kwh") or 0.0)
    else:
        objective_target = float(target.get("battery_target_kwh") or 0.0)
        objective_realized = float(progress.get("battery_realized_kwh") or 0.0)
    opens = report.get("window_start")
    closes = report.get("window_end")
    identity = None
    if isinstance(opens, str):
        start = dt_util.parse_datetime(opens)
        if start is not None:
            identity = RunIdentity(
                direction=direction_of(report.get("purpose") or intent),
                start_utc=dt_util.as_utc(start),
            )
    end_utc = None
    if isinstance(closes, str):
        closing = dt_util.parse_datetime(closes)
        if closing is not None:
            end_utc = dt_util.as_utc(closing)
    stop_reason = (report.get("result") or {}).get("stop_reason")
    # The run the reason belongs to: the controller publishes it for the last run
    # that ended, and a reason that is not that run's own names no run.
    last_ended = (report.get("carried") or {}).get("last_ended") or {}
    stop_run_id = (
        last_ended.get("run_id")
        if stop_reason is not None and last_ended.get("reason") == stop_reason
        else None
    )
    return ExecutionView(
        identity=identity,
        # **The lifecycle anchor.** Stage A's planned run and Stage B's admitted
        # run are the same run, so they agree on when the window closes -- which
        # is what lets a dispatch attach itself to the plan that was announced
        # for it without either side inventing a shared key.
        end_utc=end_utc,
        # "Under way, or would be": in shadow nothing is ever armed, so the
        # lifecycle is driven by the controller having an actionable target. The
        # wording is decided by ``executed``, not by this.
        running=report.get("state") in (EXECUTION_STATE_ARMED, EXECUTION_STATE_RUNNING),
        executed=bool(power.get("executed")),
        objective_target_kwh=objective_target,
        objective_realized_kwh=objective_realized,
        intent=intent,
        stop_reason=stop_reason,
        stop_run_id=stop_run_id,
        inhibit_reason=(report.get("result") or {}).get("inhibit_reason"),
        # The run identity, which is what the lifecycle is deduplicated on. Taken
        # from the carried run rather than from the publication: ``plan_id`` churns
        # every refresh as the horizon rolls, and keying three once-per-run events
        # on a churning id would produce three lines per quarter of an hour.
        run_id=((report.get("carried") or {}).get("run") or {}).get("run_id"),
        # A run admitted and waiting for its window. One line, then silence.
        prepared=report.get("state") == EXECUTION_STATE_PREPARED,
        # Set for exactly one refresh, and only after a write carrying an
        # activation actually succeeded.
        activation_confirmed=bool(coordinator.activation_confirmed),
        terminal=terminal,
        campaign_open=isinstance(campaign, dict) and bool(campaign.get("started")),
        # beta.34: so an Activity line can name the campaign the coordinator
        # measured. ``plan_id`` cannot -- it is derived from the window.
        campaign_id=(
            campaign.get("campaign_id") if isinstance(campaign, dict) else None
        ),
    )


def _terminal_view(report: dict[str, Any]) -> TerminalView | None:
    """Return the latched campaign outcome, or ``None``.

    A thin reading of ``control.execution.completed_campaign``, which the
    coordinator writes when a campaign closes -- outcome already decided, from the
    measurements taken where the energy moved. Nothing is computed here: this
    function contains no tolerance and no reason-to-outcome mapping, because both
    belong to the layer that measured the energy and neither belongs to a sensor.
    """
    latched = report.get("completed_campaign")
    if not isinstance(latched, dict):
        return None
    campaign_id = latched.get("campaign_id")
    outcome = latched.get("outcome")
    if not isinstance(campaign_id, str) or outcome not in CAMPAIGN_OUTCOMES:
        return None
    target = latched.get("objective_target_kwh")
    return TerminalView(
        campaign_id=campaign_id,
        outcome=outcome,
        objective_target_kwh=None if target is None else float(target),
        objective_realized_kwh=float(latched.get("objective_realized_kwh") or 0.0),
        objective_boundary=latched.get("objective_boundary"),
        reason=latched.get("reason"),
        measurable=bool(latched.get("objective_measurable", True)),
        started=bool(latched.get("started")),
        # **The physical context, read on the same terms as everything else here:
        # projected, never computed. beta.56.** Activity needs it to tell a
        # campaign that ran out of time from one that physically finished, and
        # deciding that here would put a comparison back into the layer beta.34
        # took every comparison out of.
        battery_measured_total_kwh=_optional_float(
            latched.get("battery_measured_total_kwh")
        ),
        absorbed_extra_kwh=_optional_float(latched.get("absorbed_extra_kwh")),
        battery_full_at_close=(
            None
            if latched.get("battery_full_at_close") is None
            else bool(latched.get("battery_full_at_close"))
        ),
    )


def _optional_float(value: Any) -> float | None:
    """Return ``value`` as a float, or ``None`` when it is absent or not a number.

    Absent stays absent. A physical figure the coordinator withheld -- an
    unreadable pack, or an absorbed total that would be meaningless at a meter
    boundary -- must not arrive here as a zero that reads like a measurement.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _economic_blocked_reason(coordinator: AlphaEmsCoordinator) -> str:
    """Return why nothing is sent, most fundamental reason first.

    **One implementation, on the coordinator, since beta.33.** The logic lived here
    while diagnostics and the stored evidence snapshot each hardcoded
    ``execution_unavailable`` instead, so the three surfaces disagreed about the
    same fact. They now read
    :attr:`~custom_components.alpha_ems_manager.coordinator.AlphaEmsCoordinator.economic_blocked_reason`,
    which is where the ordering and its argument live.
    """
    return coordinator.economic_blocked_reason


def _today_interval_count(plan: BatteryPlan) -> int:
    """Return today's real interval count, as the plan recorded it."""
    today = plan.forecast.get("today") or {}
    count = today.get("interval_count")
    return count if isinstance(count, int) else 0


def _economic_instant(day: Any, index: int, today_count: int, tz: Any) -> Any:
    """Return the local instant a chronological index begins at.

    The plan indexes a continuous run through today and on into tomorrow, so an
    index at or beyond today's real length names an interval of tomorrow -- and
    the length is 92, 96 or 100 depending on the civil day, which is why it is
    read rather than assumed.
    """
    if today_count <= 0:
        return None
    if index < today_count:
        return dt_util.as_local(interval_start_utc(day, index, tz))
    return dt_util.as_local(
        interval_start_utc(day + timedelta(days=1), index - today_count, tz)
    )


_SIGN_CONVENTION: str = (
    "positive is energy into the battery; this is the plan's own convention and "
    "is unrelated to the configured battery power sign, which describes the "
    "source sensor only"
)

_PLANNED_POWER_BASIS: str = (
    "interval-average AC power over the quarter-hour, after every hardware "
    "limit; not an instantaneous inverter setpoint. Advisory only: nothing "
    "executes it"
)

_SELF_CONSUME_POWER_BASIS: str = (
    "modelled inverter-native discharge of a self_consume quarter, an estimate; "
    "not the plan, not a command. Display only: nothing executes it"
)

_USABLE_ENERGY_BASIS: str = (
    "AC energy deliverable above the operational floor (operational_floor_percent: "
    "the fresh inverter reserve read-back when it is higher than the policy floor, "
    "else the rounded write floor = resolved_floor_percent rounded up one step, "
    "policy_floor_percent), one conversion below the stored DC energy. The "
    "attribute usable_above_resolved_floor_kwh is the AC "
    "energy above the resolved floor itself (the larger of the minimum SoC and "
    "the emergency reserve) before that rounding step, as in the diagnostics. An "
    "upper bound: a single efficiency figure flatters a real "
    "inverter at low power and inverter auxiliary draw is not modelled. "
    "Advisory only: nothing executes this plan"
)


_CONTROL_STATE_BASIS: str = (
    "what the controller is doing now. 'executing' means a command that moves the "
    "battery is on the wire; 'inhibited' means the safety gate refused; 'eligible' "
    "means it did not and only the execution barrier stopped a command; 'idle' "
    "means nothing is running and nothing was sent; 'off' means control is "
    "disabled. Whether the last helper write itself succeeded is a separate "
    "question, answered by control.execution.result.command_result"
)


def _control_state_value(coordinator: AlphaEmsCoordinator) -> str | None:
    """Return what the control pipeline decided this refresh."""
    report = coordinator.control_report
    if report is None:
        return None
    state = report.get("state")
    return state if state in CONTROL_STATE_OPTIONS else None


def _control_state_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    """Return the small flat attribute set for the control state.

    Eight flat values, no mappings. Everything the pipeline computed -- the
    capability report, the read-back snapshot, the full intent, the quantised
    command, the ordered command list, the event trail -- is in diagnostics. A
    gate with twenty-five possible reasons has no business unpacking itself into
    an entity's attributes.
    """
    report = coordinator.control_report
    if report is None:
        return {"basis": _CONTROL_STATE_BASIS}

    safety = report.get("safety") or {}
    authorization = report.get("authorization") or {}
    command = report.get("command") or {}
    capability = report.get("capability") or {}
    device = report.get("device") or {}
    return {
        "inhibit_reason": safety.get("inhibit_reason"),
        "authorization_refusal": authorization.get("refusal"),
        "action": command.get("action"),
        "device_power_kw": command.get("power_kw"),
        "commands_planned": report.get("commands_planned", 0),
        "capability_ready": capability.get("ready"),
        "dispatch_active": device.get("dispatch_active"),
        "basis": _CONTROL_STATE_BASIS,
    }


#: What the Economic Value sensor's state is, in one sentence a person can read.
#:
#: **Corrected in beta.39, and the old wording contradicted itself in one
#: sentence.** It said "on the exact basis the optimiser minimised" and, four
#: words later, "both sides are metered cash". Those cannot both be true: the
#: scalar the dynamic programme minimises is ``objective_eur``, which carries the
#: minimum trade gain, the grid-charge margin, the throughput cost and the
#: terminal credit; the state is ``hold_cost_eur - cost_eur``, which carries none
#: of them. ``test_beta37_economic_value.py`` has asserted ``state !=
#: objective_eur`` since beta.37, so the code was already contradicting its own
#: prose. The cash half was the true half and is what is kept.
_ECONOMIC_VALUE_BASIS = (
    "expected CASH advantage of the selected plan over the passive ambient-walk "
    "comparator, over the horizon currently known. both sides are metered cash: "
    "the four model terms and the terminal credit live in objective_eur, which is "
    "the scalar the plan was chosen to minimise, and are NOT in this figure. a "
    "forecast, not money earned -- see realised_today_eur for what has actually "
    "happened. unknown means no valid comparison could be formed, and 0.00 means "
    "a valid comparison that came out equal"
)

#: What the four day-accounting attributes are, and how they add up.
#:
#: **beta.39.** The sensor could not answer "what has today earned, what is still
#: coming, and what is the honest total" -- and the figures that looked closest
#: were the ones it would have been most wrong to add. ``decision_advantage_eur``
#: is a from-now comparison against a counterfactual and is not a realised
#: quantity; ``net_cash_flow_eur`` is import less export, so a negative value
#: means money *arrived*. Neither is a profit and neither may be summed with the
#: other.
_ECONOMIC_VALUE_ACCOUNTING_BASIS = (
    "realised_today_eur + in_progress_interval_eur + "
    "remaining_expected_today_eur + forecast_revaluation_eur = "
    "total_economic_value_today_eur, and the total telescopes to the civil day's "
    "cash plus what the pack is worth now less what it was worth when the day "
    "opened. one counterfactual throughout: every avoidance term is measured "
    "against a household with no battery. an economic POSITION, not money in the "
    "bank -- the remaining term is a forecast and two terms are planner "
    "valuations. any addend unknown makes the total unknown, and "
    "accounting_unavailable_reason says which. no residual is absorbed into an "
    "addend to make it balance"
)

#: The flat attributes a dashboard card reads, in the order a person would.
#: Everything else is nested, and the nesting is where the audit trail lives.
_ECONOMIC_VALUE_FLAT = (
    "current_action",
    "reason_code",
    # **The day accounting first, because it is the question people actually
    # ask.** Dutch labels belong to the dashboard: Home Assistant does not
    # translate attribute *names*, and this entity has no translation entry, so
    # "Gerealiseerd vandaag / Lopend kwartier / Nog verwacht / Herwaardering /
    # Totaal" are Lovelace card labels over these five keys. Adding Dutch keys
    # here would put presentation in the payload.
    "realised_today_eur",
    "in_progress_interval_eur",
    "in_progress_interval_index",
    "remaining_expected_today_eur",
    "forecast_revaluation_eur",
    "total_economic_value_today_eur",
    # **The energy-value view, beside the position and never instead of it.
    # beta.53.** The five above are the household's position, two of whose terms
    # are planner valuations. These four are measured cash against a stated
    # counterfactual, and they answer the question an owner asks first: how much
    # came from using their own solar, how much from selling it, how much from
    # moving it in time. A component the interval basis cannot support is null with
    # a reason beside it, never a zero.
    "realised_self_consumption_value_eur",
    "realised_export_value_eur",
    "realised_load_shifting_value_eur",
    "realised_energy_value_eur",
    "decomposition_unavailable_reason",
    "counterfactual_intervals_missing_sell_price",
    # **The meter's own export, beside the counterfactual above. beta.56.**
    # ``realised_export_value_eur`` is what a bare array *would* have sold, and a
    # dashboard tile reading "sold to grid" was pointing at it because nothing
    # else was published. These two are the meter: measured volume, at the price
    # recorded for each interval, battery-sourced export included. They are
    # outside the decomposition identity above and are never addends of it.
    "realised_metered_export_kwh",
    "realised_metered_export_revenue_eur",
    "accounting_basis",
    "accounting_reconciliation_error_eur",
    "accounting_unavailable_reason",
    "decision_advantage_eur",
    "advantage_cash_eur",
    "advantage_basis",
    "comparator_model",
    "today_interval_value_eur",
    "tomorrow_interval_value_eur",
    "day_split_basis",
    "stored_energy_marginal_value_eur_kwh",
    "marginal_value_basis",
    "marginal_value_unavailable_reason",
    "terminal_edge_value_eur_kwh",
    "next_planned_charge_price_eur_kwh",
    "current_import_price_eur_kwh",
    "current_export_price_eur_kwh",
    "stored_energy_kwh",
    "horizon_from",
    "horizon_to",
    "horizon_intervals",
    "actionable_intervals",
    "tomorrow_prices_known",
    "lp_sealed_days",
    "sealed_days",
    "sealed_through",
    "unavailable_reason",
)


def _economic_value_payload(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return this refresh's Economic Value payload, or an empty dict."""
    try:
        return coordinator.economic_value()
    except Exception:  # pragma: no cover - the entity must never take the refresh
        _LOGGER.debug("Economic value could not be summarised", exc_info=True)
        return {}


def _economic_value_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the realised net value of the LP ledger, in EUR (#1135).

    Under LP steering this is the sum of the sealed days' ``realized_eur`` from
    the accounting start on -- the numerator ``battery_roi`` divides by the net
    investment -- and ``None`` with ``unavailable_reason`` while no day is sealed.
    Outside LP steering the state is ``None``.

    **``None`` and ``0.00`` are different answers here.** ``None`` means no sealed
    day exists yet (or LP is not steering). ``0.00`` is a real result: sealed days
    whose realised value sums to zero. Suppressing it into ``unknown`` would be as
    dishonest as rendering missing data as zero.
    """
    payload = _economic_value_payload(coordinator)
    if not payload.get("available"):
        return None
    state = payload.get("state")
    return state if isinstance(state, (int, float)) else None


def _economic_value_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the audit trail for the state above.

    Flat where a Mushroom card reads it, nested where a person auditing the number
    does. Gated on the same predicate as the state, so the two can never describe
    different refreshes -- and on an unavailable refresh the reason is still
    published, because "why is this unknown" is the question a reader has.
    """
    payload = _economic_value_payload(coordinator)
    if not payload:
        return {}
    lp_ledger = coordinator.lp_plan_view() is not None
    attributes: dict[str, Any] = {
        "basis": ACCOUNTING_BASIS_LP if lp_ledger else _ECONOMIC_VALUE_BASIS,
        "plan_source": PLAN_SOURCE_LP if lp_ledger else None,
    }
    if not payload.get("available") and not lp_ledger:
        attributes["unavailable_reason"] = payload.get("unavailable_reason")
        return attributes
    accounting = payload.get("today_accounting")
    if isinstance(accounting, dict):
        # **Flattened by projection, not by a second derivation.** The nested block
        # stays alongside, carrying the interval partition, the two ends of the
        # position and the provenance of the opening valuation -- so a reader who
        # wants to check the identity can, and a card that only wants five numbers
        # does not have to walk into it.
        for name in (
            "realised_today_eur",
            "in_progress_interval_eur",
            "remaining_expected_today_eur",
            "forecast_revaluation_eur",
            "total_economic_value_today_eur",
            # beta.53, projected on the same terms and from the same block, so the
            # decomposition and the position it sits beside describe one day.
            "realised_self_consumption_value_eur",
            "realised_export_value_eur",
            "realised_load_shifting_value_eur",
            "realised_energy_value_eur",
            "decomposition_unavailable_reason",
            "counterfactual_intervals_missing_sell_price",
            # beta.56, projected from the same block on the same terms.
            "realised_metered_export_kwh",
            "realised_metered_export_revenue_eur",
        ):
            payload[name] = accounting.get(name)
        partition = accounting.get("partition")
        if isinstance(partition, dict):
            payload["in_progress_interval_index"] = partition.get("in_progress_index")
        payload["accounting_basis"] = accounting.get("accounting_basis")
        payload["accounting_reconciliation_error_eur"] = accounting.get(
            "reconciliation_error_eur"
        )
        payload["accounting_unavailable_reason"] = accounting.get("unavailable_reason")
        # **The caveat travels with the pair.** A measured volume at a possibly
        # reconstructed price is a different kind of number from a settled
        # invoice, and the distinction has to be readable where the figure is.
        payload["metered_export_rule"] = accounting.get("metered_export_rule")

    if lp_ledger:
        # Under the LP view the four realised figures come from the LP accounting
        # (``insight.net_today``, what ``ng_net_return_today`` shows), not from the
        # DP-derived block. Mapping; ``None`` stays ``None``, never 0.0:
        #   realised_export_value_eur           <- export_gain_eur
        #   realised_self_consumption_value_eur <- import_saving_eur
        #   realised_energy_value_eur           <- realized_eur (the net-return
        #                                          total, without SoC revaluation)
        #   realised_load_shifting_value_eur    <- None (no split in the LP basis)
        net = getattr(_insight(coordinator), "net_today", None)
        for name, field in (
            ("realised_export_value_eur", "export_gain_eur"),
            ("realised_self_consumption_value_eur", "import_saving_eur"),
            ("realised_energy_value_eur", "realized_eur"),
        ):
            payload[name] = _round(
                None if net is None else getattr(net, field), ECONOMIC_EUR_PRECISION
            )
        payload["realised_load_shifting_value_eur"] = None
        payload["decomposition_unavailable_reason"] = LP_NO_LOAD_SHIFTING_REASON

    for name in _ECONOMIC_VALUE_FLAT:
        if name in payload:
            attributes[name] = payload[name]
    for block in (
        "stored_value",
        "plan",
        "energy",
        "today",
        "tomorrow",
        "today_accounting",
    ):
        if isinstance(payload.get(block), dict):
            attributes[block] = payload[block]
    attributes["day_split_rule"] = payload.get("day_split_rule")
    if payload.get("metered_export_rule") is not None:
        attributes["metered_export_rule"] = payload["metered_export_rule"]
    attributes["accounting_rule"] = _ECONOMIC_VALUE_ACCOUNTING_BASIS
    attributes["figure_basis"] = _figure_basis(attributes)
    return attributes


def _figure_basis(attributes: dict[str, Any]) -> dict[str, str]:
    """Return the basis word for every euro figure published *at this entity*.

    **The basis map existed and the entity could not see it.** It lives in the
    ledger block, which reaches the diagnostics download and nothing else -- so an
    operator looking at this sensor saw a dozen adjacent euro attributes spanning
    cash, attribution, a planner valuation and a forecast, distinguished only by
    their names, on an entity Home Assistant labels ``MONETARY``. Adding a term to
    a cash total is then a matter of reading two attribute names and assuming.

    Projected from ``_basis_map`` rather than restated, so the entity and the
    download cannot disagree; the ``today_accounting.`` prefix is stripped because
    those five are flattened up to the top level here. A euro attribute with no
    entry is reported as such, which is a question a reader can act on -- unlike a
    silent omission, which reads as no caveat.
    """
    published = _basis_map()
    basis: dict[str, str] = {}
    for name in attributes:
        if not name.endswith("_eur") and not name.endswith("_eur_kwh"):
            continue
        word = published.get(name) or published.get(f"today_accounting.{name}")
        basis[name] = word or LEDGER_BASIS_UNCLASSIFIED
    return basis


def _battery_roi_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Return the percentage of the net investment recovered so far.

    ``None`` while no investment is configured, or before any day has been sealed.
    Both are named in ``unavailable_reason``: a recovery of zero and *not knowing*
    are different answers, and only one of them is a measurement.
    """
    payload = coordinator.battery_return(dt_util.now().date())
    if not payload.get("available"):
        return None
    value = payload.get("recovered_percent")
    return None if value is None else float(value)


def _battery_roi_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Return the return figure with its coverage and its price basis.

    **The basis travels with the number.** The import leg is all-in cash and the
    export leg is, on a stock configuration, a wholesale reconstruction -- so
    ``export_leg_is_cash`` and ``calculation_basis`` sit here beside the euro
    figures rather than in the diagnostics download, and the period the cumulative
    total actually covers is published rather than implied.
    """
    return coordinator.battery_return(dt_util.now().date())


def _realised_savings_value(key: str) -> Callable[[AlphaEmsCoordinator], float | None]:
    def value(coordinator: AlphaEmsCoordinator) -> float | None:
        reading = realised_savings(coordinator, key)
        return None if reading.value is None else round(reading.value, 2)

    return value


def _realised_savings_attributes(
    key: str,
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    value_fn = _realised_savings_value(key)

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        attrs = realised_savings_attributes(coordinator, key)
        return _with_value_reason(coordinator, key, attrs, value_fn)

    return attributes


def _net_return_after_wear_value(coordinator: AlphaEmsCoordinator) -> float | None:
    result = net_return_after_wear_reading(coordinator)
    return None if result.value is None else round(result.value, 2)


def _missing_days_attributes_of(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Finance-day gaps and figure-less rows; empty without a store."""
    try:
        rows = coordinator.finance_day_store.rows()
    except Exception:
        rows = []
    return {**missing_days_attributes(rows), **unfigured_days_attributes(rows)}


def _net_return_after_wear_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    result = net_return_after_wear_reading(coordinator)
    days = measured_sealed_days(coordinator) or ()
    # Flat attributes: the parts of the figure, never a nested mapping.
    parts = result.basis if isinstance(result.basis, dict) else {}
    rate_min, rate_max = sealed_wear_rate_range(days)
    attrs = {
        "basis": "import_saving + export_gain + wear",
        "baseline": NET_RETURN_BASELINE,
        "basis_note": _NET_RETURN_AFTER_WEAR_BASIS_NOTE,
        "wear_rate_min_eur_per_dc_kwh": rate_min,
        "wear_rate_max_eur_per_dc_kwh": rate_max,
        "import_saving_eur": parts.get("import_saving_eur"),
        "export_gain_eur": parts.get("export_gain_eur"),
        "wear_eur": parts.get("wear_eur"),
        "level": SAVINGS_LEVEL_AFTER_WEAR,
        "sealed_days": len(days),
        "period": result.period,
    }
    # ``cells`` (64 rows) stays out of the state attributes: entity contract,
    # at most 8 items per array attribute (O-0141, 525e161). The dashboard
    # reads the flat ``<scope>_<figure>`` attributes.
    attrs.update(
        {k: v for k, v in six_figures_attributes(coordinator).items() if k != "cells"}
    )
    attrs.update(_missing_days_attributes_of(coordinator))
    return _with_value_reason(
        coordinator, SENSOR_NET_RETURN_AFTER_WEAR, attrs, _net_return_after_wear_value
    )


def _payback_value(key: str) -> Callable[[AlphaEmsCoordinator], float | None]:
    def value(coordinator: AlphaEmsCoordinator) -> float | None:
        result = payback_reading(coordinator, key)
        return None if result.value is None else round(result.value, 2)

    return value


def _payback_attributes(key: str) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    value_fn = _payback_value(key)

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        return _with_control_state(
            coordinator,
            key,
            _with_value_reason(
                coordinator, key, payback_attributes(coordinator, key), value_fn
            ),
        )

    return attributes


def _payback_description(key: str, name: str, icon: str) -> AlphaEmsSensorDescription:
    return AlphaEmsSensorDescription(
        key=key,
        name=name,
        icon=icon,
        # Years, no device class: Home Assistant's duration class has no years.
        native_unit_of_measurement=UnitOfTime.YEARS,
        value_fn=_payback_value(key),
        attributes_fn=_payback_attributes(key),
    )


#: State of a payback sensor whose device has no realised-benefit source.
PAYBACK_NOT_APPLICABLE_SHADOW = "not_applicable_shadow"


def _payback_shadow_value(key: str) -> Callable[[AlphaEmsCoordinator], str | None]:
    def value(coordinator: AlphaEmsCoordinator) -> str | None:
        if payback_reading(coordinator, key).reason == REASON_NO_REALISED_SOURCE:
            return PAYBACK_NOT_APPLICABLE_SHADOW
        return None

    return value


def _with_control_state(
    coordinator: AlphaEmsCoordinator, key: str, attrs: dict[str, Any]
) -> dict[str, Any]:
    """Boiler only: ``control_state`` is ``shadow``, ``active`` or ``not_executed``.

    Permit off is ``shadow`` (same check as ``boiler_write``). With the permit on
    the writer outcome decides: ``active`` only for a written/unchanged last
    result, otherwise ``not_executed`` (also when the writer cannot be read). Only
    ``not_executed`` also carries ``control_reason`` and ``control_detail`` (the
    writer status and its detail, e.g. ``skipped`` / ``legionella_run``); an
    unreadable writer sets neither. The heat pump has no permit key, so it gets no
    control line.
    """
    if key == SENSOR_PAYBACK_BOILER:
        if entry_options(coordinator).get(CONF_PERMIT_BOILER) is not True:
            attrs["control_state"] = "shadow"
            return attrs
        try:
            status = boiler_control_status(
                coordinator.ems_shadow.boiler_write, "planned", "active"
            )
            state = "active" if status.state == "active" else "not_executed"
            if state == "not_executed":
                attrs["control_reason"] = status.reason
                attrs["control_detail"] = status.detail
        except Exception:
            state = "not_executed"
        attrs["control_state"] = state
    return attrs


def _payback_shadow_attributes(
    key: str,
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    value_fn = _payback_shadow_value(key)

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        attrs = payback_attributes(coordinator, key)
        if value_fn(coordinator) is None:
            return _with_control_state(
                coordinator,
                key,
                _with_value_reason(coordinator, key, attrs, value_fn),
            )
        _with_control_state(coordinator, key, attrs)
        # The state is the translated enum, so the machine reason is written
        # explicitly (``_with_value_reason`` only writes it for a None state).
        _write_reason(attrs, unavailable_reason(coordinator, key))
        attrs["status"] = PAYBACK_NOT_APPLICABLE_SHADOW
        return attrs

    return attributes


def _payback_shadow_description(
    key: str, name: str, icon: str
) -> AlphaEmsSensorDescription:
    """Enum variant: the state text is the entity translation, per HA language."""
    return AlphaEmsSensorDescription(
        key=key,
        name=name,
        icon=icon,
        device_class=SensorDeviceClass.ENUM,
        options=[PAYBACK_NOT_APPLICABLE_SHADOW],
        value_fn=_payback_shadow_value(key),
        attributes_fn=_payback_shadow_attributes(key),
    )


#: Payback per device; created only for a device with a configured amount.
PAYBACK_DEVICE_SENSORS: dict[str, AlphaEmsSensorDescription] = {
    "battery": _payback_description(
        SENSOR_PAYBACK_BATTERY, "Payback battery", "mdi:battery-clock"
    ),
    "boiler": _payback_description(
        SENSOR_PAYBACK_BOILER, "Payback boiler", "mdi:water-boiler"
    ),
    "pv": _payback_description(
        SENSOR_PAYBACK_PV, "Payback solar panels", "mdi:solar-power"
    ),
    "heat_pump": _payback_description(
        SENSOR_PAYBACK_HEAT_PUMP, "Payback heat pump", "mdi:heat-pump"
    ),
}

#: Enum variants for the devices that can lack a realised-benefit source.
PAYBACK_SHADOW_SENSORS: dict[str, AlphaEmsSensorDescription] = {
    "boiler": _payback_shadow_description(
        SENSOR_PAYBACK_BOILER, "Payback boiler", "mdi:water-boiler"
    ),
    "heat_pump": _payback_shadow_description(
        SENSOR_PAYBACK_HEAT_PUMP, "Payback heat pump", "mdi:heat-pump"
    ),
}


def _payback_descriptions(
    coordinator: AlphaEmsCoordinator,
) -> tuple[AlphaEmsSensorDescription, ...]:
    """The per-device payback sensors of the devices with a known amount.

    A device without a realised-benefit source gets the enum variant; the
    choice is made at call time, so a source registered later switches back.
    """
    amounts = device_investments(coordinator)
    measured = sensor_provider.measured_return_devices()
    return tuple(
        PAYBACK_SHADOW_SENSORS[device]
        if device in PAYBACK_SHADOW_SENSORS and device not in measured
        else description
        for device, description in PAYBACK_DEVICE_SENSORS.items()
        if amounts.get(device) is not None and amounts[device] > 0
    )


def _payback_total_possible(
    payback: tuple[AlphaEmsSensorDescription, ...],
) -> bool:
    """True when at least two created device sensors have a measured return.

    The total only sums devices with a realised-benefit source (the others are
    listed in ``devices_without_measured_return``), so it is created only when
    two such devices have an investment. The set is read at call time.
    """
    measured = sensor_provider.measured_return_devices()
    return (
        sum(
            1
            for device, description in PAYBACK_DEVICE_SENSORS.items()
            if description.key in {p.key for p in payback} and device in measured
        )
        >= 2
    )


#: The total payback is created only when at least two devices have both an
#: investment amount and a measured-return source (see above).
PAYBACK_TOTAL_SENSOR = _payback_description(
    SENSOR_PAYBACK_TOTAL, "Payback total", "mdi:timer-sand"
)
#: Removed silently (no repair notice) when the total is not created.
_PAYBACK_TOTAL_REMOVAL_KEYS: frozenset[str] = frozenset({SENSOR_PAYBACK_TOTAL})


SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    AlphaEmsSensorDescription(
        key=SENSOR_EXPECTED_LOAD_TODAY,
        name="Expected House Load Today",
        icon="mdi:home-lightning-bolt",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # No state_class: this is a forecast, and long-term statistics or an
        # Energy dashboard entry built on a prediction would be misleading.
        value_fn=_today_value,
        attributes_fn=_today_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EXPECTED_LOAD_TOMORROW,
        name="Expected House Load Tomorrow",
        icon="mdi:home-clock",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_tomorrow_value,
        attributes_fn=_tomorrow_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_EFFICIENCY,
        name="Battery efficiency",
        icon="mdi:battery-sync",
        # The English name decides the entity id on every language.
        translation_key=SENSOR_BATTERY_EFFICIENCY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_battery_efficiency_value,
        attributes_fn=_battery_efficiency_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_OWNER,
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Battery Owner",
        icon="mdi:account-switch",
        # Enum without a state class, like the recommendation. The English name
        # decides the entity id; the translation carries states only.
        device_class=SensorDeviceClass.ENUM,
        options=list(BATTERY_OWNER_OPTIONS),
        translation_key=SENSOR_BATTERY_OWNER,
        value_fn=_battery_owner_value,
        attributes_fn=_battery_owner_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_GRID_CHARGED_TODAY,
        name="Battery Grid Charged Today",
        icon="mdi:transmission-tower-import",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # No state class: an estimate that can be restated while the day runs.
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_battery_grid_charged_today,
        attributes_fn=_charge_split_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_PV_CHARGED_TODAY,
        name="Battery PV Charged Today",
        icon="mdi:solar-power",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_battery_pv_charged_today,
        attributes_fn=_charge_split_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_CAMPAIGN_STARTS_TODAY,
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Campaign Starts Today",
        icon="mdi:counter",
        # A day counter that resets at local midnight; no state class, because
        # the value is derived from a bounded ring and is not a running total.
        value_fn=_campaign_starts_today_value,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_PLANNED_POWER,
        name="Planned Battery Power",
        icon="mdi:transmission-tower",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        # No device class, for the same reason ``Forecast Error Yesterday`` has
        # none: this is a signed quantity, and SensorDeviceClass.POWER would
        # invite it into dashboards that assume a physical measurement rather
        # than an intention.
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_planned_power_value,
        attributes_fn=_planned_power_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_USABLE_ENERGY,
        name="Usable Battery Energy",
        icon="mdi:battery-charging-medium",
        # Stored energy, which is exactly what ENERGY_STORAGE describes -- and
        # deliberately not ENERGY, which would offer a reserve figure to the
        # Energy dashboard as though it were consumption.
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_usable_energy_value,
        attributes_fn=_usable_energy_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_ECONOMIC_ACTION,
        name="Economic Action",
        icon="mdi:cash-clock",
        # An enum, like Battery Recommendation and Control State, and for the
        # same reason: it is categorical, so a long-term statistic over it would
        # mean nothing.
        device_class=SensorDeviceClass.ENUM,
        options=list(ECONOMIC_ACTION_OPTIONS),
        value_fn=_economic_action_value,
        attributes_fn=_economic_action_attributes,
        activity_fn=_economic_activity,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NEXT_PLANNED_ACTION,
        name="Next Planned Action",
        icon="mdi:calendar-clock",
        # The same enum as the action beside it. Deliberately: a user comparing
        # "now" against "next" is comparing two answers to the same question, and
        # two vocabularies would make that comparison harder than it is.
        device_class=SensorDeviceClass.ENUM,
        options=list(ECONOMIC_ACTION_OPTIONS),
        value_fn=_next_planned_action_value,
        attributes_fn=_next_planned_action_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_MINIMUM_SOC_FORECAST,
        name="Minimum SoC Forecast",
        icon="mdi:battery-arrow-down",
        # An instant, not a measurement: no state class and no unit.
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_minimum_soc_forecast_value,
        attributes_fn=_minimum_soc_forecast_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EV_DECISION_REASON,
        name="EV Decision Reason",
        icon="mdi:help-circle-outline",
        device_class=SensorDeviceClass.ENUM,
        options=list(EV_DECISION_REASONS),
        translation_key=SENSOR_EV_DECISION_REASON,
        value_fn=_ev_decision_reason_value,
        attributes_fn=_ev_decision_reason_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EV_STATUS,
        name="EV Status",
        icon="mdi:ev-station",
        device_class=SensorDeviceClass.ENUM,
        options=list(EV_STATUS_STATES),
        translation_key=SENSOR_EV_STATUS,
        value_fn=_ev_status_value,
        attributes_fn=_ev_status_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_LP_PLAN_SERIES,
        name="LP Plan Series",
        icon="mdi:chart-timeline-variant",
        # The state is a count of quarters; no unit, and no state class so it is
        # not turned into long-term statistics.
        value_fn=_lp_plan_series_value,
        attributes_fn=_lp_plan_series_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_IMPORT_PRICE,
        name="Import Price",
        icon="mdi:transmission-tower-import",
        # No MONETARY device class: it only accepts a bare currency unit, and
        # this unit is currency per kWh (see ``native_unit_of_measurement``).
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_import_price_value,
        attributes_fn=_import_price_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EXPORT_PRICE,
        name="Export Price",
        icon="mdi:transmission-tower-export",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_export_price_value,
        attributes_fn=_export_price_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_HOUSE_LOAD_POWER,
        name="House Load Power",
        icon="mdi:home-lightning-bolt",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        value_fn=_house_load_power_value,
        attributes_fn=_mirror_attributes("house_load_entity", _UNSIGNED_SIGN),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_SOLAR_POWER,
        name="Solar Power",
        icon="mdi:solar-power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        value_fn=_solar_power_value,
        attributes_fn=_mirror_attributes("pv_power_entity", _UNSIGNED_SIGN),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_GRID_POWER,
        name="Grid Power",
        icon="mdi:transmission-tower",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        value_fn=_grid_power_value,
        attributes_fn=_mirror_attributes("grid_power_entity", _GRID_SIGN),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_POWER,
        name="Battery Power",
        icon="mdi:battery-charging",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        value_fn=_battery_power_value,
        attributes_fn=_mirror_attributes("battery_power_entity", _BATTERY_SIGN),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_SOC,
        name="Battery SoC",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=_battery_soc_value,
        attributes_fn=_mirror_attributes("battery_soc_entity", _UNSIGNED_SIGN),
    ),
    # No device_class and no state_class: never an Energy dashboard source and never
    # written to long-term statistics. Resets with the in-memory accumulator.
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_THROUGHPUT,
        name="Battery Throughput",
        icon="mdi:battery-sync",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_ng_throughput_today,
        attributes_fn=_battery_throughput_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_CONTROL_STATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key=SENSOR_CONTROL_STATE,
        name="Control State",
        icon="mdi:shield-check-outline",
        # An enum, like the battery recommendation, and for the same reason: it
        # is categorical, so Home Assistant should record it as one. No state
        # class, because a long-term statistic over a category means nothing.
        device_class=SensorDeviceClass.ENUM,
        options=list(CONTROL_STATE_OPTIONS),
        value_fn=_control_state_value,
        attributes_fn=_control_state_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_ECONOMIC_VALUE,
        name="Economic Value",
        # Duplicate of ``net_return_after_wear``: disabled by default (#5314).
        entity_registry_enabled_default=False,
        icon="mdi:cash-clock",
        # **The integration's first monetary entity.** ``MONETARY`` with no state
        # class: Home Assistant pairs that device class with ``TOTAL``, and this is
        # neither a total nor a measurement -- it is a forecast over a rolling
        # horizon, which is exactly the case the forecast sensors above decline a
        # state class for. A long-term statistic over it would average a number
        # whose horizon shrinks through the day.
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        value_fn=_economic_value_value,
        attributes_fn=_economic_value_attributes,
        # Its two largest nested blocks stay out of the recorder (#531).
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_BATTERY_ROI,
        name="Battery Return",
        icon="mdi:cash-refund",
        native_unit_of_measurement=PERCENTAGE,
        # **A percentage, so Economic Value stays the only EUR-valued state.** No
        # state class: this rises monotonically only while the battery is earning,
        # falls on a day it did not, and its denominator changes the moment an
        # operator corrects a subsidy -- none of which a long-term statistic
        # describes usefully.
        value_fn=_battery_roi_value,
        attributes_fn=_battery_roi_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_SAVINGS_VS_NO_BATTERY,
        name="Savings versus no battery",
        icon="mdi:piggy-bank",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        # Running total over the sealed days of the measured ledger. It can fall
        # when the oldest sealed day ages out, so no state class.
        value_fn=_realised_savings_value(SENSOR_SAVINGS_VS_NO_BATTERY),
        attributes_fn=_realised_savings_attributes(SENSOR_SAVINGS_VS_NO_BATTERY),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_SAVINGS_VS_SELF_CONSUMPTION,
        name="Savings versus self-consumption",
        icon="mdi:piggy-bank-outline",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        value_fn=_realised_savings_value(SENSOR_SAVINGS_VS_SELF_CONSUMPTION),
        attributes_fn=_realised_savings_attributes(SENSOR_SAVINGS_VS_SELF_CONSUMPTION),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NET_RETURN_AFTER_WEAR,
        name="Net return after wear",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        # Over the sealed days kept, so it can fall when the oldest day ages out.
        value_fn=_net_return_after_wear_value,
        attributes_fn=_net_return_after_wear_attributes,
        # Bulky six-figure reason and gap text stays live-only (#5660).
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_NEXT_ACTION,
        name="Next action",
        icon="mdi:battery-sync",
        device_class=SensorDeviceClass.ENUM,
        translation_key=SENSOR_NG_NEXT_ACTION,
        options=list(NG_ACTION_OPTIONS),
        value_fn=_ng_next_action_value,
        attributes_fn=_ng_next_action_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_DECISION_REASON,
        name="Decision reason",
        icon="mdi:comment-question-outline",
        device_class=SensorDeviceClass.ENUM,
        translation_key=SENSOR_NG_DECISION_REASON,
        options=list(REASON_KEYS),
        value_fn=_ng_reason_value,
        attributes_fn=_ng_reason_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_DECISION_EXPLANATION,
        name="Decision explanation",
        icon="mdi:text-box-search-outline",
        value_fn=_ng_decision_explanation_value,
        attributes_fn=_ng_decision_explanation_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_PLAN_HORIZON,
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Plan horizon",
        icon="mdi:timeline-clock-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=_ng_field("plan_horizon_h"),
        attributes_fn=_ng_plan_horizon_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_PLAN_NET_COST,
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Plan net cost",
        icon="mdi:cash-clock",
        # No state class: a forecast over a moving horizon, like Economic Value.
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        value_fn=_ng_field("plan_net_cost_eur"),
        translation_key=SENSOR_NG_PLAN_NET_COST,
        # Attribute values are translation keys: ``state_attributes`` in the
        # translation files holds the en/nl text for the sign and the
        # excluded terminal value.
        attributes_fn=lambda _coordinator: {
            "sign": "positive_is_cost",
            "excludes": "terminal_value",
        },
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_SOLVE_TIME,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        name="Solve time",
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_ng_field("solve_time_ms"),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_ACTIVE_STRATEGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Active strategy",
        icon="mdi:strategy",
        device_class=SensorDeviceClass.ENUM,
        translation_key=SENSOR_NG_ACTIVE_STRATEGY,
        options=list(NG_STRATEGY_OPTIONS),
        value_fn=_ng_enum("active_strategy", NG_STRATEGY_OPTIONS),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_FALLBACK_REASON,
        entity_category=EntityCategory.DIAGNOSTIC,
        name="Fallback reason",
        icon="mdi:alert-outline",
        device_class=SensorDeviceClass.ENUM,
        translation_key=SENSOR_NG_FALLBACK_REASON,
        options=list(NG_FALLBACK_REASON_OPTIONS),
        value_fn=_ng_fallback_reason_value,
        attributes_fn=_ng_fallback_reason_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_SYSTEM_STATUS,
        name="System status",
        icon="mdi:heart-pulse",
        device_class=SensorDeviceClass.ENUM,
        # The name is translated, but the entity id stays English on every
        # instance: ``AlphaEmsSensor.suggested_object_id`` pins it, because the
        # dashboard refers to ``sensor.alpha_ems_system_status``.
        translation_key=SENSOR_SYSTEM_STATUS,
        options=list(SYSTEM_STATUS_OPTIONS),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_system_status,
        attributes_fn=_system_status_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_NET_RETURN_TODAY,
        name="Net return today",
        icon="mdi:cash-plus",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        state_class=SensorStateClass.TOTAL,
        value_fn=_ng_field("net_today_eur"),
        attributes_fn=_ng_net_return_attributes("net_today"),
        last_reset_fn=_ng_last_reset(False),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_NET_RETURN_MONTH,
        name="Net return this month",
        icon="mdi:cash-plus",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        state_class=SensorStateClass.TOTAL,
        value_fn=_ng_field("net_month_eur"),
        attributes_fn=_ng_net_return_attributes("net_month"),
        last_reset_fn=_ng_last_reset(True),
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_NET_RETURN_WEEK,
        name="Net return this week",
        icon="mdi:cash-plus",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        state_class=SensorStateClass.TOTAL,
        value_fn=_ng_field("net_week_eur"),
        attributes_fn=_ng_net_return_attributes("net_week"),
        last_reset_fn=_ng_last_reset("week"),
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_NET_RETURN_YEAR,
        name="Net return this year",
        icon="mdi:cash-plus",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        state_class=SensorStateClass.TOTAL,
        value_fn=_ng_field("net_year_eur"),
        attributes_fn=_ng_net_return_attributes("net_year"),
        last_reset_fn=_ng_last_reset("year"),
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_START_ADVICE_TIME,
        name="Start advice",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_ng_field("start_advice_at"),
        attributes_fn=_ng_start_advice_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_TARIFFS_UPDATED,
        name="Tariffs updated",
        icon="mdi:update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_ng_tariffs_updated,
        attributes_fn=_ng_tariffs_updated_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_NG_EQUIVALENT_CYCLES_TODAY,
        name="Equivalent cycles today",
        icon="mdi:battery-sync-outline",
        native_unit_of_measurement="cycles",
        state_class=SensorStateClass.TOTAL,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_ng_equivalent_cycles_today,
        attributes_fn=_ng_cycles_reason_attributes,
        last_reset_fn=_ng_last_reset(False),
    ),
)

#: Created only with ``ev_shadow_joint_enabled``; unavailable unless the shadow
#: joint result is ``ok``. No dashboard references it.
DESTINATION_SENSOR = AlphaEmsSensorDescription(
    key=SENSOR_NG_DESTINATION_EXPLANATION,
    name="Destination explanation",
    # Duplicate of the EV status sensors: disabled by default (#5314).
    entity_registry_enabled_default=False,
    icon="mdi:call-split",
    value_fn=_destination_value,
    attributes_fn=_destination_attributes,
    available_fn=_destination_available,
    unrecorded=True,
)

# Created only while EV planning is enabled; otherwise they would stay unknown.
EV_PLAN_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    AlphaEmsSensorDescription(
        key=SENSOR_EV_CHARGE_PLAN,
        name="EV Charge Plan",
        icon="mdi:ev-station",
        # An instant, not a measurement: no state class and no unit.
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_ev_charge_plan_value,
        attributes_fn=_ev_charge_plan_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
        name="EV Expected SoC at Departure",
        icon="mdi:battery-charging-high",
        native_unit_of_measurement=PERCENTAGE,
        value_fn=_ev_expected_soc_value,
        attributes_fn=_ev_expected_soc_attributes,
        unrecorded=True,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EV_EXPECTED_COST,
        name="EV Expected Cost",
        icon="mdi:currency-eur",
        native_unit_of_measurement=CURRENCY_EURO,
        value_fn=_ev_expected_cost_value,
        attributes_fn=_ev_expected_cost_attributes,
        unrecorded=True,
    ),
)


def _trend_quantity(
    coordinator: AlphaEmsCoordinator, quantity: str
) -> tuple[str | None, dict[str, Any]]:
    """Return the active forecaster id and the per-forecaster trend of ``quantity``.

    The active id falls back to the only forecaster with data. Both are empty
    when the coordinator has no trend (or a broken one): a sensor never raises.
    """
    trend = getattr(coordinator, "forecast_error_trend", None)
    if trend is None:
        return None, {}
    try:
        summary = trend.summary(dt_util.now())
    except Exception:
        return None, {}
    per = summary.get("quantities", {}).get(quantity, {})
    active = summary.get("active", {}).get(quantity)
    if active not in per and len(per) == 1:
        active = next(iter(per))
    return active, per


def _trend_value(quantity: str) -> Callable[[AlphaEmsCoordinator], float | None]:
    """MAE of the active forecaster over the 7-day window, ``None`` without data.

    The window holds only the stored days inside the last 7; the ``days`` and
    ``span_days`` attributes of the ``7d`` window say how many that are.
    """

    def value(coordinator: AlphaEmsCoordinator) -> float | None:
        active, per = _trend_quantity(coordinator, quantity)
        window = (per.get(active) or {}).get("7d")
        return None if not window else round(window["mae"], 3)

    return value


def _trend_window(window: dict[str, Any] | None) -> dict[str, Any] | None:
    if not window:
        return None
    bias = window.get("bias_pct")
    return {
        "mae_kwh": round(window["mae"], 3),
        "bias_pct": None if bias is None else round(bias, 1),
        "samples": window["n"],
        "days": window.get("days"),
        "span_days": window.get("span_days"),
        "days_excluded_other_basis": window.get("days_excluded_other_basis"),
    }


def _trend_attributes(
    quantity: str,
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    """Bounded per-forecaster 24 h / 7 d / 30 d values and the weekly trend."""

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        active, per = _trend_quantity(coordinator, quantity)
        forecasters: dict[str, Any] = {}
        for fid, entry in per.items():
            forecasters[fid] = {
                "24h": _trend_window(entry["24h"]),
                "7d": _trend_window(entry["7d"]),
                "30d": _trend_window(entry["30d"]),
                "weekly": [
                    {
                        "week": row["week"],
                        "mae_kwh": round(row["mae"], 3),
                        "bias_pct": (
                            None
                            if row["bias_pct"] is None
                            else round(row["bias_pct"], 1)
                        ),
                        "samples": row["n"],
                    }
                    for row in entry["weekly"][-MAX_WEEKS:]
                ],
            }
        return {"active_forecaster": active, "forecasters": forecasters}

    return attributes


def _trend_sensor(quantity: str, name: str) -> AlphaEmsSensorDescription:
    return AlphaEmsSensorDescription(
        key=f"forecast_error_trend_{quantity}",
        name=name,
        icon="mdi:chart-line-variant",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        # Load and PV trends are technical; COP stays enabled.
        entity_registry_enabled_default=quantity not in ("load", "pv"),
        value_fn=_trend_value(quantity),
        attributes_fn=_trend_attributes(quantity),
    )


FORECAST_ERROR_TREND_SENSORS: tuple[AlphaEmsSensorDescription, ...] = tuple(
    _trend_sensor(q, f"{label} forecast error trend")
    for q, label in zip(TREND_QUANTITIES, ("Load", "PV", "COP"), strict=True)
)


def _trend_descriptions(
    options: dict[str, Any],
) -> tuple[AlphaEmsSensorDescription, ...]:
    """The trend sensors to register: COP only with airco planning enabled.

    COP samples come only from the airco role, so without airco planning the
    COP trend sensor would never have data. Load and PV always register.
    """
    airco = options.get(CONF_AIRCO_PLANNING_ENABLED, False) is True
    return tuple(
        d for d in FORECAST_ERROR_TREND_SENSORS if airco or not d.key.endswith("_cop")
    )


def _expectation_field(
    field: str, component: str | None = None
) -> Callable[[AlphaEmsCoordinator], float | None]:
    """Build a value function over one field of today's central expectation.

    Read only: the figure is the plan's remaining part of today, exactly as
    ``plan_view.expectation`` holds it, with no recomputation. ``component``
    selects an entry of ``components_kwh``; an absent component reads ``None``.
    """

    def value(coordinator: AlphaEmsCoordinator) -> float | None:
        day = _expectation_day_or_forecast(coordinator, 0)
        if day is None:
            return None
        if component is None:
            return _round(getattr(day, field))
        raw = day.components_kwh.get(component)
        return None if raw is None else _round(raw)

    return value


_COMPONENT_REASON_KEYS = {"boiler": SENSOR_EXPECTED_BOILER, "ev": SENSOR_EXPECTED_EV}


def _component_reason(
    coordinator: AlphaEmsCoordinator,
    field: str,
    component: str | None,
    attrs: dict[str, Any],
) -> dict[str, Any]:
    """Add the reason of the boiler and EV need sensors while they are unknown."""
    key = _COMPONENT_REASON_KEYS.get(component or "")
    if key is None:
        return attrs
    attrs = _with_value_reason(
        coordinator, key, attrs, _expectation_field(field, component)
    )
    if component == "ev" and attrs.get("unavailable_reason") == REASON_NOT_PLANNED:
        _mark_ev_shadow_only(coordinator, attrs)
    return attrs


def _mark_ev_shadow_only(
    coordinator: AlphaEmsCoordinator, attrs: dict[str, Any]
) -> None:
    """Say ``ev_shadow_only`` while EV is planned in the shadow stage only.

    Runs only after the reason is ``not_planned`` (EV configured, no live
    value). The state stays unknown; the shadow total is an attribute. A total
    of 0 keeps ``not_planned``.
    """
    try:
        stage = ev_options(coordinator).get(
            CONF_EV_CONTROL_STAGE, DEFAULT_EV_CONTROL_STAGE
        )
        view = _ev_view(coordinator)
        total = None if view is None else view.total_kwh
    except Exception:  # an attribute never breaks the sensor
        return
    if stage != EV_CONTROL_STAGE_SHADOW or total is None or total <= 0:
        return
    _write_reason(attrs, reason_payload(REASON_EV_SHADOW_ONLY))
    attrs["shadow_planned_kwh"] = _round(total)


def _boiler_legionella_in_horizon(coordinator: AlphaEmsCoordinator) -> bool:
    """True while the boiler plan carries the legionella run of its due day."""
    from .ems_runner import boiler_legionella_due_in_horizon

    try:
        return boiler_legionella_due_in_horizon(coordinator, entry_options(coordinator))
    except Exception:  # an attribute never breaks the sensor
        return False


def _boiler_actual_kwh_today(coordinator: AlphaEmsCoordinator) -> float | None:
    """Boiler energy measured today from the boiler role's quarter series.

    ``None`` when no boiler role is mapped or it has no reading yet today.
    """
    try:
        record = coordinator.store.days.get(dt_util.now().date())
        series = None if record is None else record.role_kwh.get("boiler")
        values = [v for v in (series or ()) if v is not None]
    except Exception:  # an attribute never breaks the sensor
        return None
    return _round(sum(values)) if values else None


def _boiler_plan_rows(coordinator: AlphaEmsCoordinator) -> list[dict[str, Any]]:
    """Heat-up windows of the boiler plan for today and tomorrow.

    One row per run of planned quarters: local start and end, the modelled
    temperature before and after (from the current reading), the energy, its
    mean import price and the reason (``legionella``, ``sun`` or ``cheap_hour``).
    Display only; empty without a plan or a boiler row in it.
    """
    from .ems.assets.boiler_buffer import step_temperature
    from .ems_runner import boiler_from_options

    view = coordinator.display_plan_view()
    loads = getattr(getattr(view, "plan", None), "loads", None)
    kw = loads.get("boiler_buffer") if isinstance(loads, dict) else None
    if view is None or not kw:
        return []
    inputs = boiler_from_options(coordinator, entry_options(coordinator), len(kw))
    h = view.step_h
    modelled = getattr(view, "modelled_price", ())
    now = dt_util.now()
    today = now.date()
    temp = None if inputs is None else inputs.start_temp_c
    rows: list[dict[str, Any]] = []
    run: dict[str, Any] | None = None
    for k, power in enumerate(kw):
        start = dt_util.as_local(view.anchor + timedelta(hours=h * k))
        end = start + timedelta(hours=h)
        before = temp
        if temp is not None and inputs is not None and k < len(inputs.draw_kwh_th):
            # Same step formula as the LP (element steps at efficiency 1.0, learned
            # heat-pump rate); the clamp is a last display guard only.
            temp = min(
                step_temperature(inputs, k, temp, power, h),
                inputs.t_max_c + BOILER_DISPLAY_GUARD_K,
            )
        else:
            temp = None
        # A quarter with a modelled price is not shown as heating (display only).
        heating = power > 0.05 and end > now and not (k < len(modelled) and modelled[k])
        if run is not None and (not heating or start != run["end_dt"]):
            rows.append(run)
            run = None
        if not heating:
            continue
        kwh = power * h
        sun = view.pv_kwh[k] >= view.load_kwh[k] if k < len(view.pv_kwh) else False
        if run is None:
            run = {
                "start_dt": start,
                "from_c": before,
                "kwh": 0.0,
                "cost": 0.0,
                "sun": 0,
                "steps": 0,
                "max_c": None,
            }
        run.update(end_dt=end, to_c=temp)
        run["kwh"] += kwh
        run["cost"] += kwh * view.import_price[k]
        run["sun"] += 1 if sun else 0
        run["steps"] += 1
        if temp is not None:
            run["max_c"] = max(temp, run["max_c"] or temp)
    if run is not None:
        rows.append(run)
    limit = None if inputs is None else inputs.legionella_min_c
    out: list[dict[str, Any]] = []
    for r in rows:
        offset = (r["start_dt"].date() - today).days
        if offset not in (0, 1):
            continue
        if limit is not None and r["max_c"] is not None and r["max_c"] >= limit - 0.5:
            reason = "legionella"
        elif r["sun"] * 2 >= r["steps"]:
            reason = "sun"
        else:
            reason = "cheap_hour"
        out.append(
            {
                "day": "today" if offset == 0 else "tomorrow",
                "start": r["start_dt"].strftime("%H:%M"),
                "end": r["end_dt"].strftime("%H:%M"),
                "from_c": None if r["from_c"] is None else round(r["from_c"], 1),
                "to_c": None if r["to_c"] is None else round(r["to_c"], 1),
                "kwh": round(r["kwh"], 3),
                "price_eur_kwh": round(r["cost"] / r["kwh"], PRICE_SENSOR_PRECISION),
                "reason": reason,
            }
        )
    return out


def _boiler_plan_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Plan rows and the measured energy of today for the boiler card (#3238)."""
    try:
        rows = _boiler_plan_rows(coordinator)
    except Exception:  # an attribute never breaks the sensor
        rows = []
    attrs: dict[str, Any] = {
        "plan_rows": rows,
        "actual_kwh_today": _boiler_actual_kwh_today(coordinator),
    }
    attrs.update(_boiler_modelled_attributes(coordinator))
    return attrs


def _boiler_modelled_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Quarters with a modelled price and the boiler energy left out for them.

    Per day (``today``, ``tomorrow``); ``None`` for a day without a plan. A day
    whose quarters are all modelled shows 0.0 kWh in the state, not ``None``.
    """
    quarters: dict[str, int | None] = {"today": None, "tomorrow": None}
    excluded: dict[str, float | None] = {"today": None, "tomorrow": None}
    try:
        for offset, name in ((0, "today"), (1, "tomorrow")):
            day = _expectation_day_or_forecast(coordinator, offset)
            if day is None:
                continue
            quarters[name] = getattr(day, "modelled_quarters", 0)
            excluded[name] = _round(getattr(day, "boiler_kwh_excluded_modelled", 0.0))
    except Exception:  # an attribute never breaks the sensor
        pass
    if all(v is None for v in quarters.values()):
        return {}
    return {
        "modelled_price_quarters": quarters,
        "boiler_kwh_excluded_modelled": excluded,
    }


def _expectation_attributes(
    field: str, component: str | None = None
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    """Say what the state covers and give tomorrow's figure beside it."""

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        attrs = _expectation_attributes_base(coordinator)
        if component == "boiler" and _boiler_legionella_in_horizon(coordinator):
            attrs["heat_up_reason"] = BOILER_HEAT_UP_REASON_LEGIONELLA
        if component == "boiler":
            attrs.update(_boiler_plan_attributes(coordinator))
        return attrs

    def _expectation_attributes_base(
        coordinator: AlphaEmsCoordinator,
    ) -> dict[str, Any]:
        tomorrow = _expectation_day_or_forecast(coordinator, 1)
        if tomorrow is None:
            return _component_reason(coordinator, field, component, {})
        if component is None:
            raw = getattr(tomorrow, field)
        else:
            raw = tomorrow.components_kwh.get(component)
        return _component_reason(
            coordinator,
            field,
            component,
            {
                "covers": "plan_remaining_today",
                "tomorrow_kwh": None if raw is None else _round(raw),
            },
        )

    return attributes


def _expectation_sensor(
    key: str, name: str, icon: str, field: str, component: str | None = None
) -> AlphaEmsSensorDescription:
    return AlphaEmsSensorDescription(
        key=key,
        name=name,
        icon=icon,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_expectation_field(field, component),
        attributes_fn=_expectation_attributes(field, component),
        unrecorded=True,
    )


def _base_today_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Baseline load of today without EV: measured so far plus the remainder.

    Plan independent: read from the learned forecast only. The baseline
    already excludes the EV sessions, and is ``None`` while not publishable.
    """
    forecast = coordinator.today_forecast
    if forecast is None or forecast.forecast_total_kwh is None:
        return None
    return _round(forecast.forecast_total_kwh)


def _base_tomorrow_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Baseline load forecast of tomorrow without EV, plan independent."""
    forecast = coordinator.tomorrow_forecast
    if forecast is None or not forecast.available:
        return None
    return _round(forecast.total_kwh)


def _base_attributes(
    value_fn: Callable[[AlphaEmsCoordinator], float | None], tomorrow: bool
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        value = value_fn(coordinator)
        if value is None:
            return {}
        forecast = (
            coordinator.tomorrow_forecast
            if tomorrow
            else (coordinator.data or {}).get("today_baseline")
        )
        return {
            "base_kwh": value,
            "source": "learned_baseline",
            "model_days": None if forecast is None else forecast.source_days,
            **_scope_attributes("learned_baseline", ["base"], 0.0),
        }

    return attributes


def _base_sensor(
    key: str,
    name: str,
    icon: str,
    value_fn: Callable[[AlphaEmsCoordinator], float | None],
    tomorrow: bool,
) -> AlphaEmsSensorDescription:
    return AlphaEmsSensorDescription(
        key=key,
        name=name,
        icon=icon,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=value_fn,
        attributes_fn=_base_attributes(value_fn, tomorrow),
        unrecorded=True,
    )


#: Always registered: the base load and the PV the plan expects to use.
EXPECTATION_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    _expectation_sensor(
        SENSOR_EXPECTED_BASE,
        "Expected base load",
        "mdi:home-lightning-bolt-outline",
        "base_kwh",
    ),
    replace(
        _expectation_sensor(
            SENSOR_EXPECTED_PV, "Expected PV", "mdi:solar-power", "pv_kwh"
        ),
        value_fn=lambda coordinator: _plan_pv_value(coordinator),
    ),
    _base_sensor(
        SENSOR_EXPECTED_BASE_TODAY,
        "Expected base load today without EV",
        "mdi:home-lightning-bolt-outline",
        _base_today_value,
        False,
    ),
    _base_sensor(
        SENSOR_EXPECTED_BASE_TOMORROW,
        "Expected base load tomorrow without EV",
        "mdi:home-clock-outline",
        _base_tomorrow_value,
        True,
    ),
)


def _plan_remaining_kwh(coordinator: AlphaEmsCoordinator) -> float | None:
    """The plan's remaining total for today (never negative), None without a plan.

    ``plan_view.expectation`` is built with no measured energy, so ``total_kwh``
    already is the remaining plan; ``expectation.remaining_kwh`` is not used.
    """
    day = _expectation_day(coordinator, 0)
    return None if day is None else _round(max(0.0, day.total_kwh))


def _measured_so_far(coordinator: AlphaEmsCoordinator) -> float | None:
    """Whole-house energy measured so far today, EV included.

    Read from the day store, never from the plan; None without measured data.
    The house meter already contains the EV, so it is never added on top.
    """
    value = measured_load_today(coordinator)["total"].value
    return None if value is None else _round(value)


def _measured_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """State that the measured total includes the EV and how it splits."""
    readings = measured_load_today(coordinator)
    if readings["total"].value is None:
        return {}
    base = readings["base"].value
    ev = readings["ev"].value
    return {
        "includes_ev": True,
        "base_kwh": None if base is None else _round(base),
        "ev_kwh": None if ev is None else _round(ev),
    }


def _base_load_so_far(coordinator: AlphaEmsCoordinator) -> float | None:
    """Baseline energy of today so far: EV and flexible roles excluded.

    Read from the day store, never from the plan; None without measured data.
    """
    value = measured_load_today(coordinator)["base"].value
    return None if value is None else _round(value)


def _base_load_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Name what the base load leaves out."""
    if _base_load_so_far(coordinator) is None:
        return {}
    return {"excludes": ["ev", *FLEX_ROLES]}


def _has_pv(coordinator: AlphaEmsCoordinator) -> bool:
    config = getattr(coordinator, "config", None)
    return bool(getattr(config, "has_pv", False))


def _net_day(coordinator: AlphaEmsCoordinator) -> Any:
    day = _expectation_day(coordinator, 0)
    if day is None:
        return _forecast_only_day(coordinator, 0)
    return day if _has_pv(coordinator) else None


def _plan_totals(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Per-period kWh of the active LP series (``period_totals``), None without one.

    Display only. The rows are exactly those of ``lp_plan_series``
    (``_lp_series``), so the sensors and the dashboard plot agree.
    """
    try:
        view = coordinator.display_plan_view()
        if view is None:
            return None
        rows = _lp_series(coordinator, view)
        if not rows:
            return None
        return period_totals(view, rows, dt_util.DEFAULT_TIME_ZONE, dt_util.now())
    except Exception:  # a display figure never breaks the sensor
        return None


def _plan_rest_of_today(
    coordinator: AlphaEmsCoordinator, quantity: str
) -> float | None:
    totals = _plan_totals(coordinator)
    if totals is None:
        return None
    return totals["periods"]["rest_of_today"][quantity]


def _plan_pv_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Expected PV for the rest of today from the LP series, else the expectation."""
    value = _plan_rest_of_today(coordinator, "pv")
    if value is not None:
        return _round(value)
    return _expectation_field("pv_kwh")(coordinator)


def _plan_net_kwh(coordinator: AlphaEmsCoordinator) -> float | None:
    """Rest-of-today import minus export from the LP series, None without one."""
    totals = _plan_totals(coordinator)
    if totals is None or not _has_pv(coordinator):
        return None
    rest = totals["periods"]["rest_of_today"]
    return rest["import"] - rest["export"]


def _plan_totals_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    totals = _plan_totals(coordinator)
    if totals is None:
        return {}
    periods = {
        name: {q: _round(v) for q, v in quantities.items()}
        for name, quantities in totals["periods"].items()
    }
    return {
        "plan_totals": periods,
        "horizon_start": totals["horizon_start"],
        "horizon_end": totals["horizon_end"],
        "prices_estimated_from": totals["prices_estimated_from"],
    }


def _net_import(coordinator: AlphaEmsCoordinator) -> float | None:
    """Net import today; a plan needs PV, the forecast-only day does not."""
    net = _plan_net_kwh(coordinator)
    if net is not None:
        return _round(max(0.0, net))
    day = _net_day(coordinator)
    if day is None:
        return None
    return _round(max(0.0, day.net_import_kwh))


def _net_export(coordinator: AlphaEmsCoordinator) -> float | None:
    """Net export today; a plan needs PV, the forecast-only day does not."""
    net = _plan_net_kwh(coordinator)
    if net is not None:
        return _round(max(0.0, -net))
    day = _net_day(coordinator)
    if day is None:
        return None
    return _round(max(0.0, -day.net_import_kwh))


#: Decimals of the plan cost figures: the state is exact to 0.00001 EUR.
COST_PRECISION = 5


def _wear_and_eta(coordinator: AlphaEmsCoordinator) -> tuple[float, float] | None:
    """(wear EUR per DC kWh, eta_discharge) as the planner resolves them, else None."""
    try:
        wear = resolved_wear_dc(coordinator, apply_raise=WEAR_APPLY_RAISE)
        rt = resolve_coordinator_efficiency(coordinator).value_pct
        return float(wear.eur_per_dc_kwh), math.sqrt(float(rt) / 100.0)
    except Exception:  # wear is an explanatory attribute only
        return None


def _plan_costs(
    coordinator: AlphaEmsCoordinator, with_wear: bool = False
) -> dict[str, dict[str, float]] | None:
    """EUR per period of the active LP series (``period_costs``), None without one."""
    try:
        view = coordinator.display_plan_view()
        if view is None:
            return None
        rows = _lp_series(coordinator, view)
        if not rows:
            return None
        wear = _wear_and_eta(coordinator) if with_wear else None
        return period_costs(
            view,
            rows,
            dt_util.DEFAULT_TIME_ZONE,
            dt_util.now(),
            wear_eur_per_dc_kwh=wear[0] if wear else 0.0,
            eta_discharge=wear[1] if wear else 1.0,
        )
    except Exception:  # a display figure never breaks the sensor
        return None


def _energy_cost(coordinator: AlphaEmsCoordinator) -> float | None:
    """Rest-of-today energy bill (EUR): import x price minus export x price.

    From the LP series rows, never with wear or the terminal value. Without a
    series the expectation's cost is used. None without prices.
    """
    costs = _plan_costs(coordinator)
    if costs is not None:
        return _round(costs["rest_of_today"]["energy_eur"], COST_PRECISION)
    day = _expectation_day(coordinator, 0)
    if day is None or day.cost_eur is None:
        return None
    return _round(day.cost_eur)


#: Fewest scored intervals a trend window needs before the reliability sensor
#: publishes from it: 96 quarter-hour intervals, one day of load samples.
#: Below that the bias is too noisy to call a reliability.
FORECAST_RELIABILITY_MIN_SAMPLES = 96


def _reliability_window(
    coordinator: AlphaEmsCoordinator,
) -> tuple[str, dict[str, Any]] | None:
    """The 7d window, else the 30d window, that holds enough samples and a bias."""
    active, per = _trend_quantity(coordinator, "load")
    windows = per.get(active) or {}
    for name in ("7d", "30d"):
        window = windows.get(name)
        if (
            window
            and window.get("bias_pct") is not None
            and (window.get("n") or 0) >= FORECAST_RELIABILITY_MIN_SAMPLES
        ):
            return name, window
    return None


#: What the reliability sensor measures; diagnostics ``confidence`` is a
#: different figure (learning maturity x quality), see ``confidence.py``. The
#: value follows whole learned days, so it moves only when a day closes.
FORECAST_RELIABILITY_BASIS = "100 - |load forecast bias %|"


def _forecast_reliability(coordinator: AlphaEmsCoordinator) -> float | None:
    """100 minus the absolute bias % of the active load forecaster, 0-100.

    Read from the existing ``ErrorTrend`` values: the 7-day window when it holds
    ``FORECAST_RELIABILITY_MIN_SAMPLES`` samples and a bias, else the 30-day
    window under the same test; None otherwise.
    """
    found = _reliability_window(coordinator)
    if found is None:
        return None
    bias = found[1]["bias_pct"]
    return round(max(0.0, min(100.0, 100.0 - abs(bias))), 1)


def _forecast_reliability_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    """Name what the value rests on, or give the reason while it is unknown."""
    found = _reliability_window(coordinator)
    attrs: dict[str, Any] = {}
    if found is not None:
        attrs["samples"] = found[1]["n"]
        attrs["window"] = found[0]
        attrs["bias_pct"] = found[1]["bias_pct"]
    attrs["basis"] = FORECAST_RELIABILITY_BASIS
    active, per = _trend_quantity(coordinator, "load")
    windows = per.get(active) or {}
    for name in ("7d", "30d"):
        attrs[f"samples_{name}"] = (windows.get(name) or {}).get("n") or 0
    _with_value_reason(
        coordinator, SENSOR_FORECAST_RELIABILITY, attrs, _forecast_reliability
    )
    attrs["reason"] = attrs["unavailable_reason"]
    return attrs


def _energy_cost_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Energy cost of the other periods, plus wear and terminal value (never in state).

    ``wear_eur`` and ``terminal_value_eur`` map ``rest_of_today``, ``tomorrow``
    and ``horizon`` to EUR; the terminal value is one end-of-horizon number, so
    it is None for today and tomorrow. Horizon ``import + export + wear`` is the
    snapshot's ``plan_net_cost_eur`` (``ng_plan_net_cost``), which also spans the
    whole horizon, unlike this sensor's state.
    """
    extra: dict[str, Any] = {}
    costs = _plan_costs(coordinator, with_wear=True)
    if costs is not None:
        terminal = getattr(_insight(coordinator), "plan_terminal_value_eur", None)
        extra = {
            "tomorrow_eur": _round(costs["tomorrow"]["energy_eur"], COST_PRECISION),
            "horizon_eur": _round(costs["horizon"]["energy_eur"], COST_PRECISION),
            "wear_eur": {
                p: _round(costs[p]["wear_eur"], COST_PRECISION)
                for p in ("rest_of_today", "tomorrow", "horizon")
            },
            "terminal_value_eur": {
                "rest_of_today": None,
                "tomorrow": None,
                "horizon": None
                if terminal is None
                else _round(terminal, COST_PRECISION),
            },
        }
    return _with_value_reason(
        coordinator, SENSOR_EXPECTED_ENERGY_COST, extra, _energy_cost
    )


_PLAIN_ATTRIBUTES: dict[str, Callable[[AlphaEmsCoordinator], dict[str, Any]]] = {
    SENSOR_EXPECTED_ENERGY_COST: _energy_cost_attributes,
    SENSOR_ACTUAL_LOAD_SO_FAR: _base_load_attributes,
    SENSOR_MEASURED_LOAD_SO_FAR: _measured_attributes,
    SENSOR_FORECAST_RELIABILITY: _forecast_reliability_attributes,
    SENSOR_EXPECTED_NET_IMPORT: _plan_totals_attributes,
}


def _plain_expectation_sensor(
    key: str,
    name: str,
    icon: str,
    value_fn: Callable[[AlphaEmsCoordinator], float | None],
    unit: str,
    device_class: SensorDeviceClass | None,
    entity_category: EntityCategory | None = None,
) -> AlphaEmsSensorDescription:
    return AlphaEmsSensorDescription(
        key=key,
        entity_category=entity_category,
        name=name,
        icon=icon,
        device_class=device_class,
        native_unit_of_measurement=unit,
        value_fn=value_fn,
        attributes_fn=_PLAIN_ATTRIBUTES.get(key),
        unrecorded=True,
        entity_registry_enabled_default=(
            key not in DUPLICATE_SENSOR_KEYS and key not in _DIAGNOSTIC_EXPECTATION_KEYS
        ),
    )


#: Internal status totals that no dashboard card reads; they sit in the
#: Diagnostic section of the device page.
_DIAGNOSTIC_EXPECTATION_KEYS: frozenset[str] = frozenset(
    {SENSOR_MEASURED_LOAD_SO_FAR, SENSOR_EXPECTED_REMAINING_LOAD}
)

#: Always registered; each reads ``plan_view.expectation`` (or the error trend).
EXPECTATION_TOTAL_SENSORS: tuple[AlphaEmsSensorDescription, ...] = tuple(
    _plain_expectation_sensor(
        key,
        name,
        icon,
        fn,
        unit,
        dc,
        EntityCategory.DIAGNOSTIC if key in _DIAGNOSTIC_EXPECTATION_KEYS else None,
    )
    for key, name, icon, fn, unit, dc in (
        (
            SENSOR_MEASURED_LOAD_SO_FAR,
            "Measured load so far",
            "mdi:home-lightning-bolt",
            _measured_so_far,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
        ),
        (
            SENSOR_ACTUAL_LOAD_SO_FAR,
            "Base load so far",
            "mdi:home-lightning-bolt",
            _base_load_so_far,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
        ),
        (
            SENSOR_EXPECTED_REMAINING_LOAD,
            "Expected remaining load",
            "mdi:home-lightning-bolt-outline",
            _plan_remaining_kwh,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
        ),
        (
            SENSOR_EXPECTED_NET_IMPORT,
            "Expected net import",
            "mdi:transmission-tower-import",
            _net_import,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
        ),
        (
            SENSOR_EXPECTED_NET_EXPORT,
            "Expected net export",
            "mdi:transmission-tower-export",
            _net_export,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
        ),
        (
            SENSOR_EXPECTED_ENERGY_COST,
            "Expected energy cost",
            "mdi:currency-eur",
            _energy_cost,
            CURRENCY_EURO,
            SensorDeviceClass.MONETARY,
        ),
        (
            SENSOR_FORECAST_RELIABILITY,
            "Forecast reliability",
            "mdi:target",
            _forecast_reliability,
            PERCENTAGE,
            None,
        ),
    )
)


#: Registered only when the equipment exists (see ``_expectation_descriptions``).
EXPECTATION_HEATING_COOLING_SENSOR = _expectation_sensor(
    SENSOR_EXPECTED_HEATING_COOLING,
    "Expected heating cooling",
    "mdi:heat-pump",
    "components_kwh",
    "airco",
)
EXPECTATION_BOILER_SENSOR = _expectation_sensor(
    SENSOR_EXPECTED_BOILER,
    "Expected boiler",
    "mdi:water-boiler",
    "components_kwh",
    "boiler",
)
EV_CONNECTION_STATUS_SENSOR = AlphaEmsSensorDescription(
    key=SENSOR_EV_CONNECTION_STATUS,
    name="EV connection status",
    icon="mdi:ev-plug-type2",
    device_class=SensorDeviceClass.ENUM,
    options=list(EV_CONNECTION_STATES),
    translation_key=SENSOR_EV_CONNECTION_STATUS,
    value_fn=_ev_connection_status_value,
    attributes_fn=_ev_connection_status_attributes,
    unrecorded=True,
)
EXPECTATION_EV_SENSOR = _expectation_sensor(
    SENSOR_EXPECTED_EV, "Expected EV need", "mdi:ev-station", "components_kwh", "ev"
)


def _ev_expectation(
    coordinator: AlphaEmsCoordinator, day_offset: int, ignore_plan: bool = False
) -> Any:
    """EV expectation of today (0) or tomorrow (1) from the P-702 function.

    Read only: the plan series of the runner and the EV history of the store.
    ``ignore_plan`` drops a (stale) plan so only need and history can answer.
    """
    now = dt_util.now()
    today = now.date()
    plan = getattr(getattr(coordinator, "ems_shadow", None), "_ev_plan", None)
    if ignore_plan:
        plan = None
    days = getattr(getattr(coordinator, "store", None), "days", None)
    history: dict[Any, float] = {}
    try:
        for day, record in (days or {}).items():
            history[day] = record.ev_total_kwh
    except Exception:
        history = {}
    return expected_ev_kwh(
        day=today + timedelta(days=day_offset),
        today=today,
        tz=now.tzinfo or dt_util.DEFAULT_TIME_ZONE,
        plan_start=None if plan is None else plan[0],
        plan_kw=None if plan is None else plan[1],
        history=history,
    )


def _ev_session_expectation(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> tuple[Any, int]:
    """Low-confidence session expectation of the day and the sessions it used.

    Only sessions that started before both the day and today count, so
    today's session never feeds tomorrow.
    """
    today = dt_util.now().date()
    day = today + timedelta(days=day_offset)
    sessions = getattr(coordinator, "ev_sessions", None) or []
    return (
        session_expectation_low_confidence(sessions, day, today),
        sessions_in_window(sessions, day, today),
    )


def _ev_expected_value(
    day_offset: int,
) -> Callable[[AlphaEmsCoordinator], float | None]:
    def value(coordinator: AlphaEmsCoordinator) -> float | None:
        not_connected = ev_not_connected(coordinator)
        result = _ev_expectation(coordinator, day_offset, ignore_plan=not_connected)
        if result.reason == REASON_PATTERN_UNRELIABLE:
            if not_connected:
                sessions, _used = _ev_session_expectation(coordinator, day_offset)
                if sessions.reason != REASON_FEW_SESSIONS:
                    return _round(sessions.kwh) or 0.0
            return None
        return _round(result.kwh) or 0.0

    return value


def _ev_source_kind(coordinator: AlphaEmsCoordinator, source: str) -> str | None:
    """Display kind of an expectation source: plan, user_set or history."""
    if source in (SOURCE_PATTERN, SOURCE_SESSIONS):
        return "history"
    if source in (SOURCE_PLAN, SOURCE_NEED):
        view = _ev_view(coordinator)
        if source == SOURCE_PLAN and getattr(view, "plan_target_source", None) == (
            "override"
        ):
            return "user_set"
        return "plan"
    return None


def _ev_expected_attributes(
    day_offset: int,
    key: str,
) -> Callable[[AlphaEmsCoordinator], dict[str, Any]]:
    value_fn = _ev_expected_value(day_offset)

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        not_connected = ev_not_connected(coordinator)
        result = _ev_expectation(coordinator, day_offset, ignore_plan=not_connected)
        attrs: dict[str, Any] = {}
        if not_connected and result.reason == REASON_PATTERN_UNRELIABLE:
            sessions, used = _ev_session_expectation(coordinator, day_offset)
            if sessions.reason == REASON_FEW_SESSIONS:
                attrs = {"reason": REASON_FEW_SESSIONS, "sessions_used": used}
                return _with_value_reason(coordinator, key, attrs, value_fn)
            attrs = {
                "source": SOURCE_SESSIONS,
                "reliability_percent": None,
                "reason": sessions.reason,
                "sessions_used": used,
                "confidence_percent": sessions.confidence_percent,
                "day_parts_kwh": day_part_kwh(
                    sessions.kwh, sessions.start_hour_weights
                ),
            }
            attrs["source_kind"] = "history"
            return _with_value_reason(coordinator, key, attrs, value_fn)
        attrs = {
            "source": result.source,
            "reliability_percent": result.reliability_percent,
            "reason": result.reason,
        }
        kind = _ev_source_kind(coordinator, result.source)
        if kind is not None:
            attrs["source_kind"] = kind
        return _with_value_reason(coordinator, key, attrs, value_fn)

    return attributes


def _ev_expected_sensor(
    key: str, name: str, day_offset: int
) -> AlphaEmsSensorDescription:
    return AlphaEmsSensorDescription(
        key=key,
        name=name,
        icon="mdi:ev-station",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=_ev_expected_value(day_offset),
        attributes_fn=_ev_expected_attributes(day_offset, key),
        unrecorded=True,
    )


#: Registered only with an EV and EV planning, next to ``EXPECTATION_EV_SENSOR``.
EXPECTATION_EV_DAY_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    _ev_expected_sensor(SENSOR_EXPECTED_EV_TODAY, "Expected EV charging today", 0),
    _ev_expected_sensor(
        SENSOR_EXPECTED_EV_TOMORROW, "Expected EV charging tomorrow", 1
    ),
)


#: Source and reason codes of the expected airco sensors.
AIRCO_SOURCE_PLAN = "plan"
AIRCO_SOURCE_HISTORY = "history"
AIRCO_SOURCE_HISTORY_TEMPERATURE = "history_temperature"
AIRCO_REASON_INSUFFICIENT_HISTORY = "insufficient_history"
AIRCO_REASON_NO_TEMPERATURE_FORECAST = "no_temperature_forecast"
AIRCO_REASON_NO_HISTORY = "no_airco_history"
#: Why the temperature correction is off (``temperature_correction_reason``).
AIRCO_TEMP_REASON_NO_WEATHER_ENTITY = "no_weather_entity"
AIRCO_TEMP_REASON_NO_FORECAST = "no_forecast_available"
AIRCO_TEMP_REASON_TOO_FEW_DAYS = "heating_fit_too_few_days"
AIRCO_TEMP_REASON_NO_SLOPE = "heating_fit_no_slope"


@dataclass(frozen=True)
class _AircoExpectation:
    """Expected airco kWh of one day with where it comes from."""

    kwh: float | None
    source: str | None
    reason: str | None
    sample_days: int
    temperature_correction: str | None = None
    temperature_correction_reason: str | None = None
    temperature_days: int | None = None
    temperature_days_required: int | None = None


def _airco_temperature_status(
    coordinator: AlphaEmsCoordinator,
    slope: float,
    day_temps: Mapping[Any, float],
    forecast_temps: Mapping[Any, float],
) -> dict[str, Any]:
    """Whether the airco temperature correction is on, and if not why.

    Read only and never raises: it reads the learned heating fit, the weather
    option and the outcome of the add-back call, and changes nothing.
    """
    try:
        if slope > 0.0 and day_temps and forecast_temps:
            return {"temperature_correction": "on"}
        off: dict[str, Any] = {"temperature_correction": "off"}
        if not entry_options(coordinator).get(CONF_WEATHER_ENTITY):
            off["temperature_correction_reason"] = AIRCO_TEMP_REASON_NO_WEATHER_ENTITY
            return off
        thermal = getattr(getattr(coordinator, "ems_learned", None), "thermal", None)
        heating = thermal.get("heating") if isinstance(thermal, Mapping) else None
        if not isinstance(heating, Mapping):
            heating = {}
        status = heating.get("status")
        if status == HEATING_TOO_FEW_DAYS:
            off["temperature_correction_reason"] = AIRCO_TEMP_REASON_TOO_FEW_DAYS
            off["temperature_days"] = int(heating.get("days", 0))
            off["temperature_days_required"] = MIN_CLEAN_DAYS
        elif status == HEATING_NO_SLOPE or (status == HEATING_OK and slope <= 0.0):
            off["temperature_correction_reason"] = AIRCO_TEMP_REASON_NO_SLOPE
        else:
            off["temperature_correction_reason"] = AIRCO_TEMP_REASON_NO_FORECAST
        return off
    except Exception as err:
        _LOGGER.debug("Airco temperature status unreadable (%s)", err)
        return {}


def _airco_history_expectation(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> _AircoExpectation:
    """The airco day value from the measurement history; never raises.

    Reads only the finalised days, the weather and the learned heating slope:
    no steering or planning option. A failing weather layer leaves the flat
    history mean.
    """
    try:
        tz = dt_util.DEFAULT_TIME_ZONE
        now = dt_util.now()
        days = learned_days(coordinator)
        sample_days = len({r.day for r in days})
        flat = role_quarter_means(days, "airco")
        if not any(v > 0.0 for v in flat):
            return _AircoExpectation(None, None, AIRCO_REASON_NO_HISTORY, sample_days)
        starts, today_n, tomorrow_n = day_quarter_starts(now, tz)
        local = [t.astimezone(tz) for t in starts]
        slots = [t.hour * 4 + t.minute // 15 for t in local]
        local_days = [t.date() for t in local]
        series = ForecastSeries(
            issued_at=now,
            start=starts[0],
            step_minutes=15,
            p10=(0.0,) * len(starts),
            p50=(0.0,) * len(starts),
            p90=(0.0,) * len(starts),
        )
        slope, day_temps, forecast_temps = _add_back_temperatures(
            coordinator, series, local, days, tz, True
        )
        means = profiled_role_means(
            days,
            "airco",
            local_days,
            slots,
            day_temps=day_temps,
            forecast_temps=forecast_temps,
            slope=slope,
        )
        first, count = (0, today_n) if day_offset == 0 else (today_n, tomorrow_n)
        kwh = expected_airco_kwh(means, first, count)
        status = _airco_temperature_status(
            coordinator, slope, day_temps, forecast_temps
        )
        if sample_days < ROLE_MEAN_DAYS:
            return _AircoExpectation(
                kwh,
                AIRCO_SOURCE_HISTORY,
                AIRCO_REASON_INSUFFICIENT_HISTORY,
                sample_days,
                **status,
            )
        if slope > 0.0 and day_temps and forecast_temps:
            return _AircoExpectation(
                kwh, AIRCO_SOURCE_HISTORY_TEMPERATURE, None, sample_days, **status
            )
        return _AircoExpectation(
            kwh,
            AIRCO_SOURCE_HISTORY,
            AIRCO_REASON_NO_TEMPERATURE_FORECAST,
            sample_days,
            **status,
        )
    except Exception as err:
        _LOGGER.debug("Expected airco from history failed (%s)", err)
        return _AircoExpectation(None, None, AIRCO_REASON_NO_HISTORY, 0)


def _airco_expectation(
    coordinator: AlphaEmsCoordinator, day_offset: int
) -> _AircoExpectation:
    """Plan component when the airco is in the plan, else the history value."""
    try:
        day = _expectation_day(coordinator, day_offset)
        components = getattr(day, "components_kwh", None)
        if isinstance(components, Mapping) and "airco" in components:
            return _AircoExpectation(
                float(components["airco"]), AIRCO_SOURCE_PLAN, None, 0
            )
    except Exception as err:
        _LOGGER.debug("Expected airco plan view unreadable (%s)", err)
    return _airco_history_expectation(coordinator, day_offset)


def _airco_display_reason(result: _AircoExpectation) -> str | None:
    """Text for the card: the heating-fit cause instead of a false "no forecast".

    ``reason`` itself stays unchanged for other consumers.
    """
    if result.reason == AIRCO_REASON_NO_TEMPERATURE_FORECAST and (
        result.temperature_correction_reason
        in (AIRCO_TEMP_REASON_TOO_FEW_DAYS, AIRCO_TEMP_REASON_NO_SLOPE)
    ):
        return result.temperature_correction_reason
    return result.reason


def _airco_expected_sensor(
    key: str, name: str, day_offset: int
) -> AlphaEmsSensorDescription:
    def value(coordinator: AlphaEmsCoordinator) -> float | None:
        return _round(_airco_expectation(coordinator, day_offset).kwh)

    def attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
        result = _airco_expectation(coordinator, day_offset)
        attrs: dict[str, Any] = {
            "source": result.source,
            "reason": result.reason,
            "sample_days": result.sample_days,
        }
        attrs["display_reason"] = _airco_display_reason(result)
        if result.temperature_correction is not None:
            attrs["temperature_correction"] = result.temperature_correction
            attrs["temperature_correction_reason"] = (
                result.temperature_correction_reason
            )
            if result.temperature_days is not None:
                attrs["temperature_days"] = result.temperature_days
                attrs["temperature_days_required"] = result.temperature_days_required
        reason = None
        if result.kwh is None:
            reason = unavailable_reason(coordinator, key)
        _write_reason(attrs, reason)
        return attrs

    return AlphaEmsSensorDescription(
        key=key,
        name=name,
        icon="mdi:air-conditioner",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        value_fn=value,
        attributes_fn=attributes,
        unrecorded=True,
    )


#: Registered with an ``airco`` role in ``device_roles`` or with airco planning.
#: Display only: they read history, weather and the plan view, no steering switch.
EXPECTATION_AIRCO_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    _airco_expected_sensor(
        SENSOR_EXPECTED_AIRCO_TODAY, "Expected airco consumption today", 0
    ),
    _airco_expected_sensor(
        SENSOR_EXPECTED_AIRCO_TOMORROW, "Expected airco consumption tomorrow", 1
    ),
)


def _boiler_legionella_next_value(coordinator: AlphaEmsCoordinator) -> datetime | None:
    """Next legionella run due: last run plus 7 days; ``None`` while unknown."""
    tracker = getattr(coordinator, "legionella_tracker", None)
    return next_cycle_due(getattr(tracker, "last_cycle", None))


def _boiler_legionella_next_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    tracker = getattr(coordinator, "legionella_tracker", None)
    last = getattr(tracker, "last_cycle", None)
    return {
        "last_cycle": None if last is None else last.isoformat(),
        "peak_c": getattr(tracker, "peak_c", None),
    }


#: Created with any boiler (planning, forecast or device), planning or not.
BOILER_LEGIONELLA_NEXT_SENSOR = AlphaEmsSensorDescription(
    key=SENSOR_BOILER_LEGIONELLA_NEXT,
    name="Boiler legionella next",
    icon="mdi:water-boiler-alert",
    device_class=SensorDeviceClass.TIMESTAMP,
    value_fn=_boiler_legionella_next_value,
    attributes_fn=_boiler_legionella_next_attributes,
    unrecorded=True,
)


def _has_boiler_options(options: dict[str, Any]) -> bool:
    """Same predicate as ``SourceConfig.has_boiler``."""
    return bool(
        options.get(CONF_BOILER_PLANNING_ENABLED)
        or options.get(CONF_BOILER_FORECAST_ENABLED)
        or options.get(CONF_BOILER_DEVICE)
    )


def _expectation_descriptions(
    options: dict[str, Any], coordinator: AlphaEmsCoordinator
) -> tuple[AlphaEmsSensorDescription, ...]:
    """The expectation sensors for the equipment this installation has."""
    found = EXPECTATION_SENSORS + EXPECTATION_TOTAL_SENSORS
    if options.get(CONF_AIRCO_PLANNING_ENABLED, False) is True:
        found += (EXPECTATION_HEATING_COOLING_SENSOR,)
    if options.get(CONF_BOILER_PLANNING_ENABLED, False) is True:
        found += (EXPECTATION_BOILER_SENSOR,)
    if options.get(CONF_AIRCO_PLANNING_ENABLED, False) is True or (
        "airco" in flex_roles(resolve_device_roles(options))
    ):
        found += EXPECTATION_AIRCO_SENSORS
    # The EV expectations come from the EV plan, so they exist only while EV
    # planning is enabled, like the EV plan sensors (#2125).
    if options.get(CONF_EV_PLANNING_ENABLED, False) is True and (
        getattr(coordinator, "ev_configured", False)
        or options.get(CONF_EV_CHARGER_ENTITY)
    ):
        found += (
            EXPECTATION_EV_SENSOR,
            *EXPECTATION_EV_DAY_SENSORS,
            EV_CONNECTION_STATUS_SENSOR,
        )
    return found


def _reserve(coordinator: AlphaEmsCoordinator) -> Any:
    """Return the emergency reserve decision, or ``None`` when there is none."""
    return getattr(coordinator, "emergency_reserve", None)


def _reserve_field(
    name: str, transform: Callable[[Any], Any] | None = None
) -> Callable[[AlphaEmsCoordinator], Any]:
    """Build a value function over one ``ReserveDecision`` field."""

    def value(coordinator: AlphaEmsCoordinator) -> Any:
        decision = _reserve(coordinator)
        raw = None if decision is None else getattr(decision, name, None)
        return raw if raw is None or transform is None else transform(raw)

    return value


def _reserve_available(coordinator: AlphaEmsCoordinator) -> bool:
    return _reserve(coordinator) is not None


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _backup_hours_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Outage layer: ``None`` (unconfirmed) without a critical-load input."""
    decision = _reserve(coordinator)
    if decision is None:
        return {}
    kwh = getattr(decision, "outage_available_kwh", None)
    hours = getattr(decision, "outage_hours", None)
    usable = getattr(decision, "usable_reserve_hours", None)
    if kwh is None or hours is None:
        return {"available_during_outage": None, "usable_reserve_hours": usable}
    return {
        "usable_reserve_hours": usable,
        "available_during_outage": {
            "kwh": round(kwh, 2),
            "hours": round(hours, 2),
        },
    }


def _dispatch_mode_label(raw: Any) -> str | None:
    """Return the package label of a dispatch mode register value, or ``None``."""
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return None
    mode = int(raw)
    return {**GATED_DISPATCH_MODE_LABELS, **DISPATCH_MODE_LABELS}.get(mode, str(mode))


def _guard_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    """Read-only dispatch mode and the one reserve guard choice."""
    writer = getattr(coordinator, "backup_reserve", None)
    guard = getattr(writer, "guard", None)
    return {
        "dispatch_mode": _dispatch_mode_label(
            getattr(coordinator, "dispatch_register_mode", None)
        ),
        "reserve_guard": guard()[0] if callable(guard) else None,
    }


def _reserve_reason_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    decision = _reserve(coordinator)
    if decision is None:
        return {}
    risk = decision.risk
    # Read only: the same decision fields the retired next-change sensor read.
    _, next_change_reason, _ = next_change_status(decision)
    return {
        "level": risk.level.name.lower(),
        "reason_code": risk.reason_code,
        "window_start": _iso(risk.window_start),
        "window_end": _iso(risk.window_end),
        "next_change_at": _iso(decision.next_change_at),
        "next_change_reason": next_change_reason,
        **_guard_attributes(coordinator),
    }


def _reserve_warnings(decision: Any) -> list[Any]:
    return [w for report in decision.sources for w in report.warnings]


def _reserve_interruptions(decision: Any) -> list[Any]:
    return [i for report in decision.sources for i in report.interruptions]


def _reserve_warning_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    decision = _reserve(coordinator)
    if decision is None:
        return {}
    return {
        "warnings": [
            {
                "phenomenon": w.phenomenon,
                "level": w.level.name.lower(),
                "valid_from": _iso(w.valid_from),
                "valid_to": _iso(w.valid_to),
            }
            for w in _reserve_warnings(decision)
        ]
    }


def _reserve_interruption_attributes(
    coordinator: AlphaEmsCoordinator,
) -> dict[str, Any]:
    decision = _reserve(coordinator)
    if decision is None:
        return {}
    return {
        "interruptions": [
            {
                "start": _iso(i.start),
                "end": _iso(i.end),
                "planned": i.planned,
                "source": i.source_id,
            }
            for i in _reserve_interruptions(decision)
        ]
    }


def _reserve_sources_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    decision = _reserve(coordinator)
    if decision is None:
        return {}
    now = dt_util.utcnow()
    sources: dict[str, Any] = {}
    for report in decision.sources:
        age = (
            None
            if report.fetched_at is None
            else max(0, round((now - report.fetched_at).total_seconds()))
        )
        sources[report.source_id] = {
            "status": str(report.status),
            "fetched_at": _iso(report.fetched_at),
            "age_s": age,
            "detail": report.detail,
        }
    return {"sources": sources}


EMERGENCY_RESERVE_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_RESERVE_PERCENT,
        name="Emergency reserve",
        icon="mdi:battery-heart-variant",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
        value_fn=_reserve_field("current_reserve_frac", lambda f: round(f * 100.0, 1)),
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_RESERVE_KWH,
        name="Emergency reserve energy",
        icon="mdi:battery-heart-variant",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=_reserve_field("current_reserve_kwh", lambda v: round(v, 3)),
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_BACKUP_HOURS,
        name="Emergency backup duration",
        icon="mdi:timer-sand",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=_reserve_field("backup_hours", lambda v: round(v, 2)),
        attributes_fn=_backup_hours_attributes,
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_RESERVE_REASON,
        translation_key=SENSOR_EMERGENCY_RESERVE_REASON,
        name="Emergency reserve reason",
        icon="mdi:text-box-outline",
        value_fn=_reserve_field("risk", lambda risk: risk.reason),
        attributes_fn=_reserve_reason_attributes,
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_WEATHER_WARNINGS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key=SENSOR_EMERGENCY_WEATHER_WARNINGS,
        name="Emergency weather warnings",
        icon="mdi:weather-lightning-rainy",
        native_unit_of_measurement="warnings",
        value_fn=_reserve_field(
            "sources", lambda reports: sum(len(r.warnings) for r in reports)
        ),
        attributes_fn=_reserve_warning_attributes,
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_INTERRUPTIONS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key=SENSOR_EMERGENCY_INTERRUPTIONS,
        name="Emergency grid interruptions",
        icon="mdi:transmission-tower-off",
        native_unit_of_measurement="interruptions",
        value_fn=_reserve_field(
            "sources", lambda reports: sum(len(r.interruptions) for r in reports)
        ),
        attributes_fn=_reserve_interruption_attributes,
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_RESERVE_COST,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        name="Emergency reserve cost",
        icon="mdi:cash-lock",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_EURO,
        suggested_display_precision=2,
        value_fn=_reserve_field("cost_eur", lambda v: round(v, 2)),
        available_fn=_reserve_available,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_EMERGENCY_SOURCES,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key=SENSOR_EMERGENCY_SOURCES,
        name="Emergency sources healthy",
        icon="mdi:database-check",
        native_unit_of_measurement="sources",
        value_fn=_reserve_field(
            "sources", lambda reports: sum(1 for r in reports if str(r.status) == "ok")
        ),
        attributes_fn=_reserve_sources_attributes,
        available_fn=_reserve_available,
    ),
)


#: Sensors that no longer exist. Their registry entries are removed silently at
#: every setup, with the reserve enabled or disabled (no repair issue).
_RETIRED_SENSOR_KEYS: frozenset[str] = frozenset({"emergency_next_change"})


def _option_gated_sensor_keys() -> frozenset[str]:
    """Keys created only for some options.

    The data-dependent payback sensors are left out.

    A registry entry of such a key that is not created for the current options
    is an orphan and is removed at setup.
    """
    return frozenset(
        d.key
        for d in (
            *EMERGENCY_RESERVE_SENSORS,
            *OUTAGE_SENSORS,
            *EV_PLAN_SENSORS,
            DESTINATION_SENSOR,
            EXPECTATION_HEATING_COOLING_SENSOR,
            EXPECTATION_BOILER_SENSOR,
            *EXPECTATION_AIRCO_SENSORS,
            BOILER_LEGIONELLA_NEXT_SENSOR,
            EXPECTATION_EV_SENSOR,
            *EXPECTATION_EV_DAY_SENSORS,
            EV_CONNECTION_STATUS_SENSOR,
            *(d for d in FORECAST_ERROR_TREND_SENSORS if d.key.endswith("_cop")),
        )
    ) | {SENSOR_NG_START_ADVICE_TIME}


def created_sensor_descriptions(
    coordinator: AlphaEmsCoordinator,
) -> tuple[AlphaEmsSensorDescription, ...]:
    """The sensor descriptions ``async_setup_entry`` creates for this entry."""
    options = entry_options(coordinator)
    descriptions = (
        SENSORS + EMERGENCY_RESERVE_SENSORS
        if options.get(
            CONF_EMERGENCY_RESERVE_ENABLED, DEFAULT_EMERGENCY_RESERVE_ENABLED
        )
        else SENSORS
    )
    descriptions = descriptions + STEERING_SENSORS
    if options.get(CONF_EV_PLANNING_ENABLED, False) is True:
        descriptions = descriptions + EV_PLAN_SENSORS
    if ev_options(coordinator).get("ev_shadow_joint_enabled"):
        descriptions = (*descriptions, DESTINATION_SENSOR)
    descriptions = descriptions + _trend_descriptions(options)
    payback = _payback_descriptions(coordinator)
    descriptions = descriptions + payback
    if _payback_total_possible(payback):
        descriptions = (*descriptions, PAYBACK_TOTAL_SENSOR)
    descriptions = descriptions + _expectation_descriptions(options, coordinator)
    if _has_boiler_options(options):
        descriptions = (*descriptions, BOILER_LEGIONELLA_NEXT_SENSOR)
    if outage_detection_configured(options):
        descriptions = descriptions + OUTAGE_SENSORS
    if not has_deferrable_device(options):
        descriptions = tuple(
            d for d in descriptions if d.key != SENSOR_NG_START_ADVICE_TIME
        )
    # Only False drops it: unknown (not computed yet) keeps today's behaviour.
    if getattr(coordinator, "tariff_auto_confirm_possible", None) is False:
        descriptions = tuple(
            d for d in descriptions if d.key != SENSOR_NG_TARIFFS_UPDATED
        )
    return descriptions


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlphaEmsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Alpha EMS sensors."""
    coordinator: AlphaEmsCoordinator = entry.runtime_data
    await async_load_steering_texts(hass)
    descriptions = created_sensor_descriptions(coordinator)
    created = {d.key for d in descriptions}
    remove_sensor_registry_entries(
        hass,
        entry,
        (
            _option_gated_sensor_keys()
            | _PAYBACK_TOTAL_REMOVAL_KEYS
            | _RETIRED_SENSOR_KEYS
            | {SENSOR_NG_TARIFFS_UPDATED}
        )
        - created,
    )
    async_add_entities(
        (AlphaEmsUnrecordedSensor if description.unrecorded else AlphaEmsSensor)(
            coordinator, description
        )
        for description in descriptions
    )


def _outage_data(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    data = coordinator.data
    outage = data.get("outage") if isinstance(data, dict) else None
    return outage if isinstance(outage, dict) else None


def _outage_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    outage = _outage_data(coordinator)
    if outage is None:
        return {}
    return {
        "since": outage.get("since"),
        "reason": outage.get("reason"),
        "sources": dict(outage.get("sources") or {}),
    }


def _shadow_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    shadow = getattr(coordinator, "outage_shadow", None)
    decision = getattr(shadow, "decision", None)
    return None if decision is None else build_report(decision)


def _shadow_decision(coordinator: AlphaEmsCoordinator) -> Any:
    shadow = getattr(coordinator, "outage_shadow", None)
    return getattr(shadow, "decision", None)


def _outage_status_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any] | None:
    """Bounded per-area / per-device status of the shadow decision.

    Only the devices and areas selected in the options are looked up; the
    published labels are the user's own (area name, device name set by the
    user), never an entity id.
    """
    decision = _shadow_decision(coordinator)
    if decision is None:
        return None
    options = entry_options(coordinator)
    hass = coordinator.hass
    area_reg = ar.async_get(hass)
    device_reg = dr.async_get(hass)
    areas: dict[str, tuple[str | None, str | None]] = {}
    for area_id in options.get(CONF_OUTAGE_AREAS) or ():
        area = area_reg.async_get_area(area_id) if isinstance(area_id, str) else None
        areas[str(area_id)] = (getattr(area, "name", None), None)
    devices: dict[str, tuple[str | None, str | None]] = {}
    for device_id in options.get(CONF_OUTAGE_DEVICES) or ():
        entry = device_reg.async_get(device_id) if isinstance(device_id, str) else None
        devices[str(device_id)] = (
            getattr(entry, "name_by_user", None),
            getattr(entry, "area_id", None),
        )
    return build_status(decision, areas, devices)


def _outage_mode_value(coordinator: AlphaEmsCoordinator) -> str | None:
    mode = getattr(_shadow_decision(coordinator), "mode", None)
    return mode if mode in OUTAGE_MODES else None


OUTAGE_NO_DECISION = "no_decision"


def _outage_reason(coordinator: AlphaEmsCoordinator) -> str | None:
    """Why the outage figures are unknown; ``None`` when they can be computed."""
    if _shadow_decision(coordinator) is None:
        return OUTAGE_NO_DECISION
    capacity = getattr(getattr(coordinator, "config", None), "battery_capacity_kwh", 0)
    if not isinstance(capacity, (int, float)) or capacity <= 0:
        return "no_battery_capacity"
    if coordinator._read_soc_percent() is None:
        return "soc_unavailable"
    if coordinator._read_house_load_w() is None:
        return "load_unavailable"
    return None


def _outage_reason_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    return {"reason": _outage_reason(coordinator)}


def _outage_enum_state(mode: Any) -> str:
    """A mode the enum sensors may publish; anything else is ``no_decision``."""
    return mode if mode in OUTAGE_MODES else OUTAGE_NO_DECISION


def _outage_mode_state(coordinator: AlphaEmsCoordinator) -> str:
    return _outage_mode_value(coordinator) or OUTAGE_NO_DECISION


def _outage_budget(coordinator: AlphaEmsCoordinator) -> Any:
    return getattr(_shadow_decision(coordinator), "budget", None)


def _positive_finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) and out > 0 else None


def _outage_autonomy_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Hours the budget carries the current load; ``None`` when unknown."""
    budget = _outage_budget(coordinator)
    load_w = _positive_finite(getattr(budget, "load_w", None))
    kwh = getattr(budget, "total_kwh", None)
    if load_w is None or isinstance(kwh, bool) or not isinstance(kwh, (int, float)):
        return None
    if not math.isfinite(kwh) or kwh < 0:
        return None
    return round(kwh / (load_w / 1000.0), 1)


def _outage_savings_value(coordinator: AlphaEmsCoordinator) -> float | None:
    """Sheddable load in W: an upper bound of what shedding can save.

    Normal mode sheds nothing, so the saving is a known 0. Without a mode or
    a sheddable-load figure the value is unknown, never 0.
    """
    mode = _outage_mode_value(coordinator)
    if mode is None:
        return None
    if mode == OUTAGE_MODE_NORMAL:
        return 0.0
    sheddable = getattr(_outage_budget(coordinator), "sheddable_load_w", None)
    if isinstance(sheddable, bool) or not isinstance(sheddable, (int, float)):
        return None
    return float(sheddable) if math.isfinite(sheddable) and sheddable >= 0 else None


SENSOR_STEERING_STATUS = "steering_status"


async def async_load_steering_texts(hass: HomeAssistant) -> None:
    """Load the reason and step texts in the user's language (en as fallback).

    Read once at setup, so a language change shows after a reload, like the other
    texts the integration builds itself.
    """
    texts: dict[str, str] = {}
    for language in ("en", hass.config.language):
        loaded = await async_get_translations(hass, language, "exceptions", [DOMAIN])
        head = f"component.{DOMAIN}.exceptions."
        for key, value in loaded.items():
            if key.startswith(head + STEERING_TEXT_PREFIX) and key.endswith(".message"):
                texts[key[len(head) : -len(".message")]] = value
    hass.data[STEERING_TEXTS_KEY] = texts


def _steering_report(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    hass = getattr(coordinator, "hass", None)
    data = getattr(hass, "data", None)
    texts = data.get(STEERING_TEXTS_KEY) if isinstance(data, dict) else None
    return steering_report(coordinator, texts)


def _steering_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    report = _steering_report(coordinator)
    blockers = report["blockers"]
    first = blockers[0] if blockers else None
    return {
        "reason": None if first is None else first["reason"],
        "next_step": None if first is None else first["step"],
        "blocker_count": len(blockers),
        "blockers": blockers,
        "informational": report["informational"],
        "devices": report["devices"],
    }


STEERING_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    AlphaEmsSensorDescription(
        key=SENSOR_STEERING_STATUS,
        translation_key=SENSOR_STEERING_STATUS,
        name="Steering status",
        icon="mdi:steering",
        entity_category=EntityCategory.DIAGNOSTIC,
        device_class=SensorDeviceClass.ENUM,
        options=list(STEERING_STATE_OPTIONS),
        value_fn=lambda c: _steering_report(c)["state"].replace(".", "_"),
        attributes_fn=_steering_attributes,
    ),
)


def _outage_state_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    return _with_value_reason(
        coordinator,
        "outage_state",
        _outage_attributes(coordinator),
        lambda c: (_outage_data(c) or {}).get("state"),
    )


def _outage_shadow_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    return _with_value_reason(
        coordinator,
        "outage_shadow_decision",
        dict(_shadow_report(coordinator) or {}),
        lambda c: (_shadow_report(c) or {}).get("mode"),
    ) | _outage_reason_attributes(coordinator)


def _outage_status_attributes(coordinator: AlphaEmsCoordinator) -> dict[str, Any]:
    report = _outage_status_report(coordinator)
    return _with_value_reason(
        coordinator,
        "outage_status",
        dict(report or {}),
        lambda c: (report or {}).get("mode"),
    ) | _outage_reason_attributes(coordinator)


SENSOR_OUTAGE_STATE = "outage_state"
SENSOR_OUTAGE_SHADOW_DECISION = "outage_shadow_decision"

OUTAGE_SENSORS: tuple[AlphaEmsSensorDescription, ...] = (
    AlphaEmsSensorDescription(
        key=SENSOR_OUTAGE_STATE,
        name="Outage state",
        icon="mdi:transmission-tower-off",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: (_outage_data(c) or {}).get("state"),
        attributes_fn=_outage_state_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_OUTAGE_SHADOW_DECISION,
        name="Outage shadow decision",
        icon="mdi:shield-search",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key=SENSOR_OUTAGE_SHADOW_DECISION,
        device_class=SensorDeviceClass.ENUM,
        options=[*OUTAGE_MODES, OUTAGE_NO_DECISION],
        value_fn=lambda c: _outage_enum_state((_shadow_report(c) or {}).get("mode")),
        attributes_fn=_outage_shadow_attributes,
    ),
    # The next three stay available and report ``unknown`` when an input is
    # missing, so an unknown figure is never shown as 0.
    AlphaEmsSensorDescription(
        key=SENSOR_OUTAGE_MODE,
        translation_key=SENSOR_OUTAGE_MODE,
        icon="mdi:transmission-tower-off",
        device_class=SensorDeviceClass.ENUM,
        options=[*OUTAGE_MODES, OUTAGE_NO_DECISION],
        value_fn=_outage_mode_state,
        attributes_fn=_outage_reason_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_OUTAGE_AUTONOMY,
        translation_key=SENSOR_OUTAGE_AUTONOMY,
        icon="mdi:battery-clock",
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=_outage_autonomy_value,
        attributes_fn=_outage_reason_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_OUTAGE_SAVINGS,
        translation_key=SENSOR_OUTAGE_SAVINGS,
        icon="mdi:flash-off",
        # The value is the sheddable load in W (a power, an upper bound of the
        # saving), so W is right; the device class states it.
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0,
        value_fn=_outage_savings_value,
        attributes_fn=_outage_reason_attributes,
    ),
    AlphaEmsSensorDescription(
        key=SENSOR_OUTAGE_STATUS,
        translation_key=SENSOR_OUTAGE_STATUS,
        icon="mdi:format-list-checks",
        device_class=SensorDeviceClass.ENUM,
        options=[*OUTAGE_MODES, OUTAGE_NO_DECISION],
        value_fn=lambda c: _outage_enum_state(
            (_outage_status_report(c) or {}).get("mode")
        ),
        attributes_fn=_outage_status_attributes,
    ),
)


class AlphaEmsSensor(CoordinatorEntity[AlphaEmsCoordinator], SensorEntity):
    """A coordinator-backed Alpha EMS sensor."""

    _attr_has_entity_name = True
    entity_description: AlphaEmsSensorDescription

    def __init__(
        self,
        coordinator: AlphaEmsCoordinator,
        description: AlphaEmsSensorDescription,
    ) -> None:
        """Bind the sensor to its coordinator and description."""
        super().__init__(coordinator)
        self.entity_description = description
        # Reset by a reload, which costs one redundant "planned" line and buys
        # not persisting a logbook cursor. The alternative -- storing it -- would
        # make an observational surface a thing that can be restored wrong.
        self._activity: ActivityState | None = None
        entry = coordinator.entry
        # Config-entry scoped, so two Alpha EMS instances never collide.
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Alpha EMS",
            model=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Return whether the sensor has a value to show."""
        fn = self.entity_description.available_fn
        return super().available and (fn is None or fn(self.coordinator))

    @property
    def suggested_object_id(self) -> str | None:
        """Keep the id of every sensor English, whatever the instance language.

        Home Assistant would derive a new install's id from the translated
        name, so a Dutch instance would get ``sensor.alpha_ems_verwachte_...``.
        The English description name pins the id instead; sensors that carry
        no description name keep Home Assistant's default.
        """
        name = self.entity_description.name
        if isinstance(name, str):
            return name
        return super().suggested_object_id

    @property
    def native_value(self) -> float | int | str | datetime | None:
        """Return the current sensor value."""
        return self.entity_description.value_fn(self.coordinator)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit; the price sensors use the HA currency per kWh (#551)."""
        if self.entity_description.key in (SENSOR_IMPORT_PRICE, SENSOR_EXPORT_PRICE):
            return f"{self.hass.config.currency}/kWh"
        unit = super().native_unit_of_measurement
        if unit == CURRENCY_EURO:
            # One currency rule for every money sensor: the HA currency.
            return self.hass.config.currency
        return unit

    @property
    def last_reset(self) -> datetime | None:
        """Return the start of the accounting period, if the sensor has one."""
        fn = self.entity_description.last_reset_fn
        return None if fn is None else fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the sensor's small attribute set."""
        description = self.entity_description
        attrs = (
            {}
            if description.attributes_fn is None
            else dict(description.attributes_fn(self.coordinator))
        )
        if (
            attrs.get("unavailable_reason") is None
            and self.available
            and self.native_value is None
        ):
            reason = unavailable_reason(self.coordinator, description.key)
            if reason is not None:
                _write_reason(attrs, reason)
        return attrs

    async def async_added_to_hass(self) -> None:
        """Subscribe, then file the opening Activity line if one is due.

        Here as well as on every update, because a plan that already exists at
        startup would otherwise go unrecorded until it next changed -- and the
        line a user most wants after a restart is the one saying what the
        integration currently intends.
        """
        await super().async_added_to_hass()
        self._file_activity()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write the new state, and file an Activity line if one is due."""
        self._file_activity()
        super()._handle_coordinator_update()

    @callback
    def _file_activity(self) -> None:
        """Fire one logbook entry, or nothing.

        Wrapped, because Activity is decoration. A refresh that cannot render a
        sentence must still publish its state: the entry is what is lost, never
        the figure.
        """
        activity_fn = self.entity_description.activity_fn
        if activity_fn is None:
            return
        try:
            entry = activity_fn(self.coordinator, self._activity)
            if entry is None:
                return
            payload = logbook_payload(entry, domain=DOMAIN, entity_id=self.entity_id)
        except Exception:
            _LOGGER.debug("activity entry could not be built", exc_info=True)
            return
        # Advanced only once the payload is built, so a failure retries rather
        # than swallowing the transition it failed on.
        self._activity = entry.state
        self.hass.bus.async_fire(EVENT_LOGBOOK_ENTRY, payload)


#: Attribute names kept out of the recorder, for sensors with ``unrecorded=True``.
#: Home Assistant reads ``_unrecorded_attributes`` per entity class, so the set
#: is shared by every sensor that uses the subclass below.
#: ``quarters``: the LP series (#530). ``prices``: the price series (#551).
#: ``today_accounting`` and ``plan``: the two
#: largest nested blocks of ``economic_value`` (#531); both stay in the
#: diagnostics download, and the flat ``realised_*`` projections stay recorded.
#: ``lp_house_load_kw``: the LP load series on the expected-load sensors (#542).
#: ``net_return_after_wear`` (#5660): the recorded attributes were over 16384
#: bytes (36183 measured on a full fixture). The five largest families go:
#: per-regime ``_reason`` 8135, ``_reason`` 4735, per-regime ``_reason_code``
#: 3571, ``_missing_first`` 2946, ``_missing_last`` 2890 bytes; about 13.9 kB
#: stay. All stay on the live state; names come from
#: ``unrecorded_six_figure_attributes``.
UNRECORDED_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "quarters",
        "today_accounting",
        "plan",
        "prices",
        "lp_house_load_kw",
        "plan_vs_executed",
        # net_return_after_wear (#5660): six-figure reasons and gap edges.
        *unrecorded_six_figure_attributes(),
    }
)


class AlphaEmsUnrecordedSensor(AlphaEmsSensor):
    """An Alpha EMS sensor whose large attributes are not recorded (#530)."""

    _unrecorded_attributes = UNRECORDED_ATTRIBUTES
