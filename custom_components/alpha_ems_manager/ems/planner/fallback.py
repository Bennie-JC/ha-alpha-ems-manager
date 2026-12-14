"""Fallback chain LP -> AlphaESS own mode (pure, no Home Assistant).

``choose`` is a pure decision table; ``FallbackChain`` adds the recovery
hysteresis: after an LP failure, the LP steers again only after
``RECOVERY_CYCLES`` consecutive ok outcomes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from ..execution.steering import Steering, parse_steering
from .loop import PlannerOutcome

RECOVERY_CYCLES = 3

Source = Literal["lp", "alphaess_own"]


class FallbackReason(StrEnum):
    STEERING_OWN = "steering_own"
    LP_OK = "lp_ok"
    LP_RECOVERING = "lp_recovering"
    LP_MISSING = "lp_missing"
    LP_TIMEOUT = "lp_timeout"
    LP_INFEASIBLE = "lp_infeasible"
    LP_ERROR = "lp_error"
    NO_SOLVER = "no_solver"


@dataclass(frozen=True)
class Choice:
    source: Source
    reason: FallbackReason


_FAILURE_REASONS = {
    "timeout": FallbackReason.LP_TIMEOUT,
    "infeasible": FallbackReason.LP_INFEASIBLE,
    "error": FallbackReason.LP_ERROR,
    "no_solver": FallbackReason.NO_SOLVER,
}


def _lp_status(lp: PlannerOutcome | None) -> str | None:
    return getattr(lp, "status", None) if lp is not None else None


def choose(
    steering: Steering | str | None,
    lp: PlannerOutcome | None,
    ok_streak: int,
) -> Choice:
    """Pick the planner that steers this cycle; never raises."""
    mode = parse_steering(steering)
    if mode is Steering.ALPHAESS_OWN:
        return Choice("alphaess_own", FallbackReason.STEERING_OWN)

    status = _lp_status(lp)
    try:
        streak = int(ok_streak)
    except (TypeError, ValueError):
        streak = 0
    if status in ("ok", "idle") and streak >= RECOVERY_CYCLES:
        return Choice("lp", FallbackReason.LP_OK)
    if status in ("ok", "idle"):
        return Choice("alphaess_own", FallbackReason.LP_RECOVERING)
    if lp is None:
        return Choice("alphaess_own", FallbackReason.LP_MISSING)
    # Unknown statuses count as an LP error: the native mode steers.
    return Choice(
        "alphaess_own", _FAILURE_REASONS.get(str(status), FallbackReason.LP_ERROR)
    )


class FallbackChain:
    """Tracks consecutive LP ok outcomes and applies recovery hysteresis."""

    def __init__(self, resumed: bool = True) -> None:
        # ``resumed`` (default): a working LP steers from the first cycle. A
        # cold start without a valid restart marker passes False and starts at
        # zero, so the 3-cycle hysteresis applies.
        self.ok_streak = RECOVERY_CYCLES if resumed else 0
        self._seen_ok = False
        # A solve attempt (ok or a real failure) has been seen since startup.
        # Until then a plan-less round (status None) is neutral for the streak.
        self._solved = False

    def update(
        self,
        steering: Steering | str | None,
        lp: PlannerOutcome | None,
    ) -> Choice:
        status = _lp_status(lp)
        if status == "ok":
            self._seen_ok = True
            self._solved = True
            self.ok_streak = min(self.ok_streak + 1, RECOVERY_CYCLES)
        elif status == "idle":
            # Neutral: no solve happened, keep the streak. Without a prior ok
            # there is nothing to stay neutral about, so treat it as missing.
            if not self._seen_ok:
                lp = None
        elif status is None and not self._solved:
            # No plan yet (inputs not ready) before the first solve attempt:
            # keep a streak restored from a restart marker.
            pass
        else:
            if status is not None:
                self._solved = True
            self.ok_streak = 0
        return choose(steering, lp, self.ok_streak)
