"""Outage shadow run: detection, budget, mode and plan, stored and never applied.

One refresh listener (see ``ems_runtime.hooks``). On every coordinator cycle it
evaluates the outage detection, the energy budget, the mode choice and the
per-device plan from data that is already available, and keeps the result as a
:class:`ShadowDecision` on ``coord.outage_shadow``. It makes no service call
and writes nothing to a device: the plan is data only. The only store write is
the per-day shadow evidence (dates and counts) in the approval store. Shadow mode
is the default, and this module acts as shadow even when automatic control is
switched on, because no actuator is wired here.

It does nothing, and creates no state, when outage management is not enabled.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..ems.outage.budget import Budget, compute_budget
from ..ems.outage.const import (
    CONF_OUTAGE_AREAS,
    CONF_OUTAGE_AUTOMATIC_CONTROL,
    CONF_OUTAGE_BALANCE_PROFILE,
    CONF_OUTAGE_CONFIRM_SECONDS,
    CONF_OUTAGE_DEVICES,
    CONF_OUTAGE_ENABLED,
    CONF_OUTAGE_SHADOW_MODE,
    CONF_OUTAGE_STALENESS_S,
    CONF_OUTAGE_VOLTAGE_THRESHOLD_V,
    DEFAULTS,
    OUTAGE_MODE_NORMAL,
)
from ..ems.outage.context import DecisionContext, build_context
from ..ems.outage.detection import (
    evaluate_phase_voltages,
    evaluate_work_mode,
)
from ..ems.outage.duration_model import remaining_duration
from ..ems.outage.inputs import read_inputs
from ..ems.outage.modes import select_mode
from ..ems.outage.override import PriorityOverrides
from ..ems.outage.plan import Plan, build_plan
from ..ems.outage.policy_schema import OutagePolicy
from ..ems.outage.publisher import (
    effective_phases,
    effective_work_mode,
    outage_detection_configured,
)
from ..ems.outage.report import ShadowSummary
from ..ems.outage.resolver import resolve_devices
from ..ems.outage.state import OutageState, OutageStateMachine
from ..ems.outage.validation_gate import (
    effective_auto_control,
    required_shadow_days,
    shadow_day_count,
)
from ..ems_store import MAX_SHADOW_DAYS
from .manual_floor import manual_floor_percent

_LOGGER = logging.getLogger(__name__)

#: Options keys read here: entity id per reading key, and expected load (kW)
#: per outage mode. Both are optional; missing data is conservative.
OPT_ENTITY_MAP = "outage_reading_entities"
OPT_MODE_LOADS_KW = "outage_mode_loads_kw"
KEY_WORK_MODE = "inverter_work_mode"
KEY_PHASE_PREFIX = "phase_voltage"


@dataclass(frozen=True, slots=True)
class ShadowDecision:
    """What the outage logic would do now; nothing of it has been applied."""

    at: datetime
    shadow: bool
    state: str
    state_reason: str
    mode: str
    mode_reason: str
    budget: Budget | None
    plan: Plan | None
    applied: bool = False
    #: Effective automatic control after the validation gate.
    auto_control: bool = False


@dataclass
class OutageShadow:
    """Holder of the shadow state kept between cycles."""

    machine: OutageStateMachine
    mode: str = OUTAGE_MODE_NORMAL
    mode_since: datetime | None = None
    started_at: datetime | None = None
    decision: ShadowDecision | None = None
    summary: ShadowSummary = field(default_factory=ShadowSummary)


def shadow_export_present(shadow: Any) -> bool:
    """True when the shadow run has observed at least one cycle to export."""
    summary = getattr(shadow, "summary", None)
    return int(getattr(summary, "cycles", 0) or 0) > 0


def _options(coord: Any) -> Mapping[str, Any]:
    entry = getattr(coord, "entry", None)
    options = getattr(entry, "options", None)
    return options if isinstance(options, Mapping) else {}


def _tri_states(
    readings: Mapping[str, Any], threshold: float, max_age: float
) -> dict[str, Any]:
    phases = {k: v for k, v in readings.items() if k.startswith(KEY_PHASE_PREFIX)}
    out: dict[str, Any] = {}
    if phases:
        out["phase_voltages"] = evaluate_phase_voltages(phases, threshold, max_age)
    if KEY_WORK_MODE in readings:
        out["work_mode"] = evaluate_work_mode(
            readings[KEY_WORK_MODE], max_age_s=max_age
        )
    return out


def _derived_entity_map(options: Mapping[str, Any]) -> dict[str, str]:
    """Reading key -> entity id from the configured detection sources."""
    out: dict[str, str] = {}
    for key, entity in effective_phases(options).items():
        suffix = key.removeprefix("phase_")
        out[f"{KEY_PHASE_PREFIX}_{suffix}"] = entity
    work_mode, _scope = effective_work_mode(options)
    if work_mode:
        out[KEY_WORK_MODE] = work_mode
    return out


def _house_load_w(coord: Any) -> float | None:
    reader = getattr(coord, "_read_house_load_w", None)
    return reader() if callable(reader) else None


def evaluate(coord: Any, now: datetime, shadow: OutageShadow) -> ShadowDecision:
    """Compute one shadow decision from the coordinator's current data."""
    options = _options(coord)
    cfg = {**DEFAULTS, **options}
    # A stored True with a closed validation gate counts as off.
    approval = getattr(coord, "outage_approval", None)
    cfg[CONF_OUTAGE_AUTOMATIC_CONTROL] = effective_auto_control(
        cfg[CONF_OUTAGE_AUTOMATIC_CONTROL],
        shadow_export_present=shadow_export_present(shadow),
        simulation_approved=isinstance(approval, Mapping)
        and approval.get("simulation_approved") is True,
        shadow_forced=isinstance(approval, Mapping)
        and approval.get("shadow_forced") is True,
        shadow_days=shadow_day_count(approval),
        required_days=required_shadow_days(options),
    )
    states = getattr(getattr(coord, "hass", None), "states", None)
    entity_map = options.get(OPT_ENTITY_MAP) or _derived_entity_map(options)
    stored: dict[str, Any] = {}
    if states is not None and isinstance(entity_map, Mapping):
        stored = {e: s for e in entity_map.values() if (s := states.get(e)) is not None}
    staleness = float(cfg[CONF_OUTAGE_STALENESS_S])
    readings = (
        read_inputs(stored, entity_map, now, staleness)
        if isinstance(entity_map, Mapping)
        else {}
    )
    tri = _tri_states(readings, float(cfg[CONF_OUTAGE_VOLTAGE_THRESHOLD_V]), staleness)
    shadow.machine.confirm_s = float(cfg[CONF_OUTAGE_CONFIRM_SECONDS])
    state = shadow.machine.update(now.timestamp(), tri)
    confirmed = state is OutageState.CONFIRMED
    if confirmed and shadow.started_at is None:
        shadow.started_at = now
    if not confirmed and state is OutageState.NORMAL:
        shadow.started_at = None
        shadow.mode = OUTAGE_MODE_NORMAL
        shadow.mode_since = None

    soc = coord._read_soc_percent()
    config = coord.config
    capacity = float(getattr(config, "battery_capacity_kwh", 0.0) or 0.0)
    floor = manual_floor_percent(coord) / 100.0
    budget = compute_budget(
        (soc or 0.0) / 100.0,
        capacity,
        floor,
        1.0,
        float(cfg.get("outage_solar_credit", 0.0) or 0.0),
        load_w=_house_load_w(coord),
    )
    mode_reason = "no outage confirmed"
    plan: Plan | None = None
    if confirmed:
        elapsed = (now - shadow.started_at).total_seconds() / 3600.0
        duration = remaining_duration(elapsed)
        context: DecisionContext = build_context(readings, now)
        loads = options.get(OPT_MODE_LOADS_KW)
        decision = select_mode(
            budget=budget,
            duration=duration,
            loads_kw=loads if isinstance(loads, Mapping) else {},
            context=context,
            balance_profile=str(cfg[CONF_OUTAGE_BALANCE_PROFILE]),
            current_mode=shadow.mode,
            minutes_in_mode=(
                0.0
                if shadow.mode_since is None
                else (now - shadow.mode_since).total_seconds() / 60.0
            ),
            now=now,
        )
        if decision.mode != shadow.mode:
            shadow.mode_since = now
        shadow.mode = decision.mode
        mode_reason = decision.reason
        policy = getattr(coord, "outage_policy", None)
        devices = list(options.get(CONF_OUTAGE_DEVICES) or ())
        targets: Mapping[str, Any] = (
            resolve_devices(
                policy,
                dict.fromkeys(devices),
                options.get(CONF_OUTAGE_AREAS) or (),
                devices,
            )
            if isinstance(policy, OutagePolicy)
            else {}
        )
        overrides = getattr(coord, "outage_priority_overrides", None)
        if isinstance(overrides, PriorityOverrides):
            targets = overrides.apply(dict(targets), time.monotonic())
        plan = build_plan(decision.mode, targets, True, decision)
    return ShadowDecision(
        at=now,
        shadow=bool(cfg[CONF_OUTAGE_SHADOW_MODE]),
        state=state.value,
        state_reason=shadow.machine.reason,
        mode=shadow.mode,
        mode_reason=mode_reason,
        budget=budget,
        plan=plan,
        auto_control=bool(cfg[CONF_OUTAGE_AUTOMATIC_CONTROL]),
    )


