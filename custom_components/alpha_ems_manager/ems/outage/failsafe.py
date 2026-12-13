"""Failsafe latch for outage automatic control.

Pure code: no Home Assistant imports and no I/O. A module fault (an exception,
repeated actuation failure or inconsistent state) latches shadow mode. The
latch is never cleared here: only the owner's re-enable path clears it, through
the runtime adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

REASON_EXCEPTION = "exception"
REASON_ACTUATION_FAILURE = "actuation_failure"
REASON_INCONSISTENT_STATE = "inconsistent_state"

# Consecutive actuation failures that count as "repeated".
ACTUATION_FAILURE_LIMIT = 3


@dataclass(frozen=True)
class FailsafeState:
    """The latched shadow flag, the failure counter and the last trip reason."""

    shadow_forced: bool = False
    failures: int = 0
    reason: str | None = None

    def trip(self, reason: str) -> tuple[FailsafeState, str]:
        """Return the latched state and ``reason``; nothing is persisted here."""
        return replace(self, shadow_forced=True, reason=self.reason or reason), reason

    def record_actuation_failure(self) -> tuple[FailsafeState, str | None]:
        """Count one failure; trip once the limit is reached.

        Returns the new state and the trip reason (``None`` when not tripped).
        """
        counted = replace(self, failures=self.failures + 1)
        if counted.failures >= ACTUATION_FAILURE_LIMIT:
            state, reason = counted.trip(REASON_ACTUATION_FAILURE)
            return state, reason
        return counted, None

    def record_actuation_success(self) -> FailsafeState:
        """Reset the failure counter; never touches the latch."""
        return replace(self, failures=0)
