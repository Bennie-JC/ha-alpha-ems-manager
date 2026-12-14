"""Shadow runner: plans with the LP next to the legacy plan and never sends.

Read-only by design. It reads the coordinator through the bridge, solves in an
executor job and keeps the last outcome and timings for diagnostics. It has no
import of, and no path to, the dispatch, adapter or control modules.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

import numpy as np
from homeassistant.util import dt as dt_util

from .airco_write import AircoWriteState, async_write_airco_setpoint
from .boiler_write import BoilerWriteState, async_write_boiler_setpoint
from .const import (
    AIRCO_LEARNED_A_MAX,
    AIRCO_LEARNED_A_MIN,
    AIRCO_OUTDOOR_RANGE_C,
    BOILER_AMBIENT_C,
    BOILER_DAILY_DRAW_KWH_TH,
    BOILER_LEGIONELLA_MIN_C,
    BOILER_LOSS_PER_STEP,
    BOILER_TEMP_RANGE_C,
    CHARGE_CAMPAIGN_HYSTERESIS_KWH,
    CONF_AIRCO_COOL_ABOVE_C,
    CONF_AIRCO_HEAT_BELOW_C,
    CONF_AIRCO_INDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_OUTDOOR_TEMPERATURE_ENTITY,
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_AIRCO_POWER_MAX_KW,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    CONF_EV_CHARGER_ENTITY,
    CONF_HORIZON_EXTENDED_ENABLED,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_STEERING,
    CONF_WEATHER_ENTITY,
    CONF_WEATHER_LOAD_ENABLED,
    DEFAULT_AIRCO_COOL_ABOVE_C,
    DEFAULT_AIRCO_HEAT_BELOW_C,
    DEFAULT_AIRCO_POWER_MAX_KW,
    DEFAULT_ALLOW_GRID_CHARGING,
    DEFAULT_BOILER_POWER_MAX_KW,
    DEFAULT_BOILER_T_MAX_C,
    DEFAULT_BOILER_T_MIN_C,
    DEFAULT_BOILER_VOLUME_L,
    ECONOMIC_REASON_RESERVE_RECOVERY,
    EMS_MAX_PRICE_AGE_MINUTES,
    EMS_MAX_PV_FORECAST_AGE_MINUTES,
    EXECUTION_INTENT_NET_EXPORT,
    MAX_BOILER_POWER_MAX_KW,
    MAX_BOILER_TEMP_C,
    MAX_BOILER_VOLUME_L,
    MIN_BOILER_POWER_MAX_KW,
    MIN_BOILER_TEMP_C,
    MIN_BOILER_VOLUME_L,
    MIN_CHARGE_CAMPAIGN_KWH,
    NG_FALLBACK_REASON_OPTIONS,
    RESERVE_REASONS,
    PurchaseClass,
    canonical_reserve_reason,
)
from .discharge_cutoff_read import read_discharge_cutoff_percent
from .easee_write import EvWriteState, async_write_ev_limit
from .ems.emergency_reserve.recovery_status import recovery_status
from .ems.emergency_reserve.runtime import (
    EmergencyReserveRuntime,
    physical_floor_percent,
)
from .ems.ev.capabilities import choose_control
from .ems.ev.conflict import detect_conflict
from .ems.ev.const import CONTROL_NONE, HEALTH_OK, REASON_ALREADY_AT_TARGET
from .ems.ev.health import assess_reading
from .ems.ev.outage_rule import REASON_OUTAGE, ev_allowed_by_outage
from .ems.ev.plan_view import EvPlanView, build_view, decision_reason
from .ems.execution.airco import (
    BASE_SETPOINT_MAX_C,
    BASE_SETPOINT_MIN_C,
    AircoIntent,
    airco_intent,
)
from .ems.execution.boiler import BoilerIntent, boiler_intent
from .ems.execution.capability import ActuatorCapability
from .ems.execution.decision import QuarterDecision, attach_decisions
from .ems.execution.ev import EvIntent, ev_intent
from .ems.execution.executability import PlanLimits
from .ems.execution.ownership import OwnershipState, decide
from .ems.execution.purchase_class import classify_purchase
from .ems.execution.steerability import NonSteerableStats, count_non_steerable
from .ems.execution.steering import Steering, parse_steering
from .ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_EXPORT,
    RowSpec,
    plan_to_quarter_rows,
    rows_for_intent,
    simultaneous_battery_reason,
)
from .ems.forecast.challenger import read_gate
from .ems.forecast.device_roles import resolve_device_roles
from .ems.forecast.multiday import extend_days, extend_load_days
from .ems.forecast.price import PriceForecaster
from .ems.forecast.run_profile import learn_run_profile
from .ems.forecast.signature_roles import VARIANT_AIRCO_BASE, select_load_models
from .ems.forecast.thermal import CopParams
from .ems.forecast.types import ForecastSeries
from .ems.forecast.weather_fallback import select_weather
from .ems.forecast.weather_load import SLOTS_PER_DAY, weather_load_series
from .ems.forecast.weather_sigma import sigma_k
from .ems.insight.accounting import (
    StepFlow,
    aggregate,
    battery_throughput_dc_kwh,
    step_flow_from_dict,
    step_flow_to_dict,
)
from .ems.insight.decision_text import explain_decision
from .ems.insight.ev_metrics import EvStep, EvWeek, merge_steps, weekly_ev_metrics
from .ems.insight.plan_execution import PlanExecutionTrace
from .ems.insight.recovery_label import (
    RecoveryContext,
    RecoveryStep,
    classify_recovery,
)
from .ems.insight.snapshot import build_snapshot
from .ems.insight.start_advice import StartAdvice, best_start_window
from .ems.insight.trading_gain import trading_gain_vs_self_consumption_eur
from .ems.optimizer.hold_rounding import round_to_hold
from .ems.optimizer.model import recovery_shortfall_kwh
from .ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
    solve_plan,
)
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
    EvState,
    _soc_fraction,
    ev_spec_from_state,
    import_limit_kw,
)
from .ems.planner.fallback import (
    RECOVERY_CYCLES,
    FallbackChain,
    FallbackReason,
    choose,
)
from .ems.planner.loop import PlannerLoop, PlannerOutcome
from .ems.planner.restart_marker import (
    PLAN_SLOT,
    FirstActionGate,
    plan_snapshot_valid,
)
from .ems.planner.timing import STATUS_ERROR, STATUS_OK, STATUS_TIMEOUT, SolveTimings
from .ems.reserve_model.recovery_mode import resolve_recovery_mode
from .ems.tariffs.all_in import AllInPriceService
from .ems.tariffs.assessment import (
    TariffAssessment,
    assess_tariffs,
    assess_tariffs_by_step,
)
from .ems.tariffs.from_options import (
    TariffOptions,
    config_rule_statuses,
    options_from_config,  # noqa: F401  (re-exported for callers and tests)
    priced_intervals,
    priced_intervals_checked,
)
from .ems.tariffs.model import TariffRules
from .ems.tariffs.rules import DUTCH_RULES, netting_active_at
from .ems.tariffs.year_totals import (
    StatPoint,
    YearTotals,
    resolve_year_totals,
    year_start_utc,
)
from .ems_bridge import (
    MAX_STEPS,
    MAX_STEPS_EXTENDED,
    MIN_STEPS,
    OK,
    AircoInputs,
    BoilerInputs,
    BridgeSnapshot,
    LaterOutlook,
    build_problem_inputs,
    entry_options,
)
from .ems_history import (
    add_back_flexible,
    base_quarter_kwh,
    corrected_pv_series,
    flex_roles,
    history_from_days,
    learned_load_series,
    remember_issued,
    role_quarter_means,
)
from .ems_ledger_store import NettingYtd
from .ems_plan_view import LpPlanView, build_plan_view
from .ev_adapter import EvAdapterState, async_write_ev, ev_capabilities
from .storage import interval_start_utc
from .storage_reader import learned_days
from .weather_select import learned_sigma_table, select_inputs
from .year_stats import async_read_year_points

_LOGGER = logging.getLogger(__name__)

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


def _boiler_build(
    coordinator: Any, options: Mapping[str, Any], horizon_steps: int
) -> tuple[str, BoilerInputs | None]:
    """Planning state and, only when ``active``, the buffer inputs. Never raises."""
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
    if (
        power is None
        or volume is None
        or t_min is None
        or t_max is None
        or t_min > t_max
        or t_max < BOILER_LEGIONELLA_MIN_C
    ):
        if not _boiler_invalid_logged:
            _boiler_invalid_logged = True
            _LOGGER.info("Boiler planning is on but its options are invalid")
        return BOILER_STATE_INVALID_OPTIONS, None
    start = _temperature(
        coordinator,
        options.get(CONF_BOILER_TEMPERATURE_ENTITY),
        bounds=BOILER_TEMP_RANGE_C,
    )
    if start is None:
        if not _boiler_no_signal_logged:
            _boiler_no_signal_logged = True
            _LOGGER.info("Boiler planning is on but no temperature reading exists")
        return BOILER_STATE_NO_SIGNAL, None
    return BOILER_STATE_ACTIVE, BoilerInputs(
        power_max_kw=power,
        volume_l=volume,
        t_min_c=t_min,
        t_max_c=t_max,
        start_temp_c=start,
        loss_per_step=BOILER_LOSS_PER_STEP,
        t_amb_c=(BOILER_AMBIENT_C,) * horizon_steps,
        draw_kwh_th=(BOILER_DAILY_DRAW_KWH_TH / 96,) * horizon_steps,
        legionella_min_c=BOILER_LEGIONELLA_MIN_C,
        legionella_by_step=None,
    )


def boiler_planning_state(coordinator: Any, options: Mapping[str, Any]) -> str:
    """Why boiler planning is on or off (off, invalid_options, ...)."""
    return _boiler_build(coordinator, options, 1)[0]


def boiler_from_options(
    coordinator: Any, options: Mapping[str, Any], horizon_steps: int = MAX_STEPS
) -> BoilerInputs | None:
    """Boiler buffer inputs; ``None`` unless planning is on, the options are valid
    and a real temperature reading exists.

    Never raises. An invalid value or a missing reading logs one INFO line per
    process (no entity id). The temperature entity is required for planning:
    there is no default start temperature, so an unreadable sensor means no LP
    boiler load and no write intent.
    """
    return _boiler_build(coordinator, options, horizon_steps)[1]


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
    """The entry when it is a mapping with ``status == "learned"``, else ``None``."""
    if isinstance(entry, Mapping) and entry.get("status") == "learned":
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


def airco_from_options(
    coordinator: Any,
    options: Mapping[str, Any],
    horizon_steps: int = MAX_STEPS,
    *,
    now: datetime | None = None,
    weather: Any = None,
) -> AircoInputs | None:
    """Local airco inputs; ``None`` when off or a real reading is missing.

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
    if options.get(CONF_AIRCO_PLANNING_ENABLED, False) is not True:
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
    )


