"""Shadow evidence for the mode-1 flag: would-be ``pv_only_charge`` rows.

Pure functions and a counter, no I/O. While the flag is closed the live plan has
no ``pv_only_charge`` rows, so a second solve of the same inputs with the intent
forced on shows what the LP would ask for. Nothing here is executed; the result
only feeds ``shadow_evidence_ok``. No profit threshold is used (the euro
comparison is a separate step): a row counts when its would-be command is
possible and safe, not when it is worth it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from .const import (
    CONTROL_MAX_POWER_KW,
    CONTROL_MIN_POWER_KW,
    SHADOW_EVIDENCE_MIN_REFRESHES,
)

_TOL: Final = 1e-6
STEP_H: Final = 0.25

#: Verdicts of one shadow plan (closed set).
VERDICT_NO_ROWS: Final = "no_would_be_rows"
VERDICT_IN_LIMITS: Final = "in_limits"
VERDICT_OUT_OF_LIMITS: Final = "out_of_limits"
VERDICT_FLOOR_UNREADABLE: Final = "floor_unreadable"
VERDICT_NOT_RECOGNISED: Final = "not_recognised"
VERDICT_SKIPPED_GATE_OPEN: Final = "skipped_gate_open"


def floor_kwh(floor_percent: float | None, capacity_kwh: float) -> float | None:
    """The SoC floor in kWh, from ``rounded_write_floor_percent`` combined with the
    read-back discharge cutoff (never the policy ``effective_min_soc_percent``).

    ``None`` when the floor is unknown (for instance an unreadable cutoff).
    """
    if floor_percent is None or capacity_kwh <= 0:
        return None
    return float(floor_percent) / 100.0 * float(capacity_kwh)


def judge_shadow_plan(
    plan: Any,
    *,
    max_charge_kw: float,
    floor_kwh_value: float | None,
    min_command_kw: float = CONTROL_MIN_POWER_KW,
    max_power_kw: float = CONTROL_MAX_POWER_KW,
) -> str:
    """Judge a shadow plan; returns one ``VERDICT_*`` constant.

    A would-be row is a step that charges from PV only (no grid part, no
    discharge, no curtail). Its command is a negative power of ``charge / 0.25 h``
    with the PV switch on. It is in limits when that power lies inside the
    commandable range and the plan's SoC at the end of the step is at or above the
    floor. Any out-of-limit row makes the whole plan out of limits. An unknown
    floor means no evidence, even without rows to judge.
    """
    if floor_kwh_value is None:
        return VERDICT_FLOOR_UNREADABLE
    simultaneous = set(getattr(plan, "simultaneous_steps", ()) or ())
    upper = min(float(max_power_kw), float(max_charge_kw))
    seen = False
    for step in plan.steps:
        charge = max(0.0, float(step.charge_ac_kwh))
        if charge <= _TOL or float(step.grid_charge_kwh) > _TOL:
            continue
        seen = True
        kw = charge / STEP_H
        if (
            step.step in simultaneous
            or float(step.discharge_ac_kwh) > _TOL
            or float(step.curtailed_kwh) > _TOL
            or kw < float(min_command_kw) - _TOL
            or kw > upper + _TOL
            or float(step.soc_kwh) < floor_kwh_value - _TOL
        ):
            return VERDICT_OUT_OF_LIMITS
    return VERDICT_IN_LIMITS if seen else VERDICT_NO_ROWS


@dataclass
class ShadowEvidence:
    """Consecutive refreshes with in-limit would-be rows; saturates at the minimum.

    Rises on an in-limit plan. An out-of-limit plan, an unreadable floor or failed
    recognition resets it. A refresh without would-be rows, or without a fresh
    shadow solve, leaves it unchanged.
    """

    refreshes: int = 0
    last_verdict: str | None = None

    @property
    def ok(self) -> bool:
        return self.refreshes >= SHADOW_EVIDENCE_MIN_REFRESHES

    def observe(self, verdict: str) -> None:
        self.last_verdict = verdict
        if verdict == VERDICT_IN_LIMITS:
            self.refreshes = min(self.refreshes + 1, SHADOW_EVIDENCE_MIN_REFRESHES)
        elif verdict != VERDICT_NO_ROWS:
            self.refreshes = 0

    def note_skipped(self, verdict: str) -> None:
        """Record why no shadow solve ran; the refresh count stays as it is."""
        self.last_verdict = verdict

    def restore(self, refreshes: Any) -> None:
        """Load a persisted count; anything unusable reads as zero."""
        ok = (
            isinstance(refreshes, int)
            and not isinstance(refreshes, bool)
            and 0 <= refreshes <= SHADOW_EVIDENCE_MIN_REFRESHES
        )
        self.refreshes = refreshes if ok else 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "refreshes": self.refreshes,
            "required": SHADOW_EVIDENCE_MIN_REFRESHES,
            "shadow_evidence_ok": self.ok,
            "last_verdict": self.last_verdict,
        }
