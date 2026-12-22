"""Classify a new supplier profile against the last confirmed one (pure Python).

No I/O and no Home Assistant import. The result only says whether the terms
are the same or materially different; what to do with it (auto-confirm or ask
again) is decided by the caller.

Materially different means any of: another supplier or contract, another
contract type or resolution, a component kind present in only one profile, a
condition added or removed, a unit switch of a component, a confirmed
component that is unconfirmed or missing in the new profile, or a component
value that jumps by more than ``MAX_RELATIVE_CHANGE`` (or flips sign). Dates,
version and source fields and notes never count.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .registry import Component, Profile
from .update_check import MAX_RELATIVE_CHANGE

SAME_TERMS: Literal["same_terms"] = "same_terms"
MATERIALLY_DIFFERENT: Literal["materially_different"] = "materially_different"

REASON_SUPPLIER_CHANGED = "supplier_changed"
REASON_CONTRACT_CHANGED = "contract_changed"
REASON_CONTRACT_TYPE_CHANGED = "contract_type_changed"
REASON_RESOLUTION_CHANGED = "resolution_changed"
REASON_KIND_ADDED = "kind_added"
REASON_KIND_REMOVED = "kind_removed"
REASON_CONDITION_ADDED = "condition_added"
REASON_CONDITION_REMOVED = "condition_removed"
REASON_CONFIRMATION_LOST = "confirmation_lost"
REASON_VALUE_JUMP = "value_jump"
REASON_UNIT_CHANGED = "unit_changed"


@dataclass(frozen=True, slots=True)
class UpdateClass:
    kind: Literal["same_terms", "materially_different"]
    reasons: tuple[str, ...] = ()

    @property
    def same_terms(self) -> bool:
        return self.kind == SAME_TERMS


def _components(profile: Profile) -> dict[tuple[str, str | None], tuple[float, str]]:
    """(kind, condition) -> (value, unit): a unit switch is not a new kind."""
    return {
        (c.kind, c.condition): (c.value, c.unit)
        for c in profile.components
        if c.value is not None
    }


def _confirmed_keys(profile: Profile) -> set[tuple[str, str | None]]:
    return {(c.kind, c.condition) for c in profile.components if _is_confirmed(c)}


def _is_confirmed(component: Component) -> bool:
    return component.confirmed and component.value is not None


def classify_update(previous_confirmed: Profile, new: Profile) -> UpdateClass:
    """Return same_terms or materially_different (sorted, unique reasons)."""
    reasons: set[str] = set()
    if previous_confirmed.supplier_id != new.supplier_id:
        reasons.add(REASON_SUPPLIER_CHANGED)
    if previous_confirmed.contract_id != new.contract_id:
        reasons.add(REASON_CONTRACT_CHANGED)
    if previous_confirmed.contract_type != new.contract_type:
        reasons.add(REASON_CONTRACT_TYPE_CHANGED)
    if previous_confirmed.resolution != new.resolution:
        reasons.add(REASON_RESOLUTION_CHANGED)

    old = _components(previous_confirmed)
    cur = _components(new)
    for key in old.keys() - cur.keys():
        reasons.add(f"{REASON_KIND_REMOVED}:{key[0]}")
        if key[1] is not None:
            reasons.add(f"{REASON_CONDITION_REMOVED}:{key[0]}")
    for key in cur.keys() - old.keys():
        reasons.add(f"{REASON_KIND_ADDED}:{key[0]}")
        if key[1] is not None:
            reasons.add(f"{REASON_CONDITION_ADDED}:{key[0]}")

    for key in _confirmed_keys(previous_confirmed) - _confirmed_keys(new):
        reasons.add(f"{REASON_CONFIRMATION_LOST}:{key[0]}")

    for key in old.keys() & cur.keys():
        (before, old_unit), (after, new_unit) = old[key], cur[key]
        if old_unit != new_unit:
            # Values in different units are not comparable: report the switch.
            reasons.add(f"{REASON_UNIT_CHANGED}:{key[0]}")
            continue
        if before == after:
            continue
        # A sign flip always exceeds the threshold (relative change > 1).
        if before == 0 or abs(after - before) / abs(before) > MAX_RELATIVE_CHANGE:
            reasons.add(f"{REASON_VALUE_JUMP}:{key[0]}")

    if reasons:
        return UpdateClass(MATERIALLY_DIFFERENT, tuple(sorted(reasons)))
    return UpdateClass(SAME_TERMS)
