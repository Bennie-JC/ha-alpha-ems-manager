"""Learned-state persistence and battery learning for the coordinator."""

from __future__ import annotations

import dataclasses
import logging
import math
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from ..battery_history import samples_from_records, select_consistent_days
from ..const import (
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_LEARNING_SKIP_EXTERNAL,
    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
    DEFAULT_LEARNING_SKIP_EXTERNAL,
    DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
    EMS_STORE_DATA_KEY,
    MAX_BATTERY_POWER_KW,
    SOURCE_OVERRIDE_ALTERNATIVE,
    SOURCE_OVERRIDE_AUTO,
    SOURCE_OVERRIDE_PRIMARY,
)
from ..ems.assets.boiler_legionella import in_window
from ..ems.discovery.capacity import (
    CAPACITY_CONFIDENCE_LEARNED,
    CAPACITY_SOURCE_LEARNED,
)
from ..ems.emergency_reserve.learned import OutageProfile, suggest_reserve
from ..ems.emergency_reserve.runtime import targets_from_options
from ..ems.energy.source_select import Candidate, SourceChoice, select_source
from ..ems.forecast.battery_learn import (
    ROUND_TRIP_AC_RANGE,
    BatteryEstimate,
    estimate,
    estimate_windowed,
    learn_capacity,
    merge_windowed,
)
from ..ems.forecast.cop_learn import fit_cop, gate_cop
from ..ems.forecast.device_roles import (
    learned_base_subtract_roles,
    resolve_device_roles,
)
from ..ems.forecast.efficiency_resolve import next_last_trusted
from ..ems.forecast.error_trend import (
    BIAS_EVIDENCE_RETENTION,
    BIAS_MIN_EVIDENCE_DAYS,
    LOAD_CHAMPION_ID,
    PV_CORRECTION_ID,
    BiasCorrectionState,
    ErrorTrend,
    collect_flex_evidence,
    forecast_day_eligible,
)
from ..ems.forecast.flex_shadow import (
    attribution_summary,
    flagged_days_summary,
    indicative_eur_block,
    live_vs_shadow,
    outlier_rule_summary,
    promotion_status,
    shadow_day_row,
    shadow_gate,
)
from ..ems.forecast.indoor_obs import IndoorBuffer
from ..ems.forecast.inverter_profiles import (
    SOURCE_DEFAULT,
    InverterProfile,
    select_inverter_profile,
)
from ..ems.forecast.load import BiasCorrectedLoadForecaster
from ..ems.forecast.load_components import ComponentBias
from ..ems.forecast.load_metric import (
    REJECTION_DETAIL_KEYS,
    REJECTION_REASONS,
    min_quarters_for_day,
    since_install_start,
)
from ..ems.forecast.score import score
from ..ems.forecast.thermal import DEFAULT_COP_COOLING, DEFAULT_COP_HEATING
from ..ems.forecast.types import ForecastSeries
from ..ems.forecast.weather_errors import learn_error_table
from ..ems.forecast.weather_obs import ObsBuffer
from ..ems.insight.correction_overlay import effective_row
from ..ems.insight.counter_side import (
    SOURCE_COUNTERS,
    ac_round_trip,
    classify_counter_side,
)
from ..ems.insight.day_history import is_external
from ..ems_bridge import entry_options
from ..ems_history import (
    ALIGNMENT_BUFFER_CAP,
    ALIGNMENT_ROWS,
    COMPONENT_BIAS_KEY,
    LOAD_TREND_DAY_KEY,
    FixedSeriesForecaster,
    base_quarter_kwh,
    ensure_load_basis,
    flex_roles,
    load_basis,
    profiled_role_means,
    remember_issued,
    role_quarter_means,
    teach_pv_quarter_closed,
)
from ..energy_balance import evaluate_balance
from ..storage_reader import all_days, learned_days
from .load_challenge import (
    LoadScoreDay,
    advance_gate,
    record_champion_trend,
    record_trend,
    record_trend_split,
)
from .quality import store_weather_quality

_LOGGER = logging.getLogger(__name__)
_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


def persist_learned(coord: Any) -> None:
    """Hand the learned state to its store (debounced); never raises."""
    if coord.ems_store is None:
        return
    try:
        coord.ems_store.async_save(coord.ems_learned)
    except Exception as err:
        _LOGGER.warning(
            "EMS learned state could not be saved (%s: %s)",
            type(err).__name__,
            err,
        )


def apply_cop_gate(coord: Any) -> None:
    """Gate the learned COP, store it under ``thermal["cop"]`` and persist once.

    Rows come from ``coord.ems_cop_samples`` (empty when absent: every mode
    keeps its prior). Replaces the frozen state, so ``load`` and ``pv`` carry
    over untouched. Never raises.
    """
    try:
        rows = tuple(getattr(coord, "ems_cop_samples", None) or ())
        prior = (DEFAULT_COP_HEATING, DEFAULT_COP_COOLING)
        state = coord.ems_learned
        result = gate_cop(
            rows,
            fit_cop(rows, *prior),
            prior,
            state.thermal.get("cop"),
            datetime.now(UTC).date(),
        )
        coord.ems_learned = dataclasses.replace(
            state, thermal={**state.thermal, "cop": result}
        )
    except Exception as err:
        _LOGGER.warning("EMS COP gate failed (%s: %s)", type(err).__name__, err)
    persist_learned(coord)


OUTAGE_PROFILE_KEY = "outage_profile"


def refresh_learned_reserve(coord: Any) -> None:
    """Suggest the normal emergency reserve; advisory, never raises, never saves.

    The outage profile (``expected_hours`` and ``sample_count``) is read from the
    learned container's ``extra``; without one the suggestion is the default at
    zero confidence. The result is kept on the coordinator only.
    """
    try:
        raw = coord.ems_learned.extra.get(OUTAGE_PROFILE_KEY)
        profile = None
        if isinstance(raw, Mapping):
            profile = OutageProfile(
                float(raw["expected_hours"]), int(raw["sample_count"])
            )
        options = entry_options(coord)
        load = options.get(CONF_EMERGENCY_CRITICAL_LOAD_KW)
        capacity = getattr(coord.config, "battery_capacity_kwh", None) or 0.0
        coord.learned_reserve = suggest_reserve(
            profile,
            float(load) if isinstance(load, (int, float)) else 0.0,
            targets_from_options(options),
            1.0,
            0.0,
            capacity_kwh=float(capacity),
        )
    except Exception as err:
        _LOGGER.debug("learned reserve skipped: %s", err)


def schedule_battery_learning(coord: Any) -> None:
    """Start the daily battery learning job when the local date changed."""
    today = dt_util.now().date()
    if coord._battery_learn_day == today:
        return
    coord._battery_learn_day = today
    refresh_learned_reserve(coord)
    coord.hass.async_create_task(coord.async_learn_battery())


def restore_learned_battery(coord: Any) -> None:
    """Restore ``coord.learned_battery`` from the stored battery section.

    Without this the learned model is unset after a restart until the daily
    job re-estimates it. A missing, malformed or empty section leaves it unset;
    never raises.
    """
    raw = getattr(getattr(coord, "ems_learned", None), "battery", None)
    if not isinstance(raw, Mapping) or not raw:
        return
    try:
        known = {f.name for f in dataclasses.fields(BatteryEstimate)}
        coord.learned_battery = BatteryEstimate(
            **{k: v for k, v in raw.items() if k in known}
        )
    except Exception as err:
        _LOGGER.debug("stored battery model not restored: %s", err)


def _keep_previous_standby(
    result: BatteryEstimate, previous: BatteryEstimate | None
) -> BatteryEstimate:
    """Carry the stored standby loss (and its confidence) over an empty result."""
    prev_w = getattr(previous, "standby_w", None)
    if result.standby_w is not None or prev_w is None:
        return result
    conf = dict(result.confidence)
    prev_conf = getattr(previous, "confidence", None)
    if isinstance(prev_conf, Mapping) and "standby_w" in prev_conf:
        conf["standby_w"] = prev_conf["standby_w"]
    return dataclasses.replace(result, standby_w=prev_w, confidence=conf)


#: Confidence keys that belong to the learned round trip.
_ROUND_TRIP_CONFIDENCE_KEYS = ("round_trip", "charge_eff", "discharge_eff")


def _keep_previous_round_trip(
    result: BatteryEstimate, previous: BatteryEstimate | None
) -> BatteryEstimate:
    """Carry the stored round trip (and related fields) over an empty result.

    A learning round without valid windows gives ``round_trip=None``; the
    previously learned value, its efficiencies, rejection reason and confidence
    then survive. A new round trip always wins.
    """
    prev_rt = getattr(previous, "round_trip", None)
    if result.round_trip is not None or prev_rt is None:
        return result
    conf = dict(result.confidence)
    prev_conf = getattr(previous, "confidence", None)
    if isinstance(prev_conf, Mapping):
        for key in _ROUND_TRIP_CONFIDENCE_KEYS:
            if key in prev_conf:
                conf[key] = prev_conf[key]
    return dataclasses.replace(
        result,
        round_trip=prev_rt,
        round_trip_raw=previous.round_trip_raw,
        round_trip_visible=previous.round_trip_visible,
        inverter_efficiency=previous.inverter_efficiency,
        inverter_source=getattr(previous, "inverter_source", None),
        charge_eff=previous.charge_eff,
        discharge_eff=previous.discharge_eff,
        rejected_reason=previous.rejected_reason,
        confidence=conf,
    )


