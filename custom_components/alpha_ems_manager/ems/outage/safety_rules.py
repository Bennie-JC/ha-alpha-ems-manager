"""Outage physical safety rules (pure).

Post-processes a :class:`Plan`: a rule beats the mode, so when the plan
violates a rule the rule's action replaces it. Rules, in order: phase-limit
shedding (lowest priority first), frost protection, boiler / fridge / freezer
maximum off time (switched on again), and last the compressor minimum dwell
(a compressor is never toggled within its dwell). Numbers are synthetic and
unconfirmed (see ``const.py``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from .const import (
    ACTION_LIMIT,
    ACTION_OFF,
    ACTION_PAUSE,
    CONF_OUTAGE_PHASE_LIMIT_KW,
    DEFAULTS,
    OUTAGE_PRIORITIES,
    PRIORITY_P0,
    SAFETY_BOILER_MAX_OFF_S,
    SAFETY_COMPRESSOR_MIN_OFF_S,
    SAFETY_COMPRESSOR_MIN_ON_S,
    SAFETY_FREEZER_MAX_OFF_S,
    SAFETY_FRIDGE_MAX_OFF_S,
    SAFETY_FROST_THRESHOLD_C,
)
from .plan import Plan, PlannedAction

ACTION_ON = "on"

KIND_COMPRESSOR = "compressor"
KIND_FRIDGE = "fridge"
KIND_FREEZER = "freezer"
KIND_FROST = "frost_protection"
KIND_BOILER = "boiler"
KIND_OTHER = "other"

_DWELL_KINDS = frozenset({KIND_COMPRESSOR, KIND_FRIDGE, KIND_FREEZER})
_NEVER_SHED = frozenset({KIND_FRIDGE, KIND_FREEZER, KIND_FROST})
_ALL_ACTIONS = frozenset({ACTION_LIMIT, ACTION_PAUSE, ACTION_OFF})


@dataclass(frozen=True, slots=True)
class SafetyLimits:
    """Tunable safety limits (synthetic defaults)."""

    phase_limit_kw: float = float(DEFAULTS[CONF_OUTAGE_PHASE_LIMIT_KW])
    compressor_min_off_s: float = SAFETY_COMPRESSOR_MIN_OFF_S
    compressor_min_on_s: float = SAFETY_COMPRESSOR_MIN_ON_S
    frost_threshold_c: float = SAFETY_FROST_THRESHOLD_C
    boiler_max_off_s: float = SAFETY_BOILER_MAX_OFF_S
    fridge_max_off_s: float = SAFETY_FRIDGE_MAX_OFF_S
    freezer_max_off_s: float = SAFETY_FREEZER_MAX_OFF_S


@dataclass(frozen=True, slots=True)
class DeviceSafetyState:
    """Live state of one device. ``seconds_in_state`` is None when unknown."""

    kind: str = KIND_OTHER
    priority: str = PRIORITY_P0
    is_on: bool = True
    load_kw: float = 0.0
    phase: str | None = None
    seconds_in_state: float | None = None
    allowed_actions: frozenset[str] = _ALL_ACTIONS


@dataclass(frozen=True, slots=True)
class SafetyContext:
    """Live conditions the rules need."""

    devices: Mapping[str, DeviceSafetyState] = field(default_factory=dict)
    outdoor_temp_c: float | None = None


def _max_off(kind: str, limits: SafetyLimits) -> float | None:
    return {
        KIND_BOILER: limits.boiler_max_off_s,
        KIND_FRIDGE: limits.fridge_max_off_s,
        KIND_FREEZER: limits.freezer_max_off_s,
    }.get(kind)


def _in_dwell(state: DeviceSafetyState, limits: SafetyLimits) -> bool:
    """True when toggling this device now would break its minimum dwell."""
    if state.kind not in _DWELL_KINDS:
        return False
    if state.seconds_in_state is None:
        return True  # unknown dwell: do not toggle
    needed = limits.compressor_min_on_s if state.is_on else limits.compressor_min_off_s
    return state.seconds_in_state < needed


def _load_after(
    actions: dict[str, PlannedAction], ctx: SafetyContext
) -> dict[str, float]:
    loads: dict[str, float] = {}
    for tid, st in ctx.devices.items():
        if st.phase is None or not st.is_on:
            continue
        act = actions.get(tid)
        if act is not None and act.action in (ACTION_OFF, ACTION_PAUSE):
            continue
        loads[tid] = max(0.0, st.load_kw)
    return loads


def _shed_phases(
    actions: dict[str, PlannedAction], ctx: SafetyContext, limits: SafetyLimits
) -> None:
    order = {p: i for i, p in enumerate(OUTAGE_PRIORITIES)}
    phases = {st.phase for st in ctx.devices.values() if st.phase is not None}
    for phase in sorted(phases):
        loads = _load_after(actions, ctx)
        members = [t for t in loads if ctx.devices[t].phase == phase]
        total = sum(loads[t] for t in members)
        # Lowest priority (highest number) first, biggest load first.
        candidates = sorted(
            members,
            key=lambda t: (-order.get(ctx.devices[t].priority, 0), -loads[t], t),
        )
        for tid in candidates:
            if total <= limits.phase_limit_kw:
                break
            st = ctx.devices[tid]
            if st.priority == PRIORITY_P0 or st.kind in _NEVER_SHED:
                continue
            if _in_dwell(st, limits):
                continue
            action = next(
                (a for a in (ACTION_OFF, ACTION_PAUSE) if a in st.allowed_actions),
                None,
            )
            if action is None:
                continue
            actions[tid] = PlannedAction(
                tid,
                action,
                f"safety: phase {phase} above {limits.phase_limit_kw} kW, "
                f"shedding {st.priority}",
            )
            total -= loads[tid]


def _force_on(actions: dict[str, PlannedAction], tid: str, reason: str) -> None:
    actions[tid] = PlannedAction(tid, ACTION_ON, reason)


def _protect(
    actions: dict[str, PlannedAction], ctx: SafetyContext, limits: SafetyLimits
) -> None:
    frost = (
        ctx.outdoor_temp_c is not None
        and ctx.outdoor_temp_c <= limits.frost_threshold_c
    )
    for tid, st in ctx.devices.items():
        act = actions.get(tid)
        if st.kind == KIND_FROST and frost:
            if not st.is_on:
                _force_on(actions, tid, "safety: frost risk, heating kept alive")
            elif act is not None and act.action in (
                ACTION_OFF,
                ACTION_PAUSE,
                ACTION_LIMIT,
            ):
                del actions[tid]
            continue
        max_off = _max_off(st.kind, limits)
        if max_off is None:
            continue
        if (
            not st.is_on
            and st.seconds_in_state is not None
            and st.seconds_in_state >= max_off
        ):
            _force_on(
                actions,
                tid,
                f"safety: {st.kind} off for its maximum of {max_off:.0f} s",
            )


def _enforce_dwell(
    actions: dict[str, PlannedAction], ctx: SafetyContext, limits: SafetyLimits
) -> None:
    for tid in list(actions):
        st = ctx.devices.get(tid)
        if st is None or not _in_dwell(st, limits):
            continue
        act = actions[tid].action
        toggles = (st.is_on and act in (ACTION_OFF, ACTION_PAUSE)) or (
            not st.is_on and act == ACTION_ON
        )
        if toggles:
            del actions[tid]


def apply_safety_rules(
    plan: Plan, context: SafetyContext, limits: SafetyLimits | None = None
) -> Plan:
    """Return ``plan`` with every safety rule applied (rules beat the mode)."""
    limits = limits or SafetyLimits()
    actions = {a.target_id: a for a in plan.actions}
    _shed_phases(actions, context, limits)
    _protect(actions, context, limits)
    _enforce_dwell(actions, context, limits)
    return replace(plan, actions=tuple(actions[t] for t in sorted(actions)))
