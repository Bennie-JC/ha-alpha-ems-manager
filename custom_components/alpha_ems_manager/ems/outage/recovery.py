"""Staggered recovery of the devices outage management changed.

Pure code with an injected clock: no Home Assistant imports. After the grid has
been stable for ``RECOVERY_STABLE_GRID_SECONDS``, ``plan_recovery`` turns the
register into ordered steps. Safety-critical devices (boiler, compressor) come
first, then the rest, spaced by ``RECOVERY_STAGGER_SECONDS``. A boiler first
goes to ``BOILER_RESTORE_TARGET_C`` (hygiene); a compressor is not restored
before ``changed_at + min off``. Steps carry a ``CandidateAction`` (proposed,
never approved): every restore goes through the gate. A register entry is
removed only after a confirmed restore (``RestoreTracker``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from .const import (
    BOILER_HYGIENE_HOLD_SECONDS,
    BOILER_RESTORE_TARGET_C,
    COMPRESSOR_DEFAULT_MIN_OFF_SECONDS,
    MAX_RESTORE_RETRIES,
    RECOVERY_STABLE_GRID_SECONDS,
    RECOVERY_STAGGER_SECONDS,
)
from .gate import CandidateAction
from .register import KIND_BOILER, KIND_COMPRESSOR, OutageRegister, RegisterEntry

ACTION_RESTORE: Final = "restore"
ACTION_SET_TEMPERATURE: Final = "set_temperature"
REASON_RECOVERY: Final = "outage_recovery"
REASON_BOILER_HYGIENE: Final = "outage_recovery_boiler_hygiene"


@dataclass(frozen=True)
class GridState:
    """Grid observation: ``stable_since`` is None while the grid is not stable."""

    stable_since: float | None


class RecoveryWindow:
    """Tracks the stable-grid observation window; a flicker restarts it."""

    def __init__(self) -> None:
        self._stable_since: float | None = None

    def observe(self, grid_ok: bool, now: float) -> GridState:
        if not grid_ok:
            self._stable_since = None
        elif self._stable_since is None:
            self._stable_since = now
        return GridState(self._stable_since)


@dataclass(frozen=True)
class RecoveryStep:
    """One proposed restore action, due at ``not_before``.

    ``confirms_restore`` is True on the step that ends the device's recovery;
    only its confirmed success removes the register entry.
    """

    device_id: str
    action: CandidateAction
    not_before: float
    confirms_restore: bool


def _is_safety_critical(entry: RegisterEntry) -> bool:
    return entry.device_kind in (KIND_BOILER, KIND_COMPRESSOR)


def _min_off(entry: RegisterEntry) -> int:
    if entry.min_off_seconds is None:
        return COMPRESSOR_DEFAULT_MIN_OFF_SECONDS
    return entry.min_off_seconds


def plan_recovery(
    register: OutageRegister, grid_state: GridState, now: float
) -> list[RecoveryStep]:
    """Return the restore steps now due to be scheduled, ordered by time.

    Empty until the grid has been stable for the full observation window.
    """
    since = grid_state.stable_since
    if since is None or now - since < RECOVERY_STABLE_GRID_SECONDS:
        return []
    entries = sorted(
        register.entries(), key=lambda e: (not _is_safety_critical(e), e.device_id)
    )
    steps: list[RecoveryStep] = []
    for slot, entry in enumerate(entries):
        due = now + slot * RECOVERY_STAGGER_SECONDS
        restore = CandidateAction(
            entry.device_id, ACTION_RESTORE, entry.previous_state, REASON_RECOVERY
        )
        if entry.device_kind == KIND_BOILER:
            hygiene = CandidateAction(
                entry.device_id,
                ACTION_SET_TEMPERATURE,
                BOILER_RESTORE_TARGET_C,
                REASON_BOILER_HYGIENE,
            )
            steps.append(RecoveryStep(entry.device_id, hygiene, due, False))
            due += BOILER_HYGIENE_HOLD_SECONDS
        elif entry.device_kind == KIND_COMPRESSOR:
            due = max(due, entry.changed_at + _min_off(entry))
        steps.append(RecoveryStep(entry.device_id, restore, due, True))
    # Stable sort: ties keep priority order, a boiler's hygiene step stays first.
    steps.sort(key=lambda s: s.not_before)
    return steps


class RestoreOutcome(StrEnum):
    """What a reported step result means for the sequence."""

    NEXT_STEP = "next_step"
    RESTORED = "restored"
    RETRY = "retry"
    GAVE_UP = "gave_up"


class RestoreTracker:
    """Applies step results to the register and counts retries."""

    def __init__(self, register: OutageRegister) -> None:
        self._register = register
        self._failures: dict[str, int] = {}

    def failures(self, device_id: str) -> int:
        return self._failures.get(device_id, 0)

    async def report(self, step: RecoveryStep, ok: bool) -> RestoreOutcome:
        """Record the result of one step.

        A failed step keeps the entry and counts a retry; after
        ``MAX_RESTORE_RETRIES`` retries it is reported as ``GAVE_UP``.
        """
        device_id = step.device_id
        if not ok:
            count = self._failures.get(device_id, 0) + 1
            self._failures[device_id] = count
            if count > MAX_RESTORE_RETRIES:
                return RestoreOutcome.GAVE_UP
            return RestoreOutcome.RETRY
        if not step.confirms_restore:
            return RestoreOutcome.NEXT_STEP
        await self._register.remove(device_id)
        self._failures.pop(device_id, None)
        return RestoreOutcome.RESTORED