_STEP = timedelta(minutes=15)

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


_EV_CONNECTED = frozenset({"on", "connected", "plugged_in", "charging", "true"})
_EV_DISCONNECTED = frozenset(
    {"off", "disconnected", "unplugged", "not_connected", "false"}
)


def ev_options(coordinator: Any) -> dict[str, Any]:
    """The entry's data and options merged (options win); read only."""
    entry = getattr(coordinator, "entry", None)
    return {**(entry.data or {}), **(entry.options or {})} if entry else {}


def _read_entity(
    hass: Any, options: Mapping[str, Any], key: str, kind: str, now: datetime
) -> tuple[float | None, str | None]:
    """One numeric EV sensor as ``(value, health)``; ``(None, None)`` if unset."""
    entity_id = options.get(key)
    if not entity_id:
        return None, None
    state = hass.states.get(entity_id)
    raw = getattr(state, "state", None)
    changed = getattr(state, "last_changed", None)
    health = assess_reading(
        raw, changed if isinstance(changed, datetime) else None, now, kind=kind
    )
    if health != HEALTH_OK:
        return None, health
    value = float(raw)
    unit = (getattr(state, "attributes", None) or {}).get("unit_of_measurement")
    if kind == "power" and unit == "W":
        value /= 1000.0
    return value, health


def read_ev_state(
    hass: Any, options: Mapping[str, Any], now: datetime | None = None
) -> EvState:
    """Read the configured charger and car entities as plain values (no HA types).

    A missing entity, ``unavailable``, ``unknown`` or any state that is not a
    known connected/disconnected word is unknown (``connected`` is None). The
    optional SoC, power and energy sensors carry a health (``ems.ev.health``).
    """
    now = now or datetime.now(UTC)
    soc, soc_health = _read_entity(hass, options, "ev_soc_entity", "soc", now)
    power, power_health = _read_entity(hass, options, "ev_power_entity", "power", now)
    energy, energy_health = _read_entity(
        hass, options, "ev_energy_added_entity", "energy", now
    )
    extra = {
        "soc": soc,
        "soc_health": soc_health,
        "power_kw": power,
        "power_health": power_health,
        "energy_kwh": energy,
        "energy_health": energy_health,
    }
    entity_id = options.get("ev_charger_entity")
    if not entity_id:
        return EvState(None, **extra)
    state = hass.states.get(entity_id)
    value = str(getattr(state, "state", "") or "").strip().lower()
    if value in _EV_CONNECTED:
        return EvState(True, **extra)
    if value in _EV_DISCONNECTED:
        return EvState(False, **extra)
    return EvState(None, **extra)


@dataclass(frozen=True)
class EvShadow:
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
        }


