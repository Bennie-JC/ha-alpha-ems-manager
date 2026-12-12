"""Outage policy schema: per area/device priority and allowed actions.

Pure data model with validation. A device entry overrides its area, targets
that are not listed are never controlled, and P0 can never be switched off.
An empty ``allowed_actions`` set means "never act on this target"; it is
required for ``essential_control`` targets.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from .const import (
    ACTION_OFF,
    BALANCE_INTELLIGENT,
    CONF_OUTAGE_BALANCE_PROFILE,
    DEFAULTS,
    OUTAGE_ACTIONS,
    OUTAGE_BALANCE_PROFILES,
    OUTAGE_PRIORITIES,
    PRIORITY_P0,
)

KIND_AREA: Final = "area"
KIND_DEVICE: Final = "device"
KIND_ENTITY: Final = "entity"
TARGET_KINDS: Final = (KIND_AREA, KIND_DEVICE, KIND_ENTITY)

KEY_TARGETS: Final = "targets"
KEY_BALANCE_PROFILE: Final = "balance_profile"
KEY_TARGET_ID: Final = "target_id"
KEY_KIND: Final = "kind"
KEY_PRIORITY: Final = "priority"
KEY_ALLOWED_ACTIONS: Final = "allowed_actions"
KEY_ESSENTIAL_CONTROL: Final = "essential_control"


class PolicyError(ValueError):
    """Raised with a human-readable reason when a policy is invalid."""


@dataclass(frozen=True)
class TargetPolicy:
    """Policy for one area, device or entity."""

    target_id: str
    kind: str
    priority: str
    allowed_actions: frozenset[str] = field(default_factory=frozenset)
    essential_control: bool = False


@dataclass(frozen=True)
class OutagePolicy:
    """The complete outage policy."""

    targets: tuple[TargetPolicy, ...] = ()
    balance_profile: str = BALANCE_INTELLIGENT


def _validate_target(raw: Any, index: int) -> TargetPolicy:
    if not isinstance(raw, Mapping):
        raise PolicyError(f"target #{index}: must be a mapping")
    target_id = raw.get(KEY_TARGET_ID)
    if not isinstance(target_id, str) or not target_id.strip():
        raise PolicyError(f"target #{index}: target_id must be a non-empty string")
    where = f"target {target_id!r}"
    kind = raw.get(KEY_KIND)
    if kind not in TARGET_KINDS:
        raise PolicyError(f"{where}: unknown kind {kind!r}")
    priority = raw.get(KEY_PRIORITY)
    if not isinstance(priority, str) or priority not in OUTAGE_PRIORITIES:
        raise PolicyError(f"{where}: unknown priority {priority!r}")
    raw_actions = raw.get(KEY_ALLOWED_ACTIONS, ())
    if isinstance(raw_actions, (str, bytes)) or not isinstance(
        raw_actions, (list, tuple, set, frozenset)
    ):
        raise PolicyError(f"{where}: allowed_actions must be a list of actions")
    for action in raw_actions:
        if not isinstance(action, str) or action not in OUTAGE_ACTIONS:
            raise PolicyError(f"{where}: unknown action {action!r}")
    actions = frozenset(raw_actions)
    essential = raw.get(KEY_ESSENTIAL_CONTROL, False)
    if not isinstance(essential, bool):
        raise PolicyError(f"{where}: essential_control must be a boolean")
    if priority == PRIORITY_P0 and ACTION_OFF in actions:
        raise PolicyError(f"{where}: P0 can never be switched off")
    if essential and actions:
        raise PolicyError(
            f"{where}: essential control must have an empty allowed_actions set"
        )
    return TargetPolicy(target_id, kind, priority, actions, essential)


def validate_policy(raw: Any) -> OutagePolicy:
    """Validate a raw mapping and return an OutagePolicy, or raise PolicyError."""
    if not isinstance(raw, Mapping):
        raise PolicyError("policy must be a mapping")
    raw_targets = raw.get(KEY_TARGETS, ())
    if isinstance(raw_targets, (str, bytes, Mapping)) or not isinstance(
        raw_targets, (list, tuple)
    ):
        raise PolicyError("targets must be a list")
    targets = tuple(_validate_target(t, i) for i, t in enumerate(raw_targets))
    seen: set[tuple[str, str]] = set()
    for target in targets:
        key = (target.kind, target.target_id)
        if key in seen:
            raise PolicyError(f"duplicate target {target.target_id!r} ({target.kind})")
        seen.add(key)
    profile = raw.get(KEY_BALANCE_PROFILE, DEFAULTS.get(CONF_OUTAGE_BALANCE_PROFILE))
    if profile not in OUTAGE_BALANCE_PROFILES:
        raise PolicyError(f"unknown balance profile {profile!r}")
    return OutagePolicy(targets=targets, balance_profile=profile)


def from_dict(raw: Any) -> OutagePolicy:
    """Load a stored policy; unknown keys are ignored."""
    return validate_policy(raw)


def to_dict(policy: OutagePolicy) -> dict[str, Any]:
    """Serialise a policy to plain JSON-friendly data."""
    return {
        KEY_BALANCE_PROFILE: policy.balance_profile,
        KEY_TARGETS: [
            {
                KEY_TARGET_ID: t.target_id,
                KEY_KIND: t.kind,
                KEY_PRIORITY: t.priority,
                KEY_ALLOWED_ACTIONS: sorted(t.allowed_actions),
                KEY_ESSENTIAL_CONTROL: t.essential_control,
            }
            for t in policy.targets
        ],
    }