def run_outage_shadow(coord: Any, view: Any = None) -> None:
    """Refresh listener: store this cycle's shadow decision; never act.

    A failure is logged and leaves the previous decision in place.
    """
    options = _options(coord)
    enabled = options.get(CONF_OUTAGE_ENABLED)
    if enabled is None:
        # Not set by the owner: run when a detection source is configured.
        enabled = outage_detection_configured(options)
    if not enabled:
        return
    try:
        shadow = getattr(coord, "outage_shadow", None)
        if shadow is None:
            shadow = OutageShadow(OutageStateMachine())
            coord.outage_shadow = shadow
        from homeassistant.util import dt as dt_util

        shadow.decision = evaluate(coord, dt_util.utcnow(), shadow)
        hits_before = sum(shadow.summary.safety_hits.values())
        shadow.summary.observe(shadow.decision)
        _record_evidence(
            coord,
            shadow.decision.at,
            sum(shadow.summary.safety_hits.values()) - hits_before,
        )
    except Exception:
        if getattr(coord, "_outage_shadow_failed_logged", False):
            _LOGGER.debug("outage shadow run failed", exc_info=True)
        else:
            coord._outage_shadow_failed_logged = True
            _LOGGER.warning("outage shadow run failed", exc_info=True)


#: Persist at most every this many cycles unless the day or the hits changed.
EVIDENCE_SAVE_EVERY_CYCLES = 20