def _plan_view_with_expectation(
    plan: Any,
    problem: Any,
    now: datetime,
    tz: tzinfo,
    actual_so_far_kwh: float = 0.0,
) -> LpPlanView:
    """Plan view with its expectation; a failing expectation keeps the plan."""
    try:
        return build_plan_view(
            plan, problem, now, tz, actual_so_far_kwh=actual_so_far_kwh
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
) -> tuple[list[float], list[float]]:
    """Append the local price forecast (P50) after the last supplier price.

    Returns only the added import and export prices. Nothing is added without
    tariff options, without history, when the supplier series already covers the
    horizon or when a supplier price exists after the first gap (an interior
    hole is never filled). Any failure adds nothing.
    """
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

        return AllInPriceService.prices(
            market, starts, opts, view.tz, effective_rules()
        )
    except Exception as err:
        _LOGGER.warning(
            "EMS price extension failed, keeping supplier prices (%s: %s)",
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


def _quarter_floor(now: datetime) -> datetime:
    """The UTC start of the quarter hour that contains ``now``."""
    now_utc = now.astimezone(UTC)
    return now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % _STEP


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
    return RecoveryContext(float(floor), shortfall, soc)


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


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _modelled_roles(coordinator: Any, options: Mapping[str, Any]) -> frozenset[str]:
    """Roles the Problem models as an asset (never added back to the load)."""
    roles: set[str] = set()
    if airco_from_options(coordinator, options) is not None:
        roles.add("airco")
    if boiler_from_options(coordinator, options) is not None:
        roles.add("boiler")
    return frozenset(roles)


def _add_back(
    coordinator: Any, series: ForecastSeries, flex: frozenset[str], tz: Any
) -> ForecastSeries:
    """Add the 14-day mean of every classified flexible role that is not modelled."""
    days = learned_days(coordinator)
    modelled = _modelled_roles(coordinator, entry_options(coordinator))
    steps = len(series.p50)
    local = [
        (series.start + timedelta(minutes=series.step_minutes * i)).astimezone(tz)
        for i in range(steps)
    ]
    slots = [t.hour * 4 + t.minute // 15 for t in local]
    role_means = {
        role: [means[slot] for slot in slots]
        for role in sorted(flex)
        for means in (role_quarter_means(days, role),)
    }
    extra = add_back_flexible([0.0] * steps, role_means, modelled)
    return replace(
        series,
        p10=tuple(v + e for v, e in zip(series.p10, extra, strict=True)),
        p50=tuple(v + e for v, e in zip(series.p50, extra, strict=True)),
        p90=tuple(v + e for v, e in zip(series.p90, extra, strict=True)),
    )


class _BaseSignature:
    """The stored base-load signature (``thermal["base"]``) as a daily-kWh model."""

    def __init__(self, state: Mapping[str, Any]) -> None:
        self.status = str(state["status"])
        self._k0 = float(state["k0"])
        self._k_h = float(state["k_h"])
        self._k_c = float(state["k_c"])
        self._t_heat = float(state["t_heat"])
        self._t_cool = float(state["t_cool"])

    def predict(self, temp_c: float) -> float:
        return (
            self._k0
            + self._k_h * max(self._t_heat - temp_c, 0.0)
            + self._k_c * max(temp_c - self._t_cool, 0.0)
        )


def _base_profile(coordinator: Any, view: RefreshView, flex: frozenset[str]) -> Any:
    """Mean base kWh per wall-clock quarter slot of the learned days (NaN = none)."""
    sums = [0.0] * SLOTS_PER_DAY
    counts = [0] * SLOTS_PER_DAY
    for record in learned_days(coordinator, before=view.today):
        if record.interval_count != SLOTS_PER_DAY:
            continue
        for i in range(SLOTS_PER_DAY):
            roles = {
                r: (record.role_kwh.get(r) or [None] * SLOTS_PER_DAY)[i] for r in flex
            }
            value = base_quarter_kwh(
                record.measured[i], record.ev[i], record.ev_expected[i], roles, flex
            )
            if value is not None:
                sums[i] += value
                counts[i] += 1
    return np.array(
        [s / c if c else math.nan for s, c in zip(sums, counts, strict=True)]
    )


def _weather_load(
    coordinator: Any,
    now: datetime,
    view: RefreshView,
    legacy: ForecastSeries | None,
) -> ForecastSeries | None:
    """The weather-driven house load, or ``None`` to use the next source.

    ``None`` when neither the option is on nor the challenger gate has
    switched, the airco is modelled (the series is a whole-house total), an
    input is missing or anything raises.
    """
    options = entry_options(coordinator)
    try:
        enabled = (
            options.get(CONF_WEATHER_LOAD_ENABLED, False) is True
            or read_gate(coordinator.ems_learned)["switched"] is True
        )
    except Exception as err:
        _LOGGER.debug("EMS challenger gate not readable (%s)", err)
        enabled = options.get(CONF_WEATHER_LOAD_ENABLED, False) is True
    if not enabled:
        return None
    try:
        if "airco" in _modelled_roles(coordinator, options):
            _LOGGER.debug("Weather load skipped: the airco is modelled separately")
            return None
        weather = getattr(coordinator, "weather", None)
        base = coordinator.ems_learned.thermal.get("base")
        if weather is None or not isinstance(base, Mapping):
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
            return None
        flex = flex_roles(resolve_device_roles(options))
        series, _status = weather_load_series(
            _BaseSignature(base),
            _base_profile(coordinator, view, flex),
            np.array(selection.temperature_c, dtype=float),
            np.array([sigma_k(h) for h in selection.lead_h], dtype=float),
            now,
            start,
            view.tz,
            sigma_table=learned_sigma_table(coordinator),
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
    if not flex:
        _remember_challenger(coordinator, series, start)
    return series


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


def _load_series(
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
                learned = _add_back(coordinator, learned, flex, view.tz)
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


def _pv_series(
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
                view.tz, now, load, view.today + timedelta(days=2), 2, history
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
    if pv is None:
        return None
    totals: list[float] = []
    for offset in (2, 3):
        forecast = view.pv_forecasts.get(view.today + timedelta(days=offset))
        values = _day_values(forecast)
        if values is None or any(v is None for v in values):
            break
        totals.append(float(sum(values)))
    if not totals:
        return pv
    try:
        coarse = extend_days(
            view.tz, now, view.today + timedelta(days=2), len(totals), totals
        ).series
    except ValueError:
        return pv
    if pv.start + len(pv.p50) * _STEP != coarse.start:
        return pv
    return _make(pv.start, now, [*pv.p50, *coarse.p50])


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
) -> LaterOutlook | None:
    """Outlook for the day after the horizon, ``None`` unless the data exists.

    Only without the extended horizon (it plans days +2 and +3 itself). The
    expected surplus is the day +2 PV total minus the expected load, floored at
    0 (P50 only). The expected load repeats tomorrow's last 96 quarters, like
    ``_extended_load``. No supplier prices exist beyond the horizon: the last 96
    import and export quarters stand in, as in ``terminal_for_horizon``.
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
    return LaterOutlook(
        import_prices=tuple(imports[-96:]),
        export_prices=tuple(exports[-96:]),
        expected_load_kwh=load_kwh,
        expected_surplus_kwh=max(0.0, pv_kwh - load_kwh),
    )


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
    horizon_steps = MAX_STEPS_EXTENDED if extended else MAX_STEPS
    if extended:
        count = view.today_interval_count + tomorrow_count
        flex = flex_roles(resolve_device_roles(entry_options(coordinator)))
        load, load_extension = _extended_load(
            load, count, now, view, _base_history(coordinator, view, flex)
        )
        if sources is not None and load_extension is not None:
            sources["load_extension"] = load_extension
        pv = _extended_pv(pv, view, now) if pv is not None else None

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
    supplier_steps = len(imports)
    netting_quarters, feed_in_prices = _netting_context(
        cfg, view, first, by_start, supplier_steps
    )
    add_imp, add_exp = _extend_prices(
        cfg, view, now, first, by_start, imports, exports, horizon_steps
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
    return BridgeSnapshot(
        now=now,
        tariffs_confirmed=assessment.confirmed and by_step.confirmed,
        tariff_reasons=tuple(sorted({*assessment.reasons, *by_step.reasons})),
        tariff_blocked_steps=by_step.blocked,
        tariff_global_block=not assessment.confirmed,
        soc_kwh=soc,
        battery_capacity_kwh=cfg.battery_capacity_kwh,
        battery_min_soc_percent=physical_floor_percent(
            cfg.battery_min_soc_percent,
            entry_options(coordinator),
            read_discharge_cutoff_percent(getattr(coordinator, "hass", None)),
        ),
        battery_max_charge_kw=cfg.battery_max_charge_kw,
        battery_max_discharge_kw=cfg.battery_max_discharge_kw,
        battery_round_trip_efficiency_percent=(
            cfg.battery_round_trip_efficiency_percent
        ),
        battery_round_trip_learned=getattr(learned, "round_trip", None),
        battery_round_trip_confidence=(
            learned_confidence.get("round_trip")
            if isinstance(learned_confidence, Mapping)
            else None
        ),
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
        year_totals=resolve_year_totals(
            year_points[0],
            year_points[1],
            getattr(getattr(coordinator, "ledger", None), "netting_ytd", NettingYtd()),
            now,
            view.tz,
        ),
        pv_curtail_supported=options.get(CONF_PV_CURTAIL_SUPPORTED, False) is True,
        steering=str(parse_steering(options.get(CONF_STEERING))),
        airco=airco_from_options(
            coordinator,
            options,
            horizon_steps,
            now=now,
            weather=getattr(coordinator, "weather", None),
        ),
        boiler=boiler_from_options(coordinator, options, horizon_steps),
        later_outlook=_later_outlook(view, load, imports, exports, extended),
        horizon_steps=horizon_steps,
        price_low_confidence=tuple(i >= supplier_steps for i in range(len(imports))),
        prices_updated_at=_source_updated_at(view.price_forecasts.values()),
        pv_updated_at=_source_updated_at(view.pv_forecasts.values()),
        allow_grid_charging=bool(
            getattr(cfg, "allow_grid_charging", DEFAULT_ALLOW_GRID_CHARGING)
        ),
        minimum_trade_gain_eur=getattr(cfg, "minimum_trade_gain_eur", 0.0),
        grid_charge_margin_eur_per_kwh=getattr(
            cfg, "grid_charge_margin_eur_per_kwh", 0.0
        ),
        max_export_kw=getattr(cfg, "max_export_kw", None),
        inverter_max_ac_kw=_plain_number(
            getattr(coordinator, "inverter_max_ac_kw", None)
        ),
        battery_throughput_cost_eur_per_kwh=getattr(
            cfg, "battery_throughput_cost_eur_per_kwh", 0.0
        ),
    )


def _plain_number(raw: Any) -> float | None:
    """Return ``raw`` when it is a real number, else ``None`` (never a mock)."""
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    return float(raw)


#: Longest gap between two refreshes that is still integrated into the totals.
_MAX_FLOW_GAP_H = 0.5
_SOURCE_TO_STRATEGY = {"lp": "lp", "alphaess_own": "native"}


def _quarter_parts(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Split ``[start, end]`` at quarter-hour boundaries (aware datetimes)."""
    parts = []
    cursor = start
    while cursor < end:
        boundary = min(end, _quarter_floor(cursor) + _STEP)
        parts.append((cursor, boundary))
        cursor = boundary
    return parts


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _aware(raw: Any) -> datetime | None:
    """Parse a saved ISO moment; ``None`` stays ``None``, naive is an error."""
    if raw is None:
        return None
    moment = datetime.fromisoformat(raw)
    if moment.tzinfo is None:
        raise ValueError("moment has no timezone")
    return moment


#: Number of sealed LP days kept in the net-return document.
SEALED_DAYS_KEPT = 400


@dataclass(frozen=True)
class SealedDay:
    """One finished local day of the LP net return, sealed in the store.

    Persisted form (one entry of the optional ``sealed_days`` list of the
    net-return document, version 1): ``date`` (local ``YYYY-MM-DD``), the four
    components ``import_saving_eur``, ``export_gain_eur``, ``wear_eur`` and
    ``soc_adjust_eur``, ``total_eur`` (their sum, as ``aggregate(..., "day")``
    returns it), ``steps`` (flow steps of the day), ``incomplete_minutes`` and
    ``complete``. ``complete`` is ``False`` when ``incomplete_minutes > 0``:
    the day then misses flows that could not be integrated. A day is sealed
    once, with the wear rate and stored-energy value of the sealing refresh.
    """

    date: str
    import_saving_eur: float
    export_gain_eur: float
    wear_eur: float
    soc_adjust_eur: float
    total_eur: float
    steps: int
    incomplete_minutes: float
    complete: bool

    @property
    def realized_eur(self) -> float:
        """The realized part of ``total_eur`` (without the SoC revaluation)."""
        return self.import_saving_eur + self.export_gain_eur + self.wear_eur

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "import_saving_eur": self.import_saving_eur,
            "export_gain_eur": self.export_gain_eur,
            "wear_eur": self.wear_eur,
            "soc_adjust_eur": self.soc_adjust_eur,
            "total_eur": self.total_eur,
            "steps": self.steps,
            "incomplete_minutes": self.incomplete_minutes,
            "complete": self.complete,
        }

    @classmethod
    def from_dict(cls, data: Any) -> SealedDay:
        """Rebuild a sealed day; raise ``ValueError`` or ``TypeError`` if invalid."""
        if not isinstance(data, Mapping):
            raise TypeError("sealed day must be a mapping")
        day = data["date"]
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("sealed day date is not ISO")
        numbers = []
        for name in (
            "import_saving_eur",
            "export_gain_eur",
            "wear_eur",
            "soc_adjust_eur",
            "total_eur",
            "incomplete_minutes",
        ):
            if not _finite(data[name]):
                raise ValueError(f"sealed day {name} is not a finite number")
            numbers.append(float(data[name]))
        steps, complete = data["steps"], data["complete"]
        if isinstance(steps, bool) or not isinstance(steps, int) or steps < 0:
            raise ValueError("sealed day steps is not valid")
        if not isinstance(complete, bool) or numbers[5] < 0:
            raise ValueError("sealed day completeness is not valid")
        return cls(day, *numbers[:5], steps, numbers[5], complete)


#: Days of per-quarter flows kept for the campaign trade result.
LEDGER_DAYS = 7


class NetReturnAccumulator:
    """Net-return totals from metered flows; persisted by ``NetReturnStore``.

    The interval since the previous refresh is split at quarter-hour
    boundaries; each part becomes one ``StepFlow`` (power at the refresh times
    the part's duration) priced with its own quarter's price. An interval that
    cannot be integrated (a missing value or a long gap) is not invented: its
    minutes are recorded per local day in ``incomplete_minutes``. The totals
    are aggregated by the accounting module. Only the current local month is
    kept, so the day total resets at local midnight and the month total on the
    first of the month.

    Persisted document (``to_dict``/``from_dict``-style ``restore``), version 1:
    ``month``, ``flows``, ``prices``, ``soc_start``, ``last_at`` and
    ``last_reset_day`` / ``last_reset_month`` (ISO local start of the day and
    month of the last totals, timezone-aware; absent in older documents) and
    ``incomplete_minutes`` (``{"YYYY-MM-DD": float}``, local days of the
    current month; absent in older documents and then read as empty), ``day``
    (the last seen local date) and ``sealed_days`` (see ``SealedDay``; absent
    in older documents and then read as empty).

    When the local day changes, every finished day that is still present in
    the flows is sealed (once, newest ``SEALED_DAYS_KEPT`` kept) BEFORE
    ``_drop_old_months`` discards the earlier months, so the last day of a
    month is sealed too. ``sealed_days`` are restored even when the saved
    month is not the current one (only the flows are dropped then); the SoC
    chain restarts per month. A day whose flows were gone before it could be
    sealed (a restart across a month change) is not sealed.
    """

    def __init__(self) -> None:
        self._flows: list[StepFlow] = []
        self._prices: list[tuple[float, float]] = []
        self._incomplete_minutes: dict[str, float] = {}
        #: Quarter prices seen so far (in memory only), so a refresh that
        #: started in an earlier quarter finds that quarter's price.
        self._known_prices: dict[datetime, tuple[float, float]] = {}
        self._soc_start: float | None = None
        self._last_at: datetime | None = None
        #: Last seen local date (ISO); a change triggers the sealing.
        self._day: str | None = None
        self._sealed_days: list[SealedDay] = []
        #: Per-quarter ledger for the campaign trade result:
        #: ``{quarter_start: [import_kwh, export_kwh, import_price, export_price]}``
        #: of the last ``LEDGER_DAYS`` days, the first moment it can vouch for
        #: (``_ledger_since``) and the local days with incomplete minutes.
        self._ledger: dict[datetime, list[float]] = {}
        self._ledger_since: datetime | None = None
        self._ledger_incomplete_days: set[str] = set()
        #: Reset moments and SoC revaluation of the last ``_totals`` call; they
        #: change in the same call as the values they belong to.
        self._last_reset_day: datetime | None = None
        self._last_reset_month: datetime | None = None
        self._soc_revaluation: tuple[float | None, float | None] = (None, None)
        self.restored = False

    def to_dict(self, now: datetime, tz: tzinfo) -> dict[str, Any]:
        """Return the JSON-safe document that ``restore`` accepts."""
        return {
            "version": 1,
            "month": now.astimezone(tz).strftime("%Y-%m"),
            "flows": [step_flow_to_dict(f) for f in self._flows],
            "prices": [[p[0], p[1]] for p in self._prices],
            "soc_start": self._soc_start,
            "last_at": self._last_at.isoformat() if self._last_at else None,
            "incomplete_minutes": dict(self._incomplete_minutes),
            "day": self._day,
            "last_reset_day": _iso(self._last_reset_day),
            "last_reset_month": _iso(self._last_reset_month),
            "sealed_days": [d.to_dict() for d in self._sealed_days],
            "trade_ledger": {
                "since": _iso(self._ledger_since),
                "incomplete_days": sorted(self._ledger_incomplete_days),
                "quarters": [
                    [q.isoformat(), *vals] for q, vals in sorted(self._ledger.items())
                ],
            },
        }

    def snapshot_fields(self) -> dict[str, Any]:
        """Insight-snapshot fields of the last totals: resets, SoC revaluation."""
        return {
            "soc_revaluation_today_eur": self._soc_revaluation[0],
            "soc_revaluation_month_eur": self._soc_revaluation[1],
            "net_today_reset": self._last_reset_day,
            "net_month_reset": self._last_reset_month,
        }

    def sealed_days(self) -> tuple[SealedDay, ...]:
        """The sealed LP days, oldest first."""
        return tuple(self._sealed_days)

    def restore(self, data: Any, now: datetime, tz: tzinfo) -> bool:
        """Load a saved document of the current local month; never raises.

        A missing, corrupt, newer-version or other-month document leaves the
        accumulator empty and returns ``False``.
        """
        self.restored = True
        if data is None:
            return False
        try:
            if not isinstance(data, Mapping) or data.get("version") != 1:
                raise ValueError("unknown version")
            sealed = [SealedDay.from_dict(d) for d in data.get("sealed_days") or []]
        except Exception:
            _LOGGER.warning("Net-return document unusable; starting empty")
            return False
        self._sealed_days = self._merge_sealed([], sealed)
        try:
            if data.get("month") != now.astimezone(tz).strftime("%Y-%m"):
                return False
            ledger = self._ledger_from_dict(data.get("trade_ledger"))
            flows = [step_flow_from_dict(f) for f in data["flows"]]
            prices = []
            for pair in data["prices"]:
                imp, exp = pair
                if not (_finite(imp) and _finite(exp)):
                    raise ValueError("price is not finite")
                prices.append((float(imp), float(exp)))
            if len(prices) != len(flows):
                raise ValueError("flows and prices differ in length")
            soc_start = data.get("soc_start")
            if soc_start is not None and not _finite(soc_start):
                raise ValueError("soc_start is not finite")
            last_raw = data.get("last_at")
            last_at = datetime.fromisoformat(last_raw) if last_raw else None
            if last_at is not None and last_at.tzinfo is None:
                raise ValueError("last_at has no timezone")
            day = data.get("day")
            if day is not None:
                date.fromisoformat(day)
            reset_day = _aware(data.get("last_reset_day"))
            reset_month = _aware(data.get("last_reset_month"))
            incomplete = {}
            for day_key, minutes in (data.get("incomplete_minutes") or {}).items():
                date.fromisoformat(day_key)
                if not _finite(minutes) or minutes < 0:
                    raise ValueError("incomplete minutes are not valid")
                incomplete[day_key] = float(minutes)
        except Exception:
            _LOGGER.warning("Net-return document unusable; starting empty")
            return False
        self._flows, self._prices = flows, prices
        if ledger is not None:
            self._ledger, self._ledger_since, self._ledger_incomplete_days = ledger
        self._soc_start = None if soc_start is None else float(soc_start)
        self._last_at = last_at
        self._incomplete_minutes = incomplete
        self._day = day
        self._last_reset_day, self._last_reset_month = reset_day, reset_month
        self._drop_old_months(now, tz)
        return True

    @staticmethod
    def _ledger_from_dict(
        raw: Any,
    ) -> tuple[dict[datetime, list[float]], datetime | None, set[str]] | None:
        """Parse the optional ``trade_ledger`` key; missing or unusable is ``None``.

        An unusable ledger never invalidates the rest of the document: the
        trade result is then ``None`` (not computable), nothing else changes.
        """
        if not isinstance(raw, Mapping):
            return None
        try:
            since = _aware(raw.get("since"))
            days = {str(d) for d in raw.get("incomplete_days") or []}
            for day_key in days:
                date.fromisoformat(day_key)
            quarters: dict[datetime, list[float]] = {}
            for row in raw.get("quarters") or []:
                start = datetime.fromisoformat(row[0])
                if start.tzinfo is None:
                    raise ValueError("quarter has no timezone")
                vals = [float(v) for v in row[1:5]]
                if len(vals) != 4 or not all(_finite(v) for v in vals):
                    raise ValueError("ledger row is not valid")
                quarters[start] = vals
        except Exception:
            _LOGGER.warning("Trade ledger unusable; campaign results unavailable")
            return None
        return quarters, since, days

    def trade_result_eur(
        self, start: datetime, end: datetime, tz: tzinfo
    ) -> float | None:
        """Money of the quarters from ``start`` to ``end``; ``None`` if not whole.

        ``sum(export_price * export_kwh - import_price * import_kwh)``. Never a
        partial sum: ``None`` when the ledger does not reach back to ``start``,
        a quarter of the window is missing, or a local day the window spans
        has incomplete minutes.
        """
        if end < start or self._ledger_since is None or self._ledger_since > start:
            return None
        day = start.astimezone(tz).date()
        last_day = end.astimezone(tz).date()
        while day <= last_day:
            key = day.isoformat()
            if key in self._ledger_incomplete_days or self._incomplete_minutes.get(key):
                return None
            day += timedelta(days=1)
        total = 0.0
        quarter = _quarter_floor(start)
        while quarter < end or quarter == _quarter_floor(start):
            row = self._ledger.get(quarter)
            if row is None:
                return None
            imp, exp, imp_price, exp_price = row
            total += exp_price * exp - imp_price * imp
            quarter += timedelta(minutes=15)
        return total

    def _record_ledger(
        self,
        seg_start: datetime,
        imp: float,
        exp: float,
        price: tuple[float, float],
    ) -> None:
        quarter = _quarter_floor(seg_start)
        row = self._ledger.setdefault(quarter, [0.0, 0.0, 0.0, 0.0])
        row[0] += imp
        row[1] += exp
        row[2], row[3] = price

    def _trim_ledger(self, now: datetime) -> None:
        horizon = _quarter_floor(now) - timedelta(days=LEDGER_DAYS)
        for key in [k for k in self._ledger if k < horizon]:
            del self._ledger[key]

    @staticmethod
    def _merge_sealed(
        current: list[SealedDay], new: Iterable[SealedDay]
    ) -> list[SealedDay]:
        """Sort by date, unique by date (``current`` wins), newest kept."""
        by_date = {d.date: d for d in (*new, *current)}
        ordered = [by_date[k] for k in sorted(by_date)]
        return ordered[-SEALED_DAYS_KEPT:]

    def _seal_finished_days(
        self, now: datetime, tz: tzinfo, wear: float, price: tuple[float, float]
    ) -> None:
        """Seal each unsealed day before today that the flows still hold."""
        today = now.astimezone(tz).strftime("%Y-%m-%d")
        if self._day == today:
            return
        self._day = today
        if self._soc_start is None or not self._flows:
            return
        sealed = {d.date for d in self._sealed_days}
        days = aggregate(
            self._flows,
            self._prices,
            wear,
            self._soc_start,
            max(0.0, price[1]),
            tz,
            "day",
        )
        new = []
        for key, period in days.items():
            if key >= today or key in sealed:
                continue
            missing = self._incomplete_minutes.get(key, 0.0)
            net = period.net
            new.append(
                SealedDay(
                    key,
                    net.import_saving_eur,
                    net.export_gain_eur,
                    net.wear_eur,
                    net.soc_adjust_eur,
                    net.total_eur,
                    period.steps,
                    missing,
                    missing <= 0,
                )
            )
        if new:
            self._sealed_days = self._merge_sealed(self._sealed_days, new)

    def incomplete_minutes(self, now: datetime, tz: tzinfo) -> tuple[float, float]:
        """``(today, month)`` minutes that could not be integrated."""
        local = now.astimezone(tz)
        today = self._incomplete_minutes.get(local.strftime("%Y-%m-%d"), 0.0)
        prefix = local.strftime("%Y-%m")
        month = sum(
            v for k, v in self._incomplete_minutes.items() if k.startswith(prefix)
        )
        return float(today), float(month)

    def add(
        self,
        now: datetime,
        flows: Any,
        soc_kwh: float | None,
        price: tuple[float, float],
        tz: tzinfo,
        wear_eur_per_dc_kwh: float,
        quarter_prices: Mapping[datetime, tuple[float, float]] | None = None,
    ) -> tuple[float | None, float | None]:
        """Record one refresh and return ``(today_eur, month_eur)``.

        ``quarter_prices`` maps a quarter start to its ``(import, export)``
        price; a quarter missing there uses the price seen for it earlier and
        else ``price`` (the price at this refresh).
        """
        previous, self._last_at = self._last_at, now
        if previous is not None and self._ledger_since is None:
            self._ledger_since = previous
        if quarter_prices:
            self._known_prices.update(quarter_prices)
            horizon = _quarter_floor(now) - timedelta(hours=2)
            for key in [k for k in self._known_prices if k < horizon]:
                del self._known_prices[key]
        if soc_kwh is not None and self._soc_start is None:
            self._soc_start = soc_kwh
        if previous is not None and soc_kwh is not None:
            dt_h = (now - previous).total_seconds() / 3600.0
            values = [
                getattr(flows, name, None)
                for name in (
                    "house_load_w",
                    "pv_w",
                    "grid_import_w",
                    "grid_export_w",
                    "battery_charge_w",
                    "battery_discharge_w",
                )
            ]
            if dt_h > 0 and not (
                dt_h <= _MAX_FLOW_GAP_H and all(_finite(v) for v in values)
            ):
                for seg_start, seg_end in _quarter_parts(previous, now):
                    key = seg_start.astimezone(tz).strftime("%Y-%m-%d")
                    minutes = (seg_end - seg_start).total_seconds() / 60.0
                    self._ledger_incomplete_days.add(key)
                    self._incomplete_minutes[key] = (
                        self._incomplete_minutes.get(key, 0.0) + minutes
                    )
            elif dt_h > 0:
                for seg_start, seg_end in _quarter_parts(previous, now):
                    seg_h = (seg_end - seg_start).total_seconds() / 3600.0
                    load, pv, imp, exp, chg, dis = (v / 1000.0 * seg_h for v in values)
                    self._flows.append(
                        StepFlow(
                            seg_start,
                            seg_h,
                            load,
                            pv,
                            imp,
                            exp,
                            battery_throughput_dc_kwh(chg, dis),
                            soc_kwh,
                            discharge_dc_kwh=dis,
                        )
                    )
                    seg_price = self._known_prices.get(_quarter_floor(seg_start), price)
                    self._prices.append(seg_price)
                    self._record_ledger(seg_start, imp, exp, seg_price)
        self._seal_finished_days(now, tz, wear_eur_per_dc_kwh, price)
        self._drop_old_months(now, tz)
        self._trim_ledger(now)
        keep_days = {
            (now - timedelta(days=i)).astimezone(tz).strftime("%Y-%m-%d")
            for i in range(LEDGER_DAYS + 2)
        }
        self._ledger_incomplete_days &= keep_days
        return self._totals(now, tz, wear_eur_per_dc_kwh, price)

    def _drop_old_months(self, now: datetime, tz: tzinfo) -> None:
        month = now.astimezone(tz).strftime("%Y-%m")
        keep = len(self._flows)
        for i, flow in enumerate(self._flows):
            if flow.start.astimezone(tz).strftime("%Y-%m") == month:
                keep = i
                break
        if keep:
            self._soc_start = self._flows[keep - 1].soc_end_kwh
            del self._flows[:keep], self._prices[:keep]
        for day_key in [k for k in self._incomplete_minutes if not k.startswith(month)]:
            del self._incomplete_minutes[day_key]

    def _totals(
        self,
        now: datetime,
        tz: tzinfo,
        wear: float,
        price: tuple[float, float],
    ) -> tuple[float | None, float | None]:
        """Realized ``(today_eur, month_eur)``; ``None`` for a period without data.

        Realized means import saving, export gain and wear. The revaluation of
        the stored energy is not part of the value: it is kept apart in
        ``snapshot_fields``. The reset moments are set in this same call.
        """
        local = now.astimezone(tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        self._last_reset_day = midnight
        self._last_reset_month = midnight.replace(day=1)
        self._soc_revaluation = (None, None)
        if self._soc_start is None:
            return None, None
        # Stored energy is valued at the export price, never below zero.
        args = (self._prices, wear, self._soc_start, max(0.0, price[1]), tz)
        day = aggregate(self._flows, *args, "day").get(local.strftime("%Y-%m-%d"))
        month = aggregate(self._flows, *args, "month").get(local.strftime("%Y-%m"))
        self._soc_revaluation = (
            None if day is None else day.net.soc_adjust_eur,
            None if month is None else month.net.soc_adjust_eur,
        )
        return (
            None if day is None else day.net.realized_eur,
            None if month is None else month.net.realized_eur,
        )


#: Decision reason of a selector refusal on unconfirmed tariffs.
BLOCKED_UNCONFIRMED_TARIFFS = "blocked_unconfirmed_tariffs"

#: Internal selector / runner reasons -> published ``NG_FALLBACK_REASON_OPTIONS``.
_FALLBACK_REASON_MAP = {
    "steering_own": "steering_own",
    "lp_recovering": "recovering",
    # Until the runner publishes its own option (later proposal), a timed-out
    # recovery shows as recovering.
    "recovery_timeout": "recovering",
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


def _apply_totals(
    coordinator: Any,
    today: float | None,
    month: float | None,
    incomplete: tuple[float, float] = (0.0, 0.0),
    extra: Mapping[str, Any] | None = None,
) -> None:
    current = getattr(coordinator, "insight", None)
    if current is None:
        return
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


async def _read_ev_limit(coordinator: Any) -> tuple[float, float, float] | None:
    """The charger's present per-phase limit from its configured entity.

    Reads the attributes ``current_p1..3`` of the configured charger entity; when
    the entity exposes no such limit this returns ``None`` and the write path
    fails closed. The read-back source awaits the owner's confirmation.
    """
    entity_id = ev_options(coordinator).get(CONF_EV_CHARGER_ENTITY)
    if not isinstance(entity_id, str) or not entity_id:
        return None
    state = coordinator.hass.states.get(entity_id)
    attrs = getattr(state, "attributes", None)
    if not attrs:
        return None
    values = tuple(attrs.get(k) for k in ("current_p1", "current_p2", "current_p3"))
    if any(v is None for v in values):
        return None
    return (float(values[0]), float(values[1]), float(values[2]))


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


@dataclass
class ShadowRunner:
    """Holds the planner loop, the last outcome and the solve timings."""

    loop: PlannerLoop = field(
        default_factory=lambda: PlannerLoop(
            lambda p, s: solve_plan(p, time_limit_s=s), 10.0
        )
    )
    timings: SolveTimings = field(default_factory=SolveTimings)
    last_outcome: PlannerOutcome | None = None
    #: When the planner last ran for real (any non-idle outcome); health age source.
    last_solved_at: datetime | None = None
    #: The last good LP plan with its inputs; idle cycles keep the previous one.
    last_plan_view: LpPlanView | None = None
    #: Status of the last real (non-idle) solve; idle cycles keep it. Tells
    #: whether ``last_plan_view`` still belongs to the latest solve.
    last_solve_status: str | None = None
    last_reason: str | None = None
    #: Trigger of the last replan that actually ran (closed set, see loop.py).
    last_trigger: str | None = None
    #: Planned versus measured battery energy per closed quarter (96 = 24 h).
    plan_execution: PlanExecutionTrace = field(default_factory=PlanExecutionTrace)
    #: Why the last cycle had no EV (closed set, see ev_inputs.py) or ``None``.
    ev_reason: str | None = None
    #: True while an outage holds the LP back (no write of any kind).
    suspended: bool = False
    ev_source: str | None = None
    #: Shadow record of the last cycle with EV planning on; ``None`` otherwise.
    ev_shadow: EvShadow | None = None
    #: What the EV sensors show (charge plan, expected SoC, reason); ``None`` off.
    ev_view: EvPlanView | None = None
    #: Committed-step samples (dp, lp, baseline) of the last 3 days; in memory.
    committed_samples: list[SequencedSample] = field(default_factory=list)
    #: ``"learned"`` or ``"legacy"``: where the last LP load series came from.
    load_source: str | None = None
    #: ``"corrected"`` or ``"legacy"``: where the last LP PV series came from.
    pv_source: str | None = None
    #: ``{filled_quarters, total_quarters, source}`` of the last run, ``source``
    #: being ``supplier`` or ``local_forecast``; ``None`` before any run.
    price_fill: dict[str, Any] | None = None
    #: Year-to-date grid totals of the last cycle (source and partial flag).
    year_totals: YearTotals | None = None
    #: Input ages and modelled quarters of the last run, read by ``LiveSelector``.
    input_guard: InputGuard | None = None
    #: Tariff assessment of the last run (read from the snapshot, never
    #: recomputed); ``None`` until a run happened, which the selector refuses.
    tariff_assessment: TariffAssessment | None = None
    #: Start SoC before the LP clamp of the last run (recovery bookkeeping only).
    measured_soc_kwh: float | None = None
    #: Reserve-recovery status of the last run (diagnostics only).
    recovery_status: dict[str, Any] | None = None
    #: Plan-derived recovery fields of the last plan (diagnostics only).
    recovery_plan: dict[str, Any] | None = None
    #: Where the shadow count of non-steerable quarters is read from (the live
    #: selector); ``None`` leaves it out of the diagnostics.
    non_steerable_source: Any = None
    #: Result of the extended-dispatch gate, set by the owner of the gate. Closed
    #: by default; it only adds ``pv_only_charge`` to the capability.
    extended_dispatch_open: bool = False
    #: Running net-return totals for the insight snapshot; in memory only.
    net_return: NetReturnAccumulator = field(default_factory=NetReturnAccumulator)
    #: Emergency reserve sources and floors; inert while the feature is off.
    _emergency: EmergencyReserveRuntime = field(
        default_factory=EmergencyReserveRuntime, init=False
    )
    _sequence: int = field(default=0, init=False)
    _ev_spec: Any = None
    #: SoC fraction (0..1) of the last cycle's healthy reading, else ``None``.
    _ev_soc: float | None = None
    _ev_cycles: int = 0
    _ev_intent: EvIntent | None = None
    #: (plan time, planned EV kW per step) of the last plan that had the EV.
    _ev_plan: tuple[datetime, tuple[float, ...]] | None = None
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
    #: Last-written airco setpoint, the yield window (memory only) and intent.
    airco_write: AircoWriteState = field(default_factory=AircoWriteState)
    airco_ownership: OwnershipState = field(default_factory=OwnershipState)
    _airco_intent: AircoIntent | None = None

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
            live = getattr(coordinator, "ems_live", None)
            if live is not None:
                live.discard_plan()
        self.suspended = now_suspended

    async def async_run(
        self, coordinator: Any, now: datetime, view: RefreshView
    ) -> PlannerOutcome | None:
        """Plan once in shadow; returns the outcome, ``None`` without inputs."""
        self.sync_suspension(coordinator)
        suspended = self.suspended
        sources: dict[str, str] = {}
        cfg = coordinator.config
        year_points = await async_read_year_points(
            coordinator.hass,
            getattr(cfg, "grid_import_energy_entity", None),
            getattr(cfg, "grid_export_energy_entity", None),
            year_start_utc(now, view.tz) - timedelta(hours=1),
            now,
        )
        snapshot = snapshot_from_refresh(coordinator, now, view, sources, year_points)
        self.year_totals = snapshot.year_totals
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
        }
        self.input_guard = input_guard(snapshot)
        self.tariff_assessment = TariffAssessment(
            getattr(snapshot, "tariffs_confirmed", False),
            tuple(getattr(snapshot, "tariff_reasons", ())),
        )
        from .ems_runtime.tariff_notice import sync_tariff_issue

        try:
            sync_tariff_issue(coordinator, self.tariff_assessment)
        except Exception:  # a notice must never stop the planning run
            _LOGGER.debug("tariff notice failed", exc_info=True)
        result = build_problem_inputs(snapshot)
        self.last_reason = result.reason
        self.measured_soc_kwh = None
        self.recovery_status = None
        self.recovery_plan = None
        if result.reason != OK or result.inputs is None:
            self.ev_reason = None
            self.ev_source = None
            self.ev_shadow = None
            self.ev_view = None
            return None
        inputs = self._with_ev(coordinator, now, result.inputs)
        inputs = await self._emergency.async_prepare(
            coordinator, entry_options(coordinator), now, inputs
        )
        self.recovery_status = recovery_status(inputs.problem)
        self._share_plan_limits(result.inputs.problem)
        self.measured_soc_kwh = getattr(
            result.inputs.problem, "recovery_soc0_kwh", None
        )
        outcome = await coordinator.hass.async_add_executor_job(
            self.loop.step, now, inputs
        )
        self.last_outcome = outcome
        if outcome.status != "idle":
            self.last_solved_at = dt_util.utcnow()
            self.last_solve_status = outcome.status
        await self._emergency.async_finish(coordinator, inputs, outcome)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            self.last_plan_view = _plan_view_with_expectation(
                outcome.plan,
                result.inputs.problem,
                now,
                view.tz,
                _measured_so_far_kwh(coordinator),
            )
        if outcome.horizon_fallback:
            _LOGGER.info(
                "EMS extended horizon timed out, planned the 48 h fallback instead"
            )
        self._set_insight(coordinator, now, result.inputs, outcome, view)
        self._set_trading_gain(coordinator, inputs, outcome)
        if outcome.trigger is not None:
            self.last_trigger = outcome.trigger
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
        if outcome.status == STATUS_OK and outcome.plan is not None:
            try:
                step = outcome.plan.steps[0]
                self.plan_execution.plan(
                    _quarter_floor(now), step.charge_ac_kwh - step.discharge_ac_kwh
                )
            except Exception:
                _LOGGER.debug("Plan-execution plan failed", exc_info=True)
        self._record_ev_shadow(coordinator, now, outcome)
        if not suspended or not ev_allowed_by_outage(_outage_state_of(coordinator)):
            # Outage blocks the EV: its off intent must also stop a charge while
            # the LP is suspended (confirmed or recovering).
            await self._write_ev(coordinator)
        if not suspended:
            await self._write_boiler(coordinator, now, inputs, outcome)
            await self._write_airco(coordinator, now, inputs, outcome)
        if outcome.status == STATUS_OK and outcome.plan is not None:
            self._record_ev_week(inputs, outcome.plan, snapshot.prices_start or now)
        return outcome

    def _record_ev_week(self, inputs: Any, plan: Any, plan_start: datetime) -> None:
        """Store the planned EV quarters for the weekly metrics; never raises."""
        try:
            spec = self._ev_spec
            loads = getattr(plan, "loads", None)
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
                gain = trading_gain_vs_self_consumption_eur(inputs.problem, raw)
            if gain is None:
                reports.pop("trading_gain", None)
            else:
                reports["trading_gain"] = gain
        except Exception:
            _LOGGER.debug("Trading gain failed", exc_info=True)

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
        until it chose otherwise). A run without a plan keeps the previous
        plan fields and only refreshes the totals.
        """
        try:
            problem = inputs.problem
            price = (problem.import_price[0], problem.export_price[0])
            anchor = _quarter_floor(now)
            step = timedelta(hours=problem.step_h)
            quarter_prices = {
                anchor + i * step: (imp, exp)
                for i, (imp, exp) in enumerate(
                    zip(problem.import_price, problem.export_price, strict=False)
                )
                if _finite(imp) and _finite(exp)
            }
            today, month = self._net_totals(
                coordinator,
                now,
                price,
                view,
                problem.battery.wear_eur_per_dc_kwh,
                quarter_prices,
            )
            incomplete = self.net_return.incomplete_minutes(now, view.tz)
            if outcome.plan is None:
                _apply_totals(
                    coordinator,
                    today,
                    month,
                    incomplete,
                    self.net_return.snapshot_fields(),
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
                recovery=recovery_ctx,
                **self.net_return.snapshot_fields(),
            )
            self._set_decision_explanation(
                coordinator,
                inputs,
                outcome,
                recovery_steps[0] if recovery_steps else None,
            )
        except Exception:
            _LOGGER.debug("Insight snapshot failed", exc_info=True)

    def _set_decision_explanation(
        self,
        coordinator: Any,
        inputs: Any,
        outcome: Any,
        recovery: RecoveryStep | None = None,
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
        assessment = self.tariff_assessment or TariffAssessment(False)
        segments = problem.battery.discharge_segments(problem.step_h)
        eta = segments[0].eta_discharge if segments else 1.0
        explanation = explain_decision(
            action,
            outcome.plan.steps[0],
            assessment,
            soc0_kwh=problem.soc0_kwh,
            import_price=problem.import_price[0],
            export_price=problem.export_price[0],
            wear_eur_per_ac_kwh=problem.battery.wear_eur_per_dc_kwh / eta,
            recovery=recovery,
        )
        reserve = getattr(coordinator, "emergency_reserve", None)
        mode = resolve_recovery_mode(
            None if reserve is None else reserve.risk.level,
            self._emergency.reserve_source,
        )
        if mode is not None:
            explanation = replace(
                explanation,
                recovery_mode=str(mode.mode),
                reserve_level=mode.level.name.lower(),
                level_source=mode.source,
            )
        coordinator.decision_explanation = explanation

    def _net_totals(
        self,
        coordinator: Any,
        now: datetime,
        price: tuple[float, float],
        view: Any,
        wear: float,
        quarter_prices: Mapping[datetime, tuple[float, float]] | None = None,
    ) -> tuple[float | None, float | None]:
        """Add this refresh's metered flows; ``(None, None)`` when unreadable.

        ``wear`` is the LP's DC wear rate, charged on DC discharge only.
        """
        try:
            store = getattr(coordinator, "net_return_store", None)
            if not self.net_return.restored:
                self.net_return.restore(getattr(store, "loaded", None), now, view.tz)
            flows = coordinator.read_flows()
            try:
                self.plan_execution.sample(
                    now,
                    getattr(flows, "battery_charge_w", None),
                    getattr(flows, "battery_discharge_w", None),
                    getattr(flows, "grid_import_w", None),
                    getattr(flows, "grid_export_w", None),
                )
            except Exception:
                _LOGGER.debug("Plan-execution sample failed", exc_info=True)
            totals = self.net_return.add(
                now,
                flows,
                getattr(coordinator, "soc_kwh", None),
                price,
                view.tz,
                wear if _finite(wear) else 0.0,
                quarter_prices,
            )
            if store is not None:
                store.schedule_save(self.net_return.to_dict(now, view.tz))
            return totals
        except Exception:
            _LOGGER.debug("Net-return accounting failed", exc_info=True)
            return None, None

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
        """
        problem = inputs.problem
        k = 1
        b = problem.battery
        band = b.bands[0]
        slot_start = _quarter_floor(now) + k * timedelta(hours=problem.step_h)
        netting, feed_in = _slot_netting(snapshot, slot_start)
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
        )
        new = committed_steps(
            committed,
            dp=None,
            lp=window_summary(summary_from_plan(lp_plan), k, 1),
            sequence=self._sequence + 1,
        )
        merged = dedupe_samples(self.committed_samples + new)
        newest = max(x.sample.slot_start for x in merged)
        self.committed_samples = [
            x for x in merged if newest - x.sample.slot_start <= _SAMPLE_RETENTION
        ]
        self._sequence += 1

    def _record_ev_shadow(self, coordinator: Any, now: datetime, outcome: Any) -> None:
        """Compute the would-be EV intent; never raises, never writes."""
        try:
            if not ev_options(coordinator).get("ev_planning_enabled"):
                self.ev_shadow = None
                self._ev_intent = None
                self._ev_plan = None
                self.ev_view = None
                return
            self._ev_cycles += 1
            self.ev_shadow = self._ev_shadow(now, outcome)
            self.ev_view = self._ev_plan_view(coordinator, now)
        except Exception:
            _LOGGER.debug("EV shadow failed", exc_info=True)
            self.ev_shadow = None
            self.ev_view = None

    def _ev_plan_view(self, coordinator: Any, now: datetime) -> EvPlanView | None:
        """The sensor view of this cycle's EV plan; never raises."""
        shadow = self.ev_shadow
        if shadow is None:
            return None
        reason, detail = decision_reason(
            shadow.intent.on, shadow.reason_off, shadow.plan_reason
        )
        spec = self._ev_spec
        if spec is None or self._ev_plan is None:
            return EvPlanView(None, None, 0.0, None, reason, detail)
        at, kw = self._ev_plan
        index = max(0, int((now - at) / _STEP))
        battery = ev_options(coordinator).get("ev_battery_kwh")
        return build_view(
            kw[index:],
            at + _STEP * index,
            spec.step_hours,
            spec.departure_step,
            spec.efficiency,
            battery,
            self._ev_soc,
            reason,
            detail,
        )

    async def _write_ev(self, coordinator: Any) -> None:
        """Pass the cycle's EV intent to the gated write path; never raises."""
        shadow = self.ev_shadow
        if shadow is None:
            return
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
            )
        except Exception:
            _LOGGER.debug("EV write failed", exc_info=True)
        if before != (self.ev_write.last_written, self.ev_write.written_at):
            await self._persist_ev_write(coordinator)

    async def _write_ev_generic(
        self,
        coordinator: Any,
        shadow: EvShadow,
        options: dict[str, Any],
        caps: Any,
        owner_state: Any,
    ) -> None:
        """Pass the intent to the generic entity-based adapter; never raises."""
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
            self.ev_shadow = shadow = replace(shadow, conflict=conflict)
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
        self, now: datetime, outcome: Any, inputs: Any
    ) -> BoilerIntent | None:
        """Intent for this quarter from the fresh plan's boiler row, or None."""
        boiler = getattr(inputs, "boiler", None)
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
            float(loads["boiler_buffer"][0]),
            self._boiler_intent,
            now=now,
            low_c=boiler.t_min_c,
            high_c=boiler.t_max_c,
        )
        self._boiler_intent = intent
        return intent

    async def _write_boiler(
        self, coordinator: Any, now: datetime, inputs: Any, outcome: Any
    ) -> None:
        """Pass the boiler intent to the gated write path; never raises.

        The asset trajectory is not part of the outcome, so ``check_boiler`` is
        not run and no violations are passed. There is no boiler read-back, so
        a yield happens only while a yield window is open.
        """
        before = (self.boiler_write.last_written_c, self.boiler_write.last_written_at)
        try:
            boiler = getattr(inputs, "boiler", None)
            if boiler is None:
                return
            intent = self._boiler_intent_for(now, outcome, inputs)
            decision, self.boiler_ownership = decide(
                self.boiler_ownership,
                self.boiler_write.last_written_c,
                None,
                now,
                tolerance=0.5,
            )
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
            )
        except Exception:
            _LOGGER.debug("Boiler write failed", exc_info=True)
        after = (self.boiler_write.last_written_c, self.boiler_write.last_written_at)
        if before != after:
            await self._persist_boiler_write(coordinator)

    def _airco_intent_for(
        self, now: datetime, outcome: Any, inputs: Any
    ) -> AircoIntent | None:
        """Intent for this quarter from the fresh plan's airco row, or None.

        The plan carries only the total electrical kW. The mode is derived with
        the same predicates the bridge uses for the LP gating (step 0): the
        total goes to the allowed mode, 0 to the other. Both or neither allowed
        gives an ``off`` intent.
        """
        airco = getattr(inputs, "airco", None)
        plan = getattr(outcome, "plan", None)
        loads = getattr(plan, "loads", None)
        t_out = getattr(airco, "t_out_c", None)
        if (
            airco is None
            or not t_out
            or getattr(outcome, "status", None) != STATUS_OK
            or not isinstance(loads, Mapping)
            or "airco" not in loads
            or not len(loads["airco"])
        ):
            return None
        heat_allowed = t_out[0] < airco.heat_below_c
        cool_allowed = t_out[0] > airco.cool_above_c
        kw = float(loads["airco"][0])
        intent = airco_intent(
            kw if heat_allowed else 0.0,
            kw if cool_allowed else 0.0,
            self._airco_intent,
            now=now,
            heat_allowed=heat_allowed,
            cool_allowed=cool_allowed,
        )
        self._airco_intent = intent
        return intent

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
        before = (self.airco_write.last_written, self.airco_write.last_written_at)
        try:
            airco = getattr(inputs, "airco", None)
            if airco is None:
                return
            intent = self._airco_intent_for(now, outcome, inputs)
            decision, self.airco_ownership = decide(
                self.airco_ownership,
                None,
                None,
                now,
                tolerance=0.5,
            )
            base_c = min(
                max(float(airco.start_temp_c), BASE_SETPOINT_MIN_C),
                BASE_SETPOINT_MAX_C,
            )
            await async_write_airco_setpoint(
                coordinator.hass,
                intent,
                ev_options(coordinator),
                control_mode=coordinator.control_mode,
                ownership=decision,
                state=self.airco_write,
                now=now,
                base_c=base_c,
                violations=(),
            )
        except Exception:
            _LOGGER.debug("Airco write failed", exc_info=True)
        after = (self.airco_write.last_written, self.airco_write.last_written_at)
        if before != after:
            await self._persist_airco_write(coordinator)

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
            await store.async_save(self.airco_write.snapshot())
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

    def _ev_shadow(self, now: datetime, outcome: Any) -> EvShadow:
        spec = self._ev_spec
        if spec is None:
            self._ev_intent = None
            self._ev_plan = None
            reason = self.ev_reason or "state_unknown"
            off = EvIntent(False, 0.0, 0.0, now)
            return EvShadow(
                off, 0.0, None, reason, self._ev_cycles, self.ev_reason, self.ev_source
            )
        loads = getattr(getattr(outcome, "plan", None), "loads", None)
        if isinstance(loads, Mapping) and spec.name in loads:
            self._ev_plan = (now, tuple(float(v) for v in loads[spec.name]))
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
        return EvShadow(
            intent,
            planned,
            limit,
            reason,
            self._ev_cycles,
            self.ev_reason,
            self.ev_source,
        )

    def _with_ev(self, coordinator: Any, now: datetime, inputs: Any) -> Any:
        """Add the EV to the problem when planned; never raises, never writes."""
        try:
            if not ev_allowed_by_outage(_outage_state_of(coordinator)):
                # Outage management has priority: no EV load, intent stays off.
                self.ev_reason = REASON_OUTAGE
                self.ev_source = None
                self._ev_spec = None
                return inputs
            options = ev_options(coordinator)
            state = (
                read_ev_state(coordinator.hass, options, now)
                if options.get("ev_planning_enabled")
                else None
            )
            if state is not None:
                if state.connected is False:
                    coordinator.ev_charge_now = False
                state = replace(
                    state, charge_now=bool(getattr(coordinator, "ev_charge_now", False))
                )
            problem = inputs.problem
            ev = ev_spec_from_state(
                options, state, now, steps=problem.steps, step_hours=problem.step_h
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
            self._ev_spec = None
            return inputs
        self.ev_reason = ev.reason
        self.ev_source = ev.source
        self._ev_spec = ev.spec
        self._ev_soc = _soc_fraction(options, state)[0] if state is not None else None
        if ev.spec is None:
            return inputs
        limit = import_limit_kw(options)
        if limit is not None:
            problem = replace(problem, max_import_kw=limit)
        loads = (*problem.loads, ev.spec)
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
                replace(fallback, loads=(*fallback.loads, short))
                if short is not None
                else None
            )
            if fallback is not None and limit is not None:
                fallback = replace(fallback, max_import_kw=limit)
        return replace(
            inputs,
            problem=replace(problem, loads=loads),
            fallback_problem=fallback,
        )

    def diagnostics(self) -> dict[str, Any] | None:
        """Numbers and closed-enum strings only; ``None`` before any run."""
        outcome = self.last_outcome
        if outcome is None:
            return None
        return {
            "timings": self.timings.summary(),
            "last_status": outcome.status,
            "last_trigger": self.last_trigger,
            "last_input_reason": self.last_reason,
            "plan_execution": self.plan_execution.summary(),
            "non_steerable": self._non_steerable_block(),
            "reserve_recovery": (
                self.recovery_status
                if self.recovery_plan is None or self.recovery_status is None
                else {**self.recovery_status, **self.recovery_plan}
            ),
            "purchase_class_counts": self._purchase_class_counts(),
            "reserve_source": self._emergency.reserve_source,
            "restart_gate": self._restart_gate_block(),
        }

    def _restart_gate_block(self) -> dict[str, Any] | None:
        """First-action gate of the last evaluation (booleans only); never raises."""
        live = self.non_steerable_source
        gate = getattr(live, "gate", None)
        if not isinstance(gate, FirstActionGate):
            return None
        return {
            **gate.as_dict(),
            "marker_honoured": bool(getattr(live, "marker_honoured", False)),
            "pending": bool(getattr(live, "gate_pending", False)),
        }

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
    action: str = ACTION_CHARGE,
) -> tuple[tuple[RowSpec, ...], int]:
    """Mark executable ``action`` rows in modelled-price quarters as not executable.

    Returns the rows and how many were marked. The plan itself is untouched: the
    rows stay in the schedule, they only never become commands.
    """
    out: list[RowSpec] = []
    skipped = 0
    for r in rows:
        if r.action == action and not r.not_executable and r.start in modelled_starts:
            r = replace(r, not_executable="modelled_price")
            skipped += 1
        out.append(r)
    return tuple(out), skipped