def _keep_capacity(
    result: BatteryEstimate, previous: BatteryEstimate | None
) -> BatteryEstimate:
    """Carry the previous capacity over when the new result has none."""
    if result.capacity_kwh is not None or previous is None:
        return result
    if previous.capacity_kwh is None:
        return result
    return dataclasses.replace(
        result,
        capacity_kwh=previous.capacity_kwh,
        capacity_source=previous.capacity_source,
        capacity_confidence=previous.capacity_confidence,
    )


#: A default profile whose voltage was unavailable is retried at most this often.
INVERTER_PROFILE_RETRY = timedelta(hours=1)


def _read_voltage(hass: Any, entity_ids: list[str]) -> float | None:
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        try:
            value = float(state.state) if state is not None else None
        except (TypeError, ValueError):
            continue
        if value is not None and math.isfinite(value):
            return value
    return None


def _device_identity(coord: Any) -> tuple[str | None, str | None, list[str]]:
    """Manufacturer, model and voltage entities of the battery source device."""
    entity_id = getattr(coord.config, "battery_soc_entity", None) or getattr(
        coord.config, "battery_power_entity", None
    )
    if not entity_id:
        return None, None, []
    ereg = er.async_get(coord.hass)
    entry = ereg.async_get(entity_id)
    if entry is None or not entry.device_id:
        return None, None, []
    device = dr.async_get(coord.hass).async_get(entry.device_id)
    volts = [
        e.entity_id
        for e in er.async_entries_for_device(ereg, entry.device_id)
        if (e.device_class or e.original_device_class) == "voltage"
    ]
    # A pack voltage is preferred over any other voltage on the same device.
    volts.sort(key=lambda eid: "batt" not in eid.lower())
    if device is None:
        return None, None, volts
    return device.manufacturer, device.model, volts


def resolve_inverter_profile(coord: Any) -> InverterProfile:
    """Pick and cache the inverter profile; never raises, no setting involved."""
    try:
        manufacturer, model, volts = _device_identity(coord)
        voltage = _read_voltage(coord.hass, volts)
    except Exception as err:
        _LOGGER.debug("Inverter profile lookup failed: %s", err)
        manufacturer = model = voltage = None
    profile = select_inverter_profile(manufacturer, model, voltage)
    coord.inverter_profile = profile
    coord._inverter_profile_checked = dt_util.utcnow()
    return profile


def retry_inverter_profile(coord: Any, now: datetime) -> None:
    """Re-resolve a ``default`` profile at most once per hour; no-op once resolved."""
    profile = getattr(coord, "inverter_profile", None)
    if profile is not None and profile.source != SOURCE_DEFAULT:
        return
    checked = getattr(coord, "_inverter_profile_checked", None)
    if checked is not None and now - checked < INVERTER_PROFILE_RETRY:
        return
    resolve_inverter_profile(coord)


def _counter_round_trip(coord: Any) -> Any:
    """The AC round trip from the counter window, or ``None`` (today's path).

    Needs both counters configured and an ``ac`` verdict; a missing, short,
    undetermined or out-of-range window (e.g. right after a restart) changes
    nothing.
    """
    try:
        cfg = coord.config
        if not (
            cfg.battery_charge_energy_entity and cfg.battery_discharge_energy_entity
        ):
            return None
        window = getattr(coord, "battery_counter_window", None)
        if window is None:
            return None
        samples = window.samples
        verdict = classify_counter_side(
            samples,
            cfg.battery_max_charge_kw,
            cfg.battery_max_discharge_kw,
            MAX_BATTERY_POWER_KW,
        )
        found = ac_round_trip(samples, verdict)
        if found.value is None:
            return None
        # Same plausibility range as the windowed estimate: an out-of-range
        # counter value never replaces the stored round trip.
        low, high = ROUND_TRIP_AC_RANGE
        return found if low < found.value < high else None
    except Exception as err:
        _LOGGER.debug("counter round trip skipped: %s", err)
        return None


async def learn_battery(coord: Any) -> None:
    """Estimate the battery model and persist it; never raises."""
    try:
        store = coord.hass.data.get(EMS_STORE_DATA_KEY, {}).get(coord.entry.entry_id)
        capacity = getattr(coord.config, "battery_capacity_kwh", None)
        if store is None:
            return
        tag = getattr(coord, "source_tag", None)
        tag = tag if isinstance(tag, Mapping) else {}
        records, info = select_consistent_days(
            all_days(coord),
            tag.get("fingerprint"),
            single_device=tag.get("single_device"),
        )
        if not capacity or capacity <= 0:
            # No configured capacity: propose one (``likely``, never confirmed).
            # It is shown with its source; the planner keeps getting ``None``.
            found = await coord.hass.async_add_executor_job(
                lambda: learn_capacity(samples_from_records(records, 1.0))
            )
            if found is None:
                return
            proposal = BatteryEstimate(
                None,
                None,
                found.capacity_kwh,
                confidence={"capacity_kwh": round(1.0 - found.spread_frac, 4)},
                capacity_source=CAPACITY_SOURCE_LEARNED,
                capacity_confidence=CAPACITY_CONFIDENCE_LEARNED,
            )
            result = proposal
        else:
            counters = _counter_round_trip(coord)

            def _learn() -> BatteryEstimate:
                samples = samples_from_records(records, capacity)
                eta_i = getattr(getattr(coord, "inverter_profile", None), "eta_i", None)
                if counters is not None:
                    # AC-side counters already include the inverter loss.
                    eta_i = 1.0
                # Standby and capacity come from the whole history; the round
                # trip comes from the 7-day windows.
                full = estimate(
                    samples,
                    capacity,
                    eta_i,
                    inverter_profile_source=getattr(
                        getattr(coord, "inverter_profile", None),
                        "source",
                        SOURCE_DEFAULT,
                    ),
                )
                merged = merge_windowed(
                    full, estimate_windowed(samples, capacity, eta_i)
                )
                if counters is None:
                    return merged
                conf = dict(merged.confidence)
                conf["round_trip"] = counters.confidence
                return dataclasses.replace(
                    merged,
                    round_trip=counters.value,
                    round_trip_visible=counters.value,
                    inverter_efficiency=1.0,
                    inverter_source=SOURCE_COUNTERS,
                    rejected_reason=None,
                    confidence=conf,
                )

            result = await coord.hass.async_add_executor_job(_learn)
            result = _keep_capacity(result, coord.learned_battery)

        result = dataclasses.replace(
            result,
            days_used=info["days_used"],
            days_skipped=info["days_skipped"],
            mixed_meter_devices=info["mixed_meter_devices"],
            source_match=info["match"],
            legacy_days_used=info["legacy_days_used"],
        )
        result = _keep_previous_standby(result, getattr(coord, "learned_battery", None))
        result = dataclasses.replace(
            result,
            last_trusted=next_last_trusted(
                result,
                getattr(getattr(coord, "learned_battery", None), "last_trusted", None),
                dt_util.now().date(),
            ),
        )
        # After ``last_trusted``: a kept round trip must not refresh the
        # freshness of the trusted value.
        result = _keep_previous_round_trip(
            result, getattr(coord, "learned_battery", None)
        )
        # ``ems_learned`` is the single in-memory state shared with the
        # per-quarter save, so neither path can overwrite the other.
        learned = dataclasses.replace(
            coord.ems_learned, battery=dataclasses.asdict(result)
        )
        store.async_save(learned)
        coord.ems_learned = learned
        coord.learned_battery = result
    except Exception as err:
        _LOGGER.debug("battery learning skipped: %s", err)


SCORE_KEY = "load_score_day"
TREND_DAY_KEY = LOAD_TREND_DAY_KEY
TREND_KEY = "forecast_error_trend"


def error_trend(coord: Any) -> ErrorTrend:
    """The coordinator's error trend; an empty one is restored from the store."""
    trend = getattr(coord, "forecast_error_trend", None)
    if trend is None:
        trend = coord.forecast_error_trend = ErrorTrend()
    store = getattr(coord, "runtime_store", None)
    if store is not None and not trend.to_dict()["data"]:
        trend = ErrorTrend.from_dict(store.get(TREND_KEY))
        coord.forecast_error_trend = trend
    return trend


def persist_error_trend(coord: Any) -> None:
    """Hand the error trend to the runtime store (debounced); never raises."""
    store = getattr(coord, "runtime_store", None)
    if store is None:
        return
    try:
        store.set_section(TREND_KEY, coord.forecast_error_trend.to_dict())
    except Exception as err:
        _LOGGER.warning(
            "EMS error trend could not be saved (%s: %s)", type(err).__name__, err
        )


BIAS_KEY = "bias_correction"
_BIAS_FORECASTERS = {"load": LOAD_CHAMPION_ID, "pv": PV_CORRECTION_ID}


def restore_bias_correction(coord: Any) -> BiasCorrectionState:
    """The coordinator's bias corrections, restored from the runtime store once."""
    state = getattr(coord, "bias_correction", None)
    if isinstance(state, BiasCorrectionState):
        return state
    store = getattr(coord, "runtime_store", None)
    state = BiasCorrectionState.from_dict(
        None if store is None else store.get(BIAS_KEY)
    )
    coord.bias_correction = state
    return state