def _record_evidence(coord: Any, at: datetime, new_hits: int) -> None:
    """Fold this cycle into the evidence kept on ``coord.outage_approval``.

    Aggregates only (dates and counts). The in-memory copy updates every cycle,
    so the gate sees the day at once; the store write is scheduled when a new day
    or a safety hit appears, else every ``EVIDENCE_SAVE_EVERY_CYCLES`` cycles.
    """
    from homeassistant.util import dt as dt_util

    approval = getattr(coord, "outage_approval", None)
    if not isinstance(approval, dict):
        return
    day = dt_util.as_local(at).date().isoformat()
    days = list(approval.get("shadow_days") or ())
    new_day = day not in days
    if new_day:
        days = sorted({*days, day})[-MAX_SHADOW_DAYS:]
    approval["shadow_days"] = days
    approval["shadow_cycles_total"] = int(approval.get("shadow_cycles_total") or 0) + 1
    approval["shadow_safety_hits"] = int(approval.get("shadow_safety_hits") or 0) + max(
        new_hits, 0
    )
    pending = int(getattr(coord, "_outage_evidence_unsaved", 0)) + 1
    coord._outage_evidence_unsaved = pending
    store = getattr(coord, "outage_approval_store", None)
    if store is None or not (
        new_day or new_hits > 0 or pending >= EVIDENCE_SAVE_EVERY_CYCLES
    ):
        return
    coord._outage_evidence_unsaved = 0
    coord.hass.async_create_task(async_save_evidence(store, approval))


async def async_save_evidence(store: Any, approval: Mapping[str, Any]) -> None:
    """Write the shadow evidence keys only (the owner's approval is untouched)."""
    try:
        await store.async_save(
            {
                "shadow_days": list(approval.get("shadow_days") or ()),
                "shadow_cycles_total": int(approval.get("shadow_cycles_total") or 0),
                "shadow_safety_hits": int(approval.get("shadow_safety_hits") or 0),
            }
        )
    except Exception:
        _LOGGER.debug("outage shadow evidence not persisted", exc_info=True)


__all__ = ["OutageShadow", "ShadowDecision", "run_outage_shadow"]