def _rows_from(now: datetime, rows: Iterable[RowSpec]) -> tuple[RowSpec, ...]:
    """Drop the rows that already ended, so a reused plan keeps a stable window."""
    return tuple(r for r in rows if r.end > now)


def _has_reason(target: Mapping[str, Any]) -> bool:
    """A grid-charge target is published only with a canonical reason."""
    if target.get("intent") != LP_INTENT:
        return True
    return target.get("reason") in RESERVE_REASONS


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


def lp_target_classified(
    rows: Iterable[RowSpec],
    now: datetime,
    reserve_floor_kwh: float,
    start_soc_kwh: float | None = None,
) -> tuple[dict[str, Any] | None, PurchaseClass | None]:
    """``lp_target`` plus the purchase class (``None`` when there is no charge row)."""
    rows = tuple(rows)
    executable = [r for r in rows if r.action == ACTION_CHARGE and not r.not_executable]
    if not executable:
        return None, None
    energy = sum(r.battery_kwh for r in executable)
    purchase_class, kept_kwh = classify_purchase(
        start_soc_kwh, reserve_floor_kwh, energy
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
) -> dict[str, Any] | None:
    """Return a ``net_export`` published-target dict from the export rows, or ``None``.

    Mirrors ``lp_target``: only executable export rows count, and export rows in
    modelled-price quarters are not steered. ``grid_target_kwh`` is the meter
    export energy, ``battery_target_kwh`` the discharge ceiling. The live selector
    calls it in every planning cycle next to ``lp_target``; an LP export quarter
    with an actual price becomes a published ``net_export`` target.
    """
    rows, _ = mark_modelled_rows(rows, modelled_starts, ACTION_EXPORT)
    executable = [r for r in rows if r.action == ACTION_EXPORT and not r.not_executable]
    if not executable:
        return None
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
        "desired_grid_kw": round(first.desired_grid_kw, 3),
        "average_power_kw": round(energy / hours, 3) if hours > 0 else 0.0,
        "first_power_kw": round(first.battery_kwh / 0.25, 3),
        "reserve_floor_kwh": max(0.0, reserve_floor_kwh),
        "charge_source": None,
        "quarter_schedule": schedule,
        "plan_source": SOURCE_LP,
    }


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