def persist_bias_correction(coord: Any) -> None:
    """Hand the bias corrections to the runtime store (debounced); never raises."""
    store = getattr(coord, "runtime_store", None)
    if store is None:
        return
    try:
        store.set_section(BIAS_KEY, restore_bias_correction(coord).to_dict())
    except Exception as err:
        _LOGGER.warning(
            "EMS bias correction could not be saved (%s: %s)", type(err).__name__, err
        )


def update_bias_correction(
    coord: Any,
    day: date,
    eligible: bool,
    quantities: tuple[str, ...] = ("load", "pv"),
) -> None:
    """Advance the bias corrections by one day; never raises.

    ``eligible`` is the day gate (forecast component dominates). The signed
    direction and size of each quantity come from its own error-trend bucket.
    """
    try:
        state = restore_bias_correction(coord)
        trend = error_trend(coord)
        changed = False
        for quantity in quantities:
            bias = trend.day_bias(quantity, _BIAS_FORECASTERS[quantity], day)
            changed |= state.step_day(quantity, day, eligible, bias)
        if changed:
            persist_bias_correction(coord)
    except Exception as err:
        _LOGGER.warning(
            "EMS bias correction update failed (%s: %s)", type(err).__name__, err
        )


BIAS_EVIDENCE_KEY = "bias_evidence"


def bias_evidence_days(coord: Any) -> list[dict[str, Any]]:
    """The passive flex-route evidence rows (oldest first), restored once."""
    rows = getattr(coord, "bias_evidence_rows", None)
    if isinstance(rows, list):
        return rows
    store = getattr(coord, "runtime_store", None)
    raw = None if store is None else store.get(BIAS_EVIDENCE_KEY)
    out: list[dict[str, Any]] = []
    items = raw.get("days") if isinstance(raw, Mapping) else None
    for row in items if isinstance(items, list) else ():
        if isinstance(row, Mapping) and isinstance(row.get("day"), str):
            out.append(dict(row))
    coord.bias_evidence_rows = out = out[-BIAS_EVIDENCE_RETENTION:]
    return out


BIAS_SIGN_CONVENTION = (
    "bias_pct = 100 x (forecast - actual) / actual: positive means "
    "over-forecast (forecast above actual)"
)


def bias_evidence_block(coord: Any, *, flex: bool) -> dict[str, Any]:
    """Diagnostics view of the passive evidence; the correction is never applied."""
    rows = bias_evidence_days(coord)
    block: dict[str, Any] = {
        "route": "flex" if flex else "standard",
        "evidence_days": sum(1 for r in rows if r.get("eligible") is True),
        # Evidence cannot lead to application on the flex route: no target.
        "required_days": None if flex else BIAS_MIN_EVIDENCE_DAYS,
        "sign_convention": BIAS_SIGN_CONVENTION,
        "days": [dict(r) for r in rows],
        "applied": False,
        "external_quarters": external_skip_block(coord),
    }
    if flex:
        block["status"] = "not_applied_by_design"
        block["route_note"] = "not applied by design (flex route)"
    return block


def _trace_learner_overlay(coord: Any, day: date, overlay: Any) -> None:
    """Shadow trace: the overlaid fields a learner would read for ``day``.

    Used with the option off; the learners keep reading the raw rows.
    """
    fields = sorted(f for (d, f) in overlay or () if d == day.isoformat())
    trace = getattr(coord, "learner_overlay_trace", None)
    if not isinstance(trace, dict):
        trace = {}
        coord.learner_overlay_trace = trace
    if fields:
        trace[day.isoformat()] = fields
    else:
        trace.pop(day.isoformat(), None)


def plan_infeasible_day_skipped(coord: Any, day: date) -> bool:
    """Whether the learners must skip ``day``: its stored plan was infeasible.

    Only with ``learning_skip_infeasible_plan_days`` on (default off). Reads the
    decision-day row of ``day`` through the correction overlay (a withdrawn flag
    never excludes the day); a missing row, a row of schema below 6 or a flag
    that is not exactly True never excludes the day. With the option off the
    learners are unchanged and ``coord.learner_overlay_trace`` lists the
    overlaid days (what would change). Never raises.
    """
    try:
        overlay = getattr(coord, "correction_overlay", None)
        if not bool(
            entry_options(coord).get(
                CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
                DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
            )
        ):
            _trace_learner_overlay(coord, day, overlay)
            return False
        store = getattr(coord, "decision_day_store", None)
        row = None if store is None else store.get_row(day.isoformat())
        if not isinstance(row, Mapping):
            return False
        row = effective_row(day.isoformat(), row, overlay)
        schema = row.get("schema")
        if isinstance(schema, bool) or not isinstance(schema, int) or schema < 6:
            return False
        return row.get("planned_over_feasible") is True
    except Exception as err:
        _LOGGER.debug("EMS infeasible-plan gate unreadable (%s)", err)
        return False


EXTERNAL_COUNT_RETENTION = 30


def external_quarter_count(coord: Any, day: date) -> int:
    """Number of tagged quarters in the stored execution of ``day``.

    Reads ``evidence_store`` (section ``execution``); never raises, 0 when unknown.
    """
    try:
        store = getattr(coord, "evidence_store", None)
        record = None if store is None else store.get_day(day.isoformat())
        section = record.get("execution") if isinstance(record, Mapping) else None
        quarters = section.get("quarters") if isinstance(section, Mapping) else None
        if not isinstance(quarters, Mapping):
            return 0
        return sum(1 for q in quarters.values() if is_external(q))
    except Exception as err:
        _LOGGER.debug("EMS external-quarter count unreadable (%s)", err)
        return 0


def external_day_skipped(coord: Any, day: date) -> bool:
    """Whether the learners and error statistics must skip ``day``.

    The learners work on whole days, so a day holding at least one tagged quarter
    is the unit that is skipped. True only with ``learning_skip_external`` on
    (default off). With the option off the day is only counted as one that would
    have been skipped (``external_skip_block``); nothing else changes. Never raises.
    """
    try:
        count = external_quarter_count(coord, day)
        if count <= 0:
            return False
        on = bool(
            entry_options(coord).get(
                CONF_LEARNING_SKIP_EXTERNAL, DEFAULT_LEARNING_SKIP_EXTERNAL
            )
        )
        days = getattr(coord, "learning_external_days", None)
        if not isinstance(days, dict):
            days = coord.learning_external_days = {}
        days[day.isoformat()] = count
        for key in sorted(days)[:-EXTERNAL_COUNT_RETENTION]:
            del days[key]
        return on
    except Exception as err:
        _LOGGER.debug("EMS external-quarter gate unreadable (%s)", err)
        return False


def external_skip_block(coord: Any) -> dict[str, Any]:
    """Diagnostics: days and quarters skipped (option on) or that would be (off)."""
    try:
        on = bool(
            entry_options(coord).get(
                CONF_LEARNING_SKIP_EXTERNAL, DEFAULT_LEARNING_SKIP_EXTERNAL
            )
        )
    except Exception:
        on = False
    days = getattr(coord, "learning_external_days", None)
    days = days if isinstance(days, dict) else {}
    return {
        "enabled": on,
        "mode": "skipped" if on else "shadow_would_skip",
        "days": len(days),
        "quarters": sum(int(v) for v in days.values()),
    }


def _collect_flex_evidence(coord: Any, day: date) -> None:
    """Record the evidence row of one closed flex-route day; never raises.

    Separate from ``update_bias_correction``: nothing here changes a factor.
    The bias is the champion trend's (base series), not the LP series.
    """
    try:
        rows = bias_evidence_days(coord)
        key = day.isoformat()
        if any(r.get("day") == key for r in rows):
            return
        if plan_infeasible_day_skipped(coord, day) or external_day_skipped(coord, day):
            return
        evidence = getattr(coord, "evidence_store", None)
        record = None if evidence is None else evidence.get_day(key)
        regret = record.get("regret") if isinstance(record, Mapping) else None
        bias = error_trend(coord).day_bias("load", LOAD_CHAMPION_ID, day)
        rows.append({"day": key, **collect_flex_evidence(regret, bias)})
        rows.sort(key=lambda r: r["day"])
        del rows[:-BIAS_EVIDENCE_RETENTION]
        store = getattr(coord, "runtime_store", None)
        if store is not None:
            store.set_section(BIAS_EVIDENCE_KEY, {"v": 1, "days": rows})
    except Exception as err:
        _LOGGER.warning("EMS bias evidence failed (%s: %s)", type(err).__name__, err)


FLEX_SHADOW_KEY = "flex_bias_shadow"
FLEX_SHADOW_RETENTION = 30


def flex_shadow_days(coord: Any) -> list[dict[str, Any]]:
    """The stored shadow-versus-actual rows (oldest first), restored once."""
    rows = getattr(coord, "flex_bias_shadow_rows", None)
    if isinstance(rows, list):
        return rows
    store = getattr(coord, "runtime_store", None)
    raw = None if store is None else store.get(FLEX_SHADOW_KEY)
    items = raw.get("days") if isinstance(raw, Mapping) else None
    out = [
        dict(r)
        for r in (items if isinstance(items, list) else ())
        if isinstance(r, Mapping) and isinstance(r.get("day"), str)
    ]
    coord.flex_bias_shadow_rows = out = out[-FLEX_SHADOW_RETENTION:]
    return out


