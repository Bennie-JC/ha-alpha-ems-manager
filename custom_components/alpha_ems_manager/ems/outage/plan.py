"""Outage action plan: one proposed action per selected target (pure).

Maps mode x effective priority x allowed actions to a proposed action. The
result is only a proposal: approval happens in the gate. P0 is never acted
on. A target only gets an action from its ``allowed_actions``; when the wanted
action is not allowed, the next milder allowed one is used, or none.
Without a confirmed outage nothing is proposed (observe only).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .const import (
    ACTION_LIMIT,
    ACTION_OFF,
    ACTION_PAUSE,
    OUTAGE_MODE_COMFORT,
    OUTAGE_MODE_NORMAL,
    OUTAGE_MODE_SAVING,
    OUTAGE_MODE_SURVIVAL,
    OUTAGE_MODE_VITAL,
    PRIORITY_P1,
    PRIORITY_P2,
    PRIORITY_P3,
    PRIORITY_P4,
)
from .resolver import ResolvedDevice

# Milder fallbacks per wanted action, strongest first.
_FALLBACK: dict[str, tuple[str, ...]] = {
    ACTION_OFF: (ACTION_OFF, ACTION_PAUSE, ACTION_LIMIT),
    ACTION_PAUSE: (ACTION_PAUSE, ACTION_LIMIT),
    ACTION_LIMIT: (ACTION_LIMIT,),
}

# mode -> priority -> wanted action. P0 never appears; NORMAL acts on nothing.
_TABLE: dict[str, dict[str, str]] = {
    OUTAGE_MODE_NORMAL: {},
    OUTAGE_MODE_COMFORT: {PRIORITY_P4: ACTION_OFF, PRIORITY_P3: ACTION_PAUSE},
    OUTAGE_MODE_SAVING: {
        PRIORITY_P4: ACTION_OFF,
        PRIORITY_P3: ACTION_OFF,
        PRIORITY_P2: ACTION_PAUSE,
    },
    OUTAGE_MODE_SURVIVAL: {
        PRIORITY_P4: ACTION_OFF,
        PRIORITY_P3: ACTION_OFF,
        PRIORITY_P2: ACTION_OFF,
        PRIORITY_P1: ACTION_LIMIT,
    },
    OUTAGE_MODE_VITAL: {
        PRIORITY_P4: ACTION_OFF,
        PRIORITY_P3: ACTION_OFF,
        PRIORITY_P2: ACTION_OFF,
        PRIORITY_P1: ACTION_OFF,
    },
}


class _HasNextCheck(Protocol):
    next_check_at: datetime


@dataclass(frozen=True, slots=True)
class PlannedAction:
    """One proposed, not yet approved, action."""

    target_id: str
    action: str
    reason: str


@dataclass(frozen=True, slots=True)
class Plan:
    """Proposed actions (sorted by target id) and the next decision time."""

    mode: str
    actions: tuple[PlannedAction, ...] = ()
    next_check_at: datetime | None = None


def _pick(wanted: str, allowed: frozenset[str]) -> str | None:
    for action in _FALLBACK[wanted]:
        if action in allowed:
            return action
    return None


def build_plan(
    mode: str,
    targets: Mapping[str, ResolvedDevice | None],
    confirmed: bool,
    ctx: _HasNextCheck | None = None,
) -> Plan:
    """Build the proposed plan for the selected ``targets``.

    ``targets`` maps target id to its resolved policy; ``None`` entries
    (unselected devices) are skipped. ``ctx`` is the mode decision, whose
    ``next_check_at`` the plan carries.
    """
    if mode not in _TABLE:
        raise ValueError(f"unknown outage mode: {mode!r}")
    next_check = ctx.next_check_at if ctx is not None else None
    if not confirmed:
        return Plan(mode, (), next_check)
    rules = _TABLE[mode]
    out: list[PlannedAction] = []
    for target_id in sorted(targets):
        resolved = targets[target_id]
        if resolved is None:
            continue
        wanted = rules.get(resolved.priority)
        if wanted is None:
            continue
        action = _pick(wanted, resolved.allowed_actions)
        if action is None:
            continue
        reason = f"{mode} mode: {resolved.priority} target, {action}"
        if action != wanted:
            reason += f" (milder than {wanted}, which is not allowed)"
        out.append(PlannedAction(target_id, action, reason))
    return Plan(mode, tuple(out), next_check)