def _commanded_kw(plan: Any, anchor: datetime, now: datetime) -> float | None:
    """Battery AC power (kW, charge positive) of the plan step covering ``now``."""
    try:
        index = int((now - anchor) / timedelta(minutes=15))
        step = plan.steps[index]
        return (step.charge_ac_kwh - step.discharge_ac_kwh) * 4.0
    except Exception:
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
        #: Last ``ok`` outcome with its solve time, reused on idle cycles.
        self._last_ok: tuple[PlannerOutcome, datetime] | None = None
        #: Shadow count of the non-steerable quarters of the last LP plan.
        self.non_steerable: NonSteerableStats | None = None
        #: Limits for ``check_plan`` in the shadow count; ``None`` skips it.
        self.plan_limits: PlanLimits | None = None
        #: Control-path limits and the problem of the last solve; both ``None``
        #: until the shadow runner shares them (then no rounding happens).
        self.capability: ActuatorCapability | None = None
        self.problem: Any = None
        #: (raw plan, rounded plan, reasons by step) of the last fresh solve.
        self._held: tuple[PlanResult, PlanResult, dict[int, str]] | None = None
        #: Quarter starts that grid-charged in the previous fresh plan (the
        #: hysteresis input of the charge-campaign minimum).
        self._prev_charge_starts: frozenset[datetime] = frozenset()
        #: Restart gate: pending until the four guards passed once after a
        #: start. ``gate`` is the diagnostics-visible result of the last
        #: evaluation. Not armed (False) outside production wiring.
        self.gate_pending: bool = False
        self.gate: FirstActionGate | None = None
        self.marker_honoured: bool = False
        #: Stored plan snapshot and its marker keys, used until a fresh solve.
        self._restored: tuple[dict[str, Any], tuple[Any, Any, Any]] | None = None

    def restore_plan(self, raw: Any, keys: tuple[Any, Any, Any]) -> None:
        """Keep a snapshot that passed ``plan_snapshot_valid`` for the first rounds."""
        self._restored = (dict(raw), keys)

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

    def arm_restart(self, marker_valid: bool) -> None:
        """Arm the first-action gate; no valid marker means a cold start."""
        self.chain = FallbackChain(resumed=marker_valid)
        self.marker_honoured = marker_valid
        self.gate_pending = True
        self.gate = None

    def discard_plan(self) -> None:
        """Forget the held plan so the next ``select`` starts from a fresh solve."""
        self._last_ok = None
        self._held = None
        self._prev_charge_starts = frozenset()
        self.commanded_battery_kw = None

    def _own_mode(self, reason: str) -> None:
        """Hand the battery to the native AlphaESS mode for this cycle."""
        self.own_mode_active = True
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

    def _hold_rounded(
        self,
        outcome: PlannerOutcome,
        plan: PlanResult,
        anchor: datetime | None = None,
    ) -> tuple[PlanResult, dict[int, str]]:
        """The plan with sub-minimum quarters rounded to hold, and the reasons.

        Rounded once per fresh solve against that solve's problem; an idle
        cycle reuses it. Without capability or problem the plan is unchanged.
        Charge runs below ``MIN_CHARGE_CAMPAIGN_KWH`` are held too, with
        hysteresis for runs that already charged in the previous fresh plan
        (matched by quarter start, so it needs ``anchor``).
        """
        if self._held is not None and self._held[0] is plan:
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
        )
        if anchor is not None:
            self._prev_charge_starts = frozenset(
                anchor + st.step * _STEP
                for st in rounded.steps
                if st.charge_ac_kwh - st.pv_used_kwh > 1e-6
            )
        self._held = (plan, rounded, reasons)
        return rounded, reasons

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
        self.skipped_modelled_quarters = 0
        self.quarter_decisions = ()
        self.precautionary_blocked_count = 0
        self.purchase_class_counts = _empty_purchase_counts()
        self.commanded_battery_kw = None
        try:
            mode = parse_steering(steering)
            if mode is Steering.EMS_LP:
                choice = self.chain.update(steering, outcome)
            else:
                # The chain's LP hysteresis is untouched outside ``ems_lp``.
                choice = choose(mode, None, RECOVERY_CYCLES)
            self.chosen = choice.source
            if choice.source != SOURCE_LP:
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
                self._own_mode(str(FallbackReason.LP_RECOVERING))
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
            rounded, held = self._hold_rounded(outcome, outcome.plan, anchor)
            quarter_rows = plan_to_quarter_rows(rounded, anchor, allow_grid_charging)
            if held:
                quarter_rows = tuple(
                    replace(r, not_executable=held[st.step]) if st.step in held else r
                    for st, r in zip(rounded.steps, quarter_rows, strict=True)
                )
            rows, skipped = mark_modelled_rows(
                _rows_from(now, quarter_rows),
                guard.modelled_starts if guard is not None else frozenset(),
            )
            self.skipped_modelled_quarters = skipped
            self._measure_non_steerable(outcome.plan, rows, anchor)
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
            )
            self.quarter_decisions = tuple(r.decision for r in rows if r.decision)
            charge_target, charge_class = lp_target_classified(
                rows,
                now,
                reserve_floor_kwh,
                _first_charge_start_soc(outcome.plan, rows, anchor, measured_soc_kwh),
            )
            if charge_class is not None:
                self.purchase_class_counts[str(charge_class)] += 1
            if charge_class is PurchaseClass.PRECAUTIONARY_BLOCKED:
                self.precautionary_blocked_count += 1
            if self.gate_pending and self.gate is not None:
                self.gate = replace(
                    self.gate,
                    purchase_class_ok=charge_class
                    is not PurchaseClass.PRECAUTIONARY_BLOCKED,
                )
                if not self.gate.purchase_class_ok:
                    self._own_mode(str(FallbackReason.LP_RECOVERING))
                    return ()
                if self.gate.passed:
                    self.gate_pending = False
            if blocked:
                # The class comes from SoC and floor only, never from the
                # target's ``purpose`` or ``compelled_kwh``. Export is not built.
                targets = (
                    [charge_target]
                    if charge_target is not None
                    and charge_class is PurchaseClass.RESERVE_RECOVERY
                    else []
                )
                if not targets:
                    self._own_mode(BLOCKED_UNCONFIRMED_TARIFFS)
                    return ()
            else:
                targets = [
                    t
                    for t in (
                        charge_target,
                        lp_export_target(
                            rows,
                            now,
                            reserve_floor_kwh,
                            guard.modelled_starts if guard is not None else frozenset(),
                        ),
                    )
                    if t is not None
                ]
            targets = [t for t in targets if _has_reason(t)]
            if not targets and skipped:
                # Only modelled-price charge rows: no LP target, the native
                # AlphaESS mode takes over.
                self._own_mode("modelled_prices_only")
                return ()
            # The LP chose itself: a rest (no executable charge or export row)
            # publishes nothing and nothing else may charge against it.
            self.source = SOURCE_LP
            self.commanded_battery_kw = _commanded_kw(outcome.plan, anchor, now)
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