def mean_import_price_by_day(coord: Any, days: Iterable[str]) -> dict[str, float]:
    """Mean finite quarter buy price per ISO day; days without prices are absent.

    Reads ``coord._prices_for_day`` (persisted issuances for past days). Never
    raises; a day without a finite price maps to nothing.
    """
    out: dict[str, float] = {}
    for iso in days:
        try:
            resolved = coord._prices_for_day(date.fromisoformat(iso), 96)
            buy = resolved[0] if resolved is not None else ()
            vals = [
                float(v)
                for v in buy
                if isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
            ]
        except Exception:
            continue
        if vals:
            out[iso] = sum(vals) / len(vals)
    return out


def buy_prices_by_day(coord: Any, days: Iterable[str]) -> dict[str, list[Any]]:
    """The 96 buy prices per ISO day (non-finite entries as None); never raises."""
    out: dict[str, list[Any]] = {}
    for iso in days:
        try:
            resolved = coord._prices_for_day(date.fromisoformat(iso), 96)
            buy = resolved[0] if resolved is not None else ()
            out[iso] = [
                float(v)
                if isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
                else None
                for v in buy
            ]
        except Exception:
            continue
    return out


def flex_shadow_block(
    coord: Any,
    *,
    flex: bool,
    forecast_load_eur: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Diagnostics view of the shadow measurement; never applied."""
    rows = flex_shadow_days(coord) if flex else []
    promotion = promotion_status(rows)
    promotion["indicative_eur"] = indicative_eur_block(
        rows,
        promotion["window_days"],
        forecast_load_eur,
        mean_import_price_by_day(coord, promotion["window_days"]),
        buy_prices_by_day(coord, promotion["window_days"]) if flex else {},
        {
            r["day"]: r
            for r in (load_alignment_rows(coord) if flex else [])
            if isinstance(r.get("day"), str)
        },
    )
    ind = promotion["indicative_eur"]
    promotion["price_based_saving_eur"] = ind["total_saving_eur_price_based"]
    promotion["days_without_regret"] = sum(
        1
        for d in ind["days"]
        if d["saving_eur"] is None and d.get("saving_eur_price_based") is not None
    )
    return {
        "route": "flex" if flex else "standard",
        "days": [dict(r) for r in rows],
        "applied": False,
        "gate": shadow_gate(rows),
        "promotion": promotion,
        "promotion_fast": promotion_status(rows, prefix="ratio2_"),
        "promotion_intraday": promotion_status(rows, prefix="intraday_"),
        "promotion_robust": promotion_status(rows, prefix="robust_"),
        "flagged_days": flagged_days_summary(rows),
        "outlier_rule": outlier_rule_summary(rows),
        "live_vs_shadow": live_vs_shadow(rows),
        "attribution": attribution_summary(rows),
        "sign_convention": (
            "improvement_kwh = |lp - target| - |shadow - target|: positive "
            "means the shadow total was closer to actual base plus add-back"
        ),
    }


def _record_shadow_rows(coord: Any) -> None:
    """Store one shadow row per closed flex day, once; never raises."""
    try:
        rows = flex_shadow_days(coord)
        known = {r.get("day") for r in rows}
        evidence = bias_evidence_days(coord)
        added = False
        for alignment in load_alignment_rows(coord):
            if not isinstance(alignment, Mapping) or alignment.get("day") in known:
                continue
            row = shadow_day_row(alignment, evidence, rows)
            if row is None:
                continue
            rows.append(row)
            known.add(row["day"])
            added = True
        if not added:
            return
        rows.sort(key=lambda r: r["day"])
        del rows[:-FLEX_SHADOW_RETENTION]
        store = getattr(coord, "runtime_store", None)
        if store is not None:
            store.set_section(FLEX_SHADOW_KEY, {"v": 1, "days": rows})
    except Exception as err:
        _LOGGER.warning("EMS flex shadow failed (%s: %s)", type(err).__name__, err)


def _advance_bias(coord: Any, completed: date, quantities: tuple[str, ...]) -> None:
    """Evaluate the day before ``completed``: its regret split is stored by now."""
    day = completed - timedelta(days=1)
    eligible = False
    try:
        evidence = getattr(coord, "evidence_store", None)
        record = None if evidence is None else evidence.get_day(day.isoformat())
        eligible = forecast_day_eligible((record or {}).get("regret")) and not (
            plan_infeasible_day_skipped(coord, day) or external_day_skipped(coord, day)
        )
    except Exception as err:
        _LOGGER.debug("EMS bias gate unreadable (%s)", err)
    update_bias_correction(coord, day, eligible, quantities)


def _load_learner(coord: Any) -> BiasCorrectedLoadForecaster:
    state = coord.ems_learned.load
    if state:
        return BiasCorrectedLoadForecaster.from_state(
            state, FixedSeriesForecaster(None)
        )
    return BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))


#: Basis of the champion values written from now on (flex roles subtracted on
#: the legacy-baseline basis: no double airco, typed boiler mean).
CHAMPION_BASIS_TAG = "flex_v2"


def record_issued_champion(coord: Any, issued: Mapping[Any, float], tz: tzinfo) -> None:
    """Store the base-load champion per quarter at issue time; never raises.

    The issued load is the legacy baseline (``issued_base_by_quarter``: EV
    removed only, so it still contains boiler and airco). With classified
    flexible roles their quarter means are subtracted first (floored at 0), so
    the champion is on the base-load basis the measured actual uses; without
    flexible roles the issued load is kept as is. The result is scaled by the
    bucket correction of the learner, which is trained on the base load. A
    value stored earlier is kept, so the champion is the one issued before its
    quarter. Days stored before this basis change stay on the old basis.
    """
    try:
        store = getattr(coord, "_ems_issued_champion", None)
        if store is None:
            return
        learner = _load_learner(coord)
        try:
            flex_means = _flex_slot_means(coord, list(issued), tz)
        except Exception as err:
            # Keep recording (old basis) rather than lose the champion.
            _LOGGER.warning(
                "EMS champion flex roles not subtracted (%s: %s)",
                type(err).__name__,
                err,
            )
            flex_means = {}
        legacy = getattr(coord, "_ems_issued_champion_legacy", None)
        if legacy is not None:
            remember_issued(
                legacy,
                [
                    (key, value * learner.correction_for(key.astimezone(tz)))
                    for key, value in issued.items()
                ],
            )
        remember_issued(
            store,
            [
                (
                    key,
                    _base_part(value, key, flex_means)
                    * learner.correction_for(key.astimezone(tz)),
                )
                for key, value in issued.items()
            ],
        )
    except Exception as err:
        _LOGGER.warning(
            "EMS champion load not recorded (%s: %s)", type(err).__name__, err
        )
    _record_shadow_base_native(coord, issued, tz)


def _flex_slot_means(
    coord: Any, keys: Iterable[datetime], tz: tzinfo
) -> dict[str, dict[datetime, float]]:
    """Per flexible role the mean to subtract per issued quarter; empty without.

    Roles the legacy baseline already removed (``learned_base_subtract_roles``)
    are left out. The mean is the one the plan add-back uses
    (``profiled_role_means``: typed boiler mean by day type, flat otherwise;
    airco flat, no temperature factor).
    """
    options = entry_options(coord)
    flex = frozenset(flex_roles(resolve_device_roles(options)))
    flex -= set(learned_base_subtract_roles(options))
    if not flex:
        return {}
    ordered = list(keys)
    local = [k.astimezone(tz) for k in ordered]
    days = [loc.date() for loc in local]
    slots = [loc.hour * 4 + loc.minute // 15 for loc in local]
    history = learned_days(coord)
    holiday_period = (
        getattr(getattr(coord, "config", None), "holiday_period_day_type", False)
        is True
    )
    return {
        role: dict(
            zip(
                ordered,
                profiled_role_means(
                    history, role, days, slots, holiday_period=holiday_period
                ),
                strict=True,
            )
        )
        for role in sorted(flex)
    }


def _base_part(
    value: float, key: datetime, means: Mapping[str, Mapping[datetime, float]]
) -> float:
    """``value`` minus the flexible role means of its quarter, floored at 0."""
    if not means:
        return value
    return max(0.0, float(value) - sum(series[key] for series in means.values()))


def _record_shadow_base_native(
    coord: Any, issued: Mapping[Any, float], tz: tzinfo
) -> None:
    """Shadow: issued legacy load minus the flexible role means, per quarter.

    Diagnostics only, never feeds the plan. Floored at 0, first write wins,
    kept in the alignment state (``shadow_base_native``: quarter UTC ISO ->
    kWh). Without flexible roles nothing is recorded. Never raises.
    """
    try:
        flex = flex_roles(resolve_device_roles(entry_options(coord)))
        if not flex:
            return
        days = learned_days(coord)
        means = {role: role_quarter_means(days, role) for role in sorted(flex)}
        state = _alignment_for_basis(coord, load_basis(flex))
        shadow = state.setdefault(SHADOW_KEY, {})
        changed = False
        for start, value in issued.items():
            if value is None:
                continue
            key = start.astimezone(UTC).isoformat()
            if key in shadow:
                continue
            local = start.astimezone(tz)
            slot = local.hour * 4 + local.minute // 15
            shadow[key] = max(
                0.0, float(value) - sum(series[slot] for series in means.values())
            )
            changed = True
        while len(shadow) > ALIGNMENT_BUFFER_CAP:
            del shadow[min(shadow)]
            changed = True
        if changed:
            _persist_alignment(coord, state)
    except Exception as err:
        _LOGGER.warning(
            "EMS shadow base-native load not recorded (%s: %s)",
            type(err).__name__,
            err,
        )


ALIGNMENT_KEY = "load_alignment"
SHADOW_KEY = "shadow_base_native"
_QUARTER = timedelta(minutes=15)


# Quarters whose flex add-back was skipped (immature learner bucket), kept
# beside the alignment state so it survives a restart and a basis change.
ADDBACK_SKIPPED_KEY = "addback_skipped"
ADDBACK_SKIPPED_CAP = 7 * 100

# Closed days that gave no usable ratio, one reason each (diagnostics only).
REJECTED_DAYS_KEY = "rejected_days"


def _empty_alignment(basis: str | None) -> dict[str, Any]:
    return {
        "basis": basis,
        "acc": None,
        "buffer": {},
        "rows": [],
        REJECTED_DAYS_KEY: [],
        SHADOW_KEY: {},
    }


def restore_load_alignment(coord: Any) -> dict[str, Any]:
    """The load alignment state, restored from the runtime store once."""
    state = getattr(coord, "load_alignment", None)
    if isinstance(state, dict):
        return state
    stored = None
    store = getattr(coord, "runtime_store", None)
    if store is not None:
        try:
            stored = store.get(ALIGNMENT_KEY)
        except Exception:  # never blocks the forecast path
            stored = None
    state = _empty_alignment(None)
    if isinstance(stored, dict):
        acc, buffer, rows = stored.get("acc"), stored.get("buffer"), stored.get("rows")
        state = {
            "basis": stored.get("basis"),
            "acc": acc if isinstance(acc, dict) else None,
            "buffer": buffer if isinstance(buffer, dict) else {},
            "rows": [r for r in rows if isinstance(r, dict)]
            if isinstance(rows, list)
            else [],
        }
        rejected = stored.get(REJECTED_DAYS_KEY)
        state[REJECTED_DAYS_KEY] = (
            [
                {
                    "day": str(r["day"]),
                    "reason": r["reason"],
                    **{
                        k: r[k]
                        for k in REJECTION_DETAIL_KEYS
                        if k in r and (r[k] is None or (type(r[k]) is int))
                    },
                }
                for r in rejected
                if isinstance(r, dict)
                and "day" in r
                and r.get("reason") in REJECTION_REASONS
            ][-ALIGNMENT_ROWS:]
            if isinstance(rejected, list)
            else []
        )
        shadow = stored.get(SHADOW_KEY)
        state[SHADOW_KEY] = (
            {
                str(k): float(v)
                for k, v in shadow.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
            if isinstance(shadow, dict)
            else {}
        )
        skipped = stored.get(ADDBACK_SKIPPED_KEY)
        if isinstance(skipped, dict):
            state[ADDBACK_SKIPPED_KEY] = {
                str(k): float(v)
                for k, v in skipped.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
    coord.load_alignment = state
    return state


def _persist_alignment(coord: Any, state: dict[str, Any]) -> None:
    store = getattr(coord, "runtime_store", None)
    if store is None:
        return
    try:
        store.set_section(ALIGNMENT_KEY, state)
    except Exception as err:
        _LOGGER.warning(
            "EMS load alignment could not be saved (%s: %s)", type(err).__name__, err
        )


def _alignment_for_basis(coord: Any, basis: str) -> dict[str, Any]:
    """The state for ``basis``; a changed basis drops accumulator, buffer, rows."""
    state = restore_load_alignment(coord)
    if state.get("basis") != basis:
        had = state.get("basis") is not None
        skipped = state.get(ADDBACK_SKIPPED_KEY)
        state.clear()
        state.update(_empty_alignment(basis))
        if skipped:  # the skip counter must outlive the basis change it measures
            state[ADDBACK_SKIPPED_KEY] = skipped
        if had:
            _persist_alignment(coord, state)
    return state


def record_addback_skipped(coord: Any, skipped: dict[str, float]) -> None:
    """Remember per quarter (UTC ISO start -> kWh) the skipped add-back; never raises.

    A later plan overwrites the same quarter, so the daily count never inflates.
    """
    try:
        if not skipped:
            return
        state = restore_load_alignment(coord)
        buffer = state.setdefault(ADDBACK_SKIPPED_KEY, {})
        changed = False
        for key, kwh in skipped.items():
            if buffer.get(key) != kwh:
                buffer[key] = kwh
                changed = True
        while len(buffer) > ADDBACK_SKIPPED_CAP:
            del buffer[min(buffer)]
            changed = True
        if changed:
            _persist_alignment(coord, state)
    except Exception as err:
        _LOGGER.debug("EMS add-back skip not recorded (%s)", err)


def addback_skipped_per_day(coord: Any, tz: tzinfo) -> dict[str, dict[str, Any]]:
    """Skipped quarters and kWh per local day (oldest first); never raises."""
    try:
        buffer = restore_load_alignment(coord).get(ADDBACK_SKIPPED_KEY) or {}
        days: dict[str, dict[str, Any]] = {}
        for key in sorted(buffer):
            row = days.setdefault(
                _local_day(key, tz).isoformat(), {"quarters": 0, "kwh": 0.0}
            )
            row["quarters"] += 1
            row["kwh"] += float(buffer[key])
        return {
            d: {"quarters": r["quarters"], "kwh": round(r["kwh"], 4)}
            for d, r in days.items()
        }
    except Exception:
        return {}


def _local_day(key: str, tz: tzinfo) -> date:
    return datetime.fromisoformat(key).astimezone(tz).date()


def _local_quarter_index(key: str, day: date, tz: tzinfo) -> int:
    """Quarter index of a UTC key within local day ``day`` (0 = local midnight)."""
    start = datetime.combine(day, datetime.min.time(), tzinfo=tz).astimezone(UTC)
    return int((datetime.fromisoformat(key).astimezone(UTC) - start) / _QUARTER)


def _full_day_quarters(day: date, tz: tzinfo) -> int:
    midnight = datetime.min.time()
    start = datetime.combine(day, midnight, tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), midnight, tzinfo=tz)
    return int((end.astimezone(UTC) - start) / _QUARTER)


def record_alignment_series(
    coord: Any,
    series: ForecastSeries,
    base: ForecastSeries,
    basis: str,
    tz: tzinfo,
) -> None:
    """Remember the LP load and its add-back per quarter, first write wins.

    ``base`` is the learned series before the flexible add-back; never raises.
    """
    try:
        if series.step_minutes != 15 or len(base.p50) != len(series.p50):
            return
        state = _alignment_for_basis(coord, basis)
        buffer = state["buffer"]
        changed = False
        for i, (lp, raw) in enumerate(zip(series.p50, base.p50, strict=True)):
            key = (series.start + i * _QUARTER).astimezone(UTC).isoformat()
            if key not in buffer:
                buffer[key] = [float(lp), float(lp) - float(raw)]
                changed = True
        while len(buffer) > ALIGNMENT_BUFFER_CAP:
            del buffer[min(buffer)]
            changed = True
        if changed:
            _persist_alignment(coord, state)
    except Exception as err:
        _LOGGER.debug("EMS load alignment not recorded (%s)", err)


def _reject_day(
    state: dict[str, Any],
    day: date,
    reason: str,
    detail: Mapping[str, int | None] | None = None,
) -> None:
    kept = state.get(REJECTED_DAYS_KEY)
    kept = kept if isinstance(kept, list) else []
    item = {"day": day.isoformat(), "reason": reason, **(detail or {})}
    state[REJECTED_DAYS_KEY] = [*kept, item][-ALIGNMENT_ROWS:]


def _alignment_row(
    coord: Any, state: dict[str, Any], acc: dict[str, Any], tz: tzinfo
) -> dict[str, Any] | None:
    """The row of the closed accumulator day, or None; drops that day's quarters.

    A day without a usable ratio records one reason in ``rejected_days``.
    """
    day = date.fromisoformat(acc["day"])
    buffer = state["buffer"]
    taken = {k: buffer.pop(k) for k in list(buffer) if _local_day(k, tz) <= day}
    mine = {k: v for k, v in taken.items() if _local_day(k, tz) == day}
    shadow_map = state.get(SHADOW_KEY)
    shadow_taken = (
        {k: shadow_map.pop(k) for k in list(shadow_map) if _local_day(k, tz) <= day}
        if isinstance(shadow_map, dict)
        else {}
    )
    full = _full_day_quarters(day, tz)
    quarters = acc.get("quarters")
    tolerant = getattr(coord.config, "tolerate_role_gaps", False) is True
    needed = (
        min_quarters_for_day(full, tolerant=tolerant)
        if isinstance(quarters, dict)
        else full
    )
    planned = len(mine)
    actual_count = (
        sum(1 for k in quarters if _local_day(k, tz) == day)
        if isinstance(quarters, dict)
        else None
    )

    def _detail(overlap: int) -> dict[str, int | None]:
        return {
            "quarters_planned": planned,
            "quarters_actual": actual_count,
            "quarters_overlap": overlap,
            "needed": needed,
            "n_expected": full,
        }

    if not mine:
        _reject_day(state, day, "no_plan", _detail(0))
        return None
    if isinstance(quarters, dict):
        # Same-quarter comparison: a quarter seen on one side only is ignored.
        mine = {k: v for k, v in mine.items() if k in quarters}
        if len(mine) < needed:
            _reject_day(state, day, "no_actual", _detail(len(mine)))
            return None
        actual = sum(float(quarters[k]) for k in mine)
    else:  # accumulator from before the per-quarter map: strict full day
        if len(mine) != full or int(acc["n"]) != full:
            _reject_day(state, day, "no_actual", _detail(len(mine)))
            return None
        actual = float(acc["actual_kwh"])
    lp = sum(v[0] for v in mine.values())
    addback = sum(v[1] for v in mine.values())
    champions = getattr(coord, "_ems_issued_champion", {})
    values = [champions.get(datetime.fromisoformat(k)) for k in mine]
    champion = None if any(v is None for v in values) else sum(values)
    shadow_values = [shadow_taken.get(k) for k in mine]
    shadow = (
        sum(shadow_values)
        if mine and all(isinstance(v, (int, float)) for v in shadow_values)
        else None
    )
    denominator = actual + addback
    if denominator <= 0:
        skipped = state.get(ADDBACK_SKIPPED_KEY) or {}
        immature = any(_local_day(k, tz) == day for k in skipped)
        _reject_day(
            state, day, "immature_addback" if immature else "non_positive_denominator"
        )
    row = {
        "day": day.isoformat(),
        "lp_load_kwh": round(lp, 4),
        "actual_base_kwh": round(actual, 4),
        "bias_pct": round(100 * (lp - actual) / actual, 2) if actual > 0 else None,
        "n_quarters": len(mine),
        "n_expected": full,
        "coverage": round(len(mine) / full, 4),
        "partial": len(mine) < full,
        "basis": state["basis"],
        "addback_kwh": round(addback, 4),
        "champion_kwh": None if champion is None else round(champion, 4),
        "lp_over_actual_plus_addback": (
            round(lp / denominator, 4) if denominator > 0 else None
        ),
        "shadow_base_native_kwh": None if shadow is None else round(shadow, 4),
        "shadow_bias_pct": (
            round(100 * (shadow - actual) / actual, 2)
            if shadow is not None and actual > 0
            else None
        ),
    }
    if isinstance(quarters, dict):
        # Per-quarter [lp_base, actual_base] pairs for the flex shadow metrics.
        row["base_quarters"] = [
            [round(mine[k][0] - mine[k][1], 3), round(float(quarters[k]), 3)]
            for k in sorted(mine)
        ]
        # Local-day quarter index per pair (a gap leaves a gap), for pricing.
        row["base_quarter_idx"] = [
            _local_quarter_index(k, day, tz) for k in sorted(mine)
        ]
        # Split of the base error over quarters whose add-back was skipped
        # (immature bucket) and the others; the skipped map is read-only here.
        skipped = state.get(ADDBACK_SKIPPED_KEY)
        skipped = skipped if isinstance(skipped, dict) else {}
        parts = {
            name: {"lp_base_kwh": 0.0, "actual_base_kwh": 0.0, "n_quarters": 0}
            for name in ("immature", "mature")
        }
        for k, v in mine.items():
            part = parts["immature" if k in skipped else "mature"]
            part["lp_base_kwh"] += v[0] - v[1]
            part["actual_base_kwh"] += float(quarters[k])
            part["n_quarters"] += 1
        row["attribution"] = {
            name: {
                "lp_base_kwh": round(p["lp_base_kwh"], 4),
                "actual_base_kwh": round(p["actual_base_kwh"], 4),
                "n_quarters": p["n_quarters"],
            }
            for name, p in parts.items()
        }
    return row


def _accumulate_alignment(
    coord: Any, result: Any, actual: float, basis: str, tz: tzinfo
) -> None:
    """Add one realised base quarter to its day; a later day closes the earlier one.

    Never raises. Shared by flexible and other roles (called before the flex
    branch of ``teach_load``).
    """
    try:
        state = _alignment_for_basis(coord, basis)
        start = result.start_utc.astimezone(UTC)
        day = result.start_utc.astimezone(tz).date()
        acc = state["acc"]
        if acc is not None and acc.get("last") and start.isoformat() <= acc["last"]:
            return  # a quarter is counted once
        if acc is not None and date.fromisoformat(acc["day"]) > day:
            return
        if acc is not None and date.fromisoformat(acc["day"]) < day:
            row = _alignment_row(coord, state, acc, tz)
            if row is not None:
                state["rows"] = [*state["rows"], row][-ALIGNMENT_ROWS:]
            acc = None
        if acc is None:
            acc = state["acc"] = {
                "day": day.isoformat(),
                "actual_kwh": 0.0,
                "n": 0,
                "last": None,
                "quarters": {},
            }
        elif "quarters" in acc and not isinstance(acc["quarters"], dict):
            # malformed per-quarter map: restart this accumulator only
            acc.update({"actual_kwh": 0.0, "n": 0, "quarters": {}})
        acc["actual_kwh"] = float(acc["actual_kwh"]) + float(actual)
        acc["n"] = int(acc["n"]) + 1
        if isinstance(acc.get("quarters"), dict):  # legacy accumulators stay strict
            acc["quarters"][start.isoformat()] = float(actual)
        acc["last"] = start.isoformat()
        _persist_alignment(coord, state)
    except Exception as err:
        _LOGGER.debug("EMS load alignment not accumulated (%s)", err)


def load_alignment_rows(coord: Any) -> list[dict[str, Any]]:
    """The closed-day rows (newest last) for diagnostics; never raises."""
    try:
        return [dict(r) for r in restore_load_alignment(coord)["rows"]]
    except Exception:
        return []


def load_alignment_rejections(coord: Any) -> list[dict[str, Any]]:
    """The rejected closed days (day, reason; newest last); never raises."""
    try:
        kept = restore_load_alignment(coord).get(REJECTED_DAYS_KEY)
        return [dict(r) for r in kept if isinstance(r, dict)] if kept else []
    except Exception:
        return []


def _open_trend_day(coord: Any) -> date | None:
    """Day of the open trend accumulator, or None."""
    try:
        raw = coord.ems_learned.extra.get(TREND_DAY_KEY)
        return LoadScoreDay.from_dict(raw).day if raw else None
    except Exception:
        return None


def _score_champion_only(
    coord: Any,
    day: date,
    actual: float,
    champion: float,
    *,
    flex: bool = False,
    mature: bool | None = None,
):
    """Trend-only scoring of quarters that had no challenger; never touches the gate.

    With ``flex`` the quarter is stored as ``(actual, champion, NaN)`` in a
    ``split`` day (see ``_score_trend_only``); without it the champion is
    duplicated as before.

    Kept in its own accumulator (``TREND_DAY_KEY``), disjoint from the gate's
    ``SCORE_KEY`` quarters, so a quarter is never counted twice and
    ``advance_gate`` still only sees quarters with both forecasters.
    """
    if flex:
        _score_trend_only(coord, day, actual, champion, math.nan, mature=mature)
        return
    _add_trend_quarter(
        coord, day, actual, champion, champion, split=False, mature=mature
    )


def _score_trend_only(
    coord: Any,
    day: date,
    actual: float,
    champion: float,
    challenger: float,
    mature: bool | None = None,
) -> None:
    """Flex-load quarter into the trend accumulator only (no gate, no bias).

    New days are ``split`` days that keep a NaN challenger for quarters without
    one. A day of today's date found without the marker (written before the
    upgrade, challenger column copied from the champion) is finished as
    champion-only, so no day ever mixes marked and unmarked quarters.
    """
    _add_trend_quarter(
        coord, day, actual, champion, challenger, split=True, mature=mature
    )


def _add_trend_quarter(
    coord: Any,
    day: date,
    actual: float,
    champion: float,
    challenger: float,
    *,
    split: bool,
    mature: bool | None = None,
) -> None:
    learned = coord.ems_learned
    raw = learned.extra.get(TREND_DAY_KEY)
    try:
        acc = LoadScoreDay.from_dict(raw) if raw else None
    except (KeyError, TypeError, ValueError):
        acc = None
    if split and acc is not None and acc.day == day and not acc.split:
        challenger = champion
        split = False
    completed = False
    if acc is None or acc.day != day:
        if acc is not None and acc.day < day:
            completed = True
            try:
                if external_day_skipped(coord, acc.day):
                    recorded = False
                elif acc.split or split:
                    recorded = record_trend_split(
                        error_trend(coord), acc, basis=CHAMPION_BASIS_TAG
                    )
                else:
                    recorded = record_champion_trend(
                        error_trend(coord), acc, basis=CHAMPION_BASIS_TAG
                    )
                if recorded:
                    coord.forecast_error_trend.set_active("load", LOAD_CHAMPION_ID)
                    persist_error_trend(coord)
                # No ``_advance_bias`` here: the bias correction scales the
                # planning load series, and this path only fills the trend.
            except Exception as err:
                _LOGGER.warning(
                    "EMS load error trend failed (%s: %s)", type(err).__name__, err
                )
        acc = LoadScoreDay(day, split=split)
    acc.add(actual, champion, challenger, mature)
    coord.ems_learned = dataclasses.replace(
        learned, extra={**learned.extra, TREND_DAY_KEY: acc.to_dict()}
    )
    if completed:
        persist_learned(coord)


def _score_quarter(
    coord: Any,
    result: Any,
    actual: float,
    tz: tzinfo,
    mature: bool | None = None,
) -> None:
    """Add the quarter to the day accumulator; advance the gate at a day change."""
    start = result.start_utc
    champion = getattr(coord, "_ems_issued_champion", {}).get(start)
    challenger = getattr(coord, "_ems_issued_challenger", {}).get(start)
    if champion is None:
        return
    day = start.astimezone(tz).date()
    if challenger is None:
        _score_champion_only(coord, day, actual, champion, mature=mature)
        return
    learned = coord.ems_learned
    raw = learned.extra.get(SCORE_KEY)
    try:
        acc = LoadScoreDay.from_dict(raw) if raw else None
    except (KeyError, TypeError, ValueError):
        acc = None
    completed = False
    if acc is None or acc.day != day:
        if acc is not None and acc.day < day:
            skip_external = external_day_skipped(coord, acc.day)
            if not skip_external:
                learned = advance_gate(learned, acc)
            completed = True
            try:
                if not skip_external and record_trend(
                    error_trend(coord), acc, basis=CHAMPION_BASIS_TAG
                ):
                    coord.forecast_error_trend.set_active("load", LOAD_CHAMPION_ID)
                    persist_error_trend(coord)
                _advance_bias(coord, acc.day, ("load",))
            except Exception as err:
                _LOGGER.warning(
                    "EMS load error trend failed (%s: %s)", type(err).__name__, err
                )
        acc = LoadScoreDay(day)
    acc.add(actual, champion, challenger, mature)
    coord.ems_learned = dataclasses.replace(
        learned, extra={**learned.extra, SCORE_KEY: acc.to_dict()}
    )
    if completed:
        persist_learned(coord)


def _teach_component_bias(
    coord: Any,
    result: Any,
    actual: float,
    role_kwh: Mapping[str, float | None] | None,
) -> None:
    """Teach the per-component bias; a quarter without components teaches nothing."""
    bias = getattr(coord, "_ems_component_bias", None)
    components = getattr(coord, "_ems_issued_components", {}).get(result.start_utc)
    if bias is None or components is None:
        return
    boiler = (role_kwh or {}).get("boiler")
    tracker = getattr(coord, "legionella_tracker", None)
    if boiler is not None and in_window(
        getattr(tracker, "windows", None), result.start_utc
    ):
        boiler = None  # a legionella run is not normal boiler demand
    bias.record_quarter(actual, components, boiler)
    # In memory only; it is written with the next learned-state save.
    coord.ems_learned = dataclasses.replace(
        coord.ems_learned,
        extra={**coord.ems_learned.extra, COMPONENT_BIAS_KEY: bias.to_dict()},
    )


def restore_component_bias(coord: Any) -> None:
    """Restore the stored component bias; absent or corrupt data stays neutral."""
    coord._ems_component_bias = ComponentBias.from_dict(
        coord.ems_learned.extra.get(COMPONENT_BIAS_KEY)
    )


def _remember_intraday(
    coord: Any, start: datetime, actual: float, issued: float, tz: tzinfo
) -> None:
    """Keep today's realised ``(actual, forecast)`` quarters in memory only.

    The legacy-basis champion (bias-corrected, flex roles not subtracted) is
    preferred over the issued one, so the LP series does not depend on the
    diagnostics basis of ``_ems_issued_champion``. Not persisted: the intraday factors
    are recomputed each plan round.
    """
    store = getattr(coord, "_ems_intraday_load", None)
    if store is None:
        store = coord._ems_intraday_load = {}
    legacy = getattr(coord, "_ems_issued_champion_legacy", None)
    if legacy is None:
        legacy = getattr(coord, "_ems_issued_champion", {})
    forecast = legacy.get(start, issued)
    today = start.astimezone(tz).date()
    for key in [k for k in store if k.astimezone(tz).date() < today]:
        del store[key]
    store[start] = (actual, forecast)


#: Quarters kept for ``load_forecast_metric.since_install`` (7 days).
SINCE_INSTALL_MAX_QUARTERS = 672


#: Runtime store section holding the scored since-install quarters.
SINCE_INSTALL_KEY = "load_since_install"


def restore_since_install(coord: Any) -> dict[datetime, tuple[float, float]]:
    """The since-install ring, restored from the runtime store once; never raises."""
    ring = getattr(coord, "_ems_since_install", None)
    if ring is None:
        ring = coord._ems_since_install = {}
    if getattr(coord, "_ems_since_install_restored", False):
        return ring
    coord._ems_since_install_restored = True
    try:
        store = getattr(coord, "runtime_store", None)
        stored = store.get(SINCE_INSTALL_KEY) if store is not None else None
        rows = stored.get("rows") if isinstance(stored, dict) else None
        if not isinstance(rows, list):
            return ring
        restored: dict[datetime, tuple[float, float]] = {}
        for row in rows:
            try:
                start_iso, champion, actual = row
                if not isinstance(start_iso, str):
                    continue
                start = datetime.fromisoformat(start_iso)
                if start.tzinfo is None:
                    continue
                if any(
                    isinstance(v, bool)
                    or not isinstance(v, (int, float))
                    or not math.isfinite(v)
                    for v in (champion, actual)
                ):
                    continue
                restored[start.astimezone(UTC)] = (float(champion), float(actual))
            except (TypeError, ValueError):
                continue
        for start, pair in restored.items():
            ring.setdefault(start, pair)
        while len(ring) > SINCE_INSTALL_MAX_QUARTERS:
            del ring[min(ring)]
    except Exception as err:
        _LOGGER.debug("since-install restore failed (%s: %s)", type(err).__name__, err)
    return ring


def _persist_since_install(
    coord: Any, ring: dict[datetime, tuple[float, float]]
) -> None:
    store = getattr(coord, "runtime_store", None)
    if store is None:
        return
    try:
        rows = [[s.isoformat(), c, a] for s, (c, a) in sorted(ring.items())]
        store.set_section(SINCE_INSTALL_KEY, {"v": 1, "rows": rows})
    except Exception as err:
        _LOGGER.warning(
            "EMS since-install ring could not be saved (%s: %s)",
            type(err).__name__,
            err,
        )


def _remember_since_install(coord: Any, start: datetime, actual: float) -> None:
    """Keep ``(champion, actual_base)`` per scored quarter; never raises.

    Called ahead of the flex branch of ``teach_load`` so flex and non-flex
    installs both fill it. Quarters before the fixed local start are ignored.
    The ring is persisted in the runtime store; diagnostics only.
    """
    try:
        ring = restore_since_install(coord)
        champion = getattr(coord, "_ems_issued_champion", {}).get(start)
        if champion is None:
            return
        if start < since_install_start(dt_util.get_default_time_zone()):
            return
        ring[start] = (float(champion), float(actual))
        while len(ring) > SINCE_INSTALL_MAX_QUARTERS:
            del ring[min(ring)]
        _persist_since_install(coord, ring)
    except Exception as err:
        _LOGGER.debug(
            "since-install ring update failed (%s: %s)", type(err).__name__, err
        )


def teach_load(
    coord: Any,
    result: Any,
    ev_kwh: float | None,
    ev_expected: bool,
    tz: tzinfo,
    role_kwh: Mapping[str, float | None] | None = None,
) -> None:
    """Teach the EMS-NG load learner one realised quarter; never raises.

    With classified flexible sub-meters the learner trains on base load (the
    roles' energy is taken out); a changed basis first drops the learned bias.
    """
    mature: bool | None = None
    try:
        flex = flex_roles(resolve_device_roles(entry_options(coord)))
        coord.ems_learned = ensure_load_basis(coord.ems_learned, load_basis(flex))
        issued = coord._ems_issued_load.get(result.start_utc)
        if issued is None or result.energy_kwh is None:
            return
        actual = base_quarter_kwh(
            result.energy_kwh, ev_kwh, ev_expected, role_kwh, flex
        )
        if actual is None:
            return
        _remember_intraday(coord, result.start_utc, actual, issued, tz)
        _accumulate_alignment(coord, result, actual, load_basis(flex), tz)
        learner = _load_learner(coord)
        # Decided on the state before this quarter is recorded, so the quarter
        # that makes its bucket mature still counts as immature.
        mature = learner.is_mature(result.start_utc.astimezone(tz))
        learner.record(result.start_utc.astimezone(tz), actual, issued)
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, load=learner.to_state()
        )
        _teach_component_bias(coord, result, actual, role_kwh)
    except Exception as err:
        _LOGGER.warning(
            "EMS load learner update failed (%s: %s)", type(err).__name__, err
        )
        return
    _remember_since_install(coord, result.start_utc, actual)
    try:
        if flex:
            # Base-load champion into the trend only: no gate, no bias.
            start = result.start_utc
            champion = getattr(coord, "_ems_issued_champion", {}).get(start)
            if champion is not None:
                chall = getattr(coord, "_ems_issued_challenger", {}).get(start)
                day = start.astimezone(tz).date()
                before = _open_trend_day(coord)
                if chall is None:
                    _score_champion_only(
                        coord, day, actual, champion, flex=True, mature=mature
                    )
                else:
                    _score_trend_only(
                        coord, day, actual, champion, chall, mature=mature
                    )
                if before is not None and before < day:
                    # The regret split of a day is written after it closes (async
                    # day close): read the day before, like the standard route.
                    _collect_flex_evidence(coord, before - timedelta(days=1))
                    _record_shadow_rows(coord)
            return
        _score_quarter(coord, result, actual, tz, mature)
    except Exception as err:
        _LOGGER.warning("EMS load gate update failed (%s: %s)", type(err).__name__, err)


def _record_pv_trend(coord: Any, closed: list[tuple[Any, list[float], list[float]]]):
    """Score each closed PV day with ``score()`` and record it; never raises."""
    try:
        trend = error_trend(coord)
        recorded = False
        for day, actual, forecast in closed:
            if external_day_skipped(coord, day):
                continue
            point = tuple(forecast)
            series = ForecastSeries(_EPOCH, _EPOCH, 15, point, point, point)
            recorded |= trend.record("pv", PV_CORRECTION_ID, day, score(series, actual))
        if recorded:
            trend.set_active("pv", PV_CORRECTION_ID)
            persist_error_trend(coord)
        if closed:
            _advance_bias(coord, max(day for day, _, _ in closed), ("pv",))
    except Exception as err:
        _LOGGER.warning("EMS PV error trend failed (%s: %s)", type(err).__name__, err)


def teach_pv(coord: Any, result: Any, pv_kwh: float | None, tz: tzinfo) -> None:
    """Teach the EMS-NG PV correction one realised quarter; never raises."""
    try:
        issued = coord._ems_issued_pv.get(result.start_utc)
        if issued is None or pv_kwh is None:
            return
        state, closed = teach_pv_quarter_closed(
            coord.ems_learned.pv, result.start_utc.astimezone(tz), pv_kwh, issued
        )
        coord.ems_learned = dataclasses.replace(coord.ems_learned, pv=state)
        _record_pv_trend(coord, closed)
    except Exception as err:
        _LOGGER.warning(
            "EMS PV correction update failed (%s: %s)", type(err).__name__, err
        )


def record_outdoor(coord: Any, now: datetime, temperature_c: float | None) -> None:
    """Record one outdoor sample; persist only when an hour closed; never raises."""
    try:
        weather = coord.ems_learned.weather
        buf = ObsBuffer.from_state(weather.get("obs"))
        closed_before = buf.hours_closed
        buf.add(now, temperature_c)
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, weather={**weather, "obs": buf.to_state()}
        )
        if buf.hours_closed != closed_before:
            apply_cop_gate(coord)  # persists once
    except Exception as err:
        _LOGGER.warning(
            "EMS outdoor temperature record failed (%s: %s)", type(err).__name__, err
        )


def record_indoor(
    coord: Any, now: datetime, indoor_c: float | None, airco_kw: float | None
) -> None:
    """Record one indoor/airco sample under ``thermal["rc_obs"]``.

    Nothing is stored without an indoor reading and an empty buffer; persists
    only when an hour closed; never raises.
    """
    try:
        thermal = coord.ems_learned.thermal
        raw = thermal.get("rc_obs")
        if indoor_c is None and raw is None:
            return
        buf = IndoorBuffer.from_state(raw)
        closed_before = buf.hours_closed
        buf.add(now, indoor_c, airco_kw)
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, thermal={**thermal, "rc_obs": buf.to_state()}
        )
        if buf.hours_closed != closed_before:
            persist_learned(coord)
    except Exception as err:
        _LOGGER.warning(
            "EMS indoor temperature record failed (%s: %s)", type(err).__name__, err
        )


def teach_weather_errors(coord: Any, tz: tzinfo) -> None:
    """Learn the weather bias and sigma per lead bucket and persist once.

    ``tz`` is the local zone of the daily trigger; pairing itself is in UTC.
    Never raises.
    """
    try:
        weather = coord.ems_learned.weather
        obs = {
            int(hour.timestamp()): value
            for hour, value in ObsBuffer.from_state(weather.get("obs")).hourly()
            if value is not None
        }
        issues = weather.get("issues")
        table = learn_error_table(
            issues if isinstance(issues, list) else [],
            obs,
            dt_util.utcnow().timestamp(),
            weather.get("error_table"),
        )
        coord.ems_learned = dataclasses.replace(
            coord.ems_learned, weather={**weather, "error_table": table}
        )
        persist_learned(coord)
    except Exception as err:
        _LOGGER.warning(
            "EMS weather error learning failed (%s: %s)", type(err).__name__, err
        )


def schedule_weather_learning(coord: Any, now: datetime, tz: tzinfo) -> None:
    """Run the weather learning inline once per local day."""
    today = now.astimezone(tz).date()
    if coord._weather_learn_day == today:
        return
    coord._weather_learn_day = today
    teach_weather_errors(coord, tz)
    store_weather_quality(coord, now, tz)


#: Samples kept per candidate (a bounded in-memory window; never stored).
SOURCE_SERIES_MAX = 240
#: Auto mode switches to the alternative only from this selector confidence.
SOURCE_MIN_CONFIDENCE = 0.3
_FLOW_SOURCES = (
    ("grid", "grid_power_entity", "grid_power_alt_entity", "grid_source_override"),
    ("pv", "pv_power_entity", "pv_power_alt_entity", "pv_source_override"),
)


@dataclass
class SourceSeries:
    """Bounded in-memory samples of the candidates of one flow."""

    stamps: dict[str, deque] = field(default_factory=dict)
    values: dict[str, deque] = field(default_factory=dict)
    residuals: dict[str, deque] = field(default_factory=dict)

    def add(
        self, source: str, stamp: float, value: float | None, residual: float | None
    ) -> None:
        for store, item in (
            (self.stamps, stamp),
            (self.values, value),
            (self.residuals, residual),
        ):
            store.setdefault(source, deque(maxlen=SOURCE_SERIES_MAX)).append(item)

    def candidates(self) -> list[Candidate]:
        return [
            Candidate(
                source,
                tuple(self.stamps[source]),
                tuple(self.values[source]),
                tuple(self.residuals[source]),
            )
            for source in self.stamps
        ]


@dataclass(frozen=True)
class SourceResolution:
    """The measurement source in use for one flow and why."""

    source: str  # "primary" | "alternative"
    entity: str
    confidence: float
    mode: str  # "override" | "auto" | "low_confidence"


def resolve_source(
    override: str,
    choice: SourceChoice,
    primary: str,
    alternative: str,
) -> SourceResolution:
    """Override wins; auto follows the selector only above the confidence bar."""
    if override == SOURCE_OVERRIDE_ALTERNATIVE:
        return SourceResolution(
            SOURCE_OVERRIDE_ALTERNATIVE, alternative, choice.confidence, "override"
        )
    if override == SOURCE_OVERRIDE_PRIMARY:
        return SourceResolution(
            SOURCE_OVERRIDE_PRIMARY, primary, choice.confidence, "override"
        )
    if choice.chosen == SOURCE_OVERRIDE_ALTERNATIVE:
        if choice.confidence >= SOURCE_MIN_CONFIDENCE:
            return SourceResolution(
                SOURCE_OVERRIDE_ALTERNATIVE, alternative, choice.confidence, "auto"
            )
        return SourceResolution(
            SOURCE_OVERRIDE_PRIMARY, primary, choice.confidence, "low_confidence"
        )
    return SourceResolution(SOURCE_OVERRIDE_PRIMARY, primary, choice.confidence, "auto")


def record_source_samples(coord: Any, stamp: float) -> None:
    """Sample both candidates of each flow that has an alternative; never raises.

    The balance residual per candidate comes from evaluating the balance with
    that candidate substituted for the flow. With no alternative configured the
    flow keeps no series and no resolution, so nothing changes.
    """
    try:
        cfg = coord.config
        for flow, primary_key, alt_key, override_key in _FLOW_SOURCES:
            primary = getattr(cfg, primary_key, None)
            alt = getattr(cfg, alt_key, None)
            if not primary or not alt or (flow == "pv" and not cfg.has_pv):
                coord.source_series.pop(flow, None)
                coord.source_resolution.pop(flow, None)
                continue
            series = coord.source_series.setdefault(flow, SourceSeries())
            for source, entity in (("primary", primary), ("alternative", alt)):
                sample = evaluate_balance(
                    coord.read_flows(**{f"{flow}_entity": entity})
                )
                series.add(
                    source,
                    stamp,
                    coord._read_power(entity),
                    None if sample is None else sample.residual_w,
                )
            choice = select_source(series.candidates(), "primary")
            coord.source_resolution[flow] = resolve_source(
                getattr(cfg, override_key, SOURCE_OVERRIDE_AUTO),
                choice,
                primary,
                alt,
            )
    except Exception as err:
        _LOGGER.warning(
            "Measurement-source sampling failed (%s: %s)", type(err).__name__, err
        )
