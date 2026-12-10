"""Pure model of who owns the battery (no Home Assistant, no clock access).

States: ``automatic`` (the planner), ``manual`` (a user takeover with an expiry),
``external`` (another writer is active, e.g. a schedule automation) and
``returning`` (handing back to the planner until ``complete_return`` is called).
Every method takes an explicit ``now`` in seconds (monotonic or any consistent
timeline).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .const import (
    BATTERY_OWNER_AUTOMATIC,
    BATTERY_OWNER_CLEAR_READINGS,
    BATTERY_OWNER_CLEAR_SECONDS,
    BATTERY_OWNER_EXTERNAL,
    BATTERY_OWNER_MANUAL,
    BATTERY_OWNER_MAX_TAKEOVER_SECONDS,
    BATTERY_OWNER_MIN_TAKEOVER_SECONDS,
    BATTERY_OWNER_RETURNING,
)


@dataclass
class BatteryOwner:
    """Owner state machine with debounce on source loss and a manual timeout."""

    state: str = BATTERY_OWNER_AUTOMATIC
    sources: frozenset[str] = field(default_factory=frozenset)
    manual_until: float | None = None
    clear_readings: int = 0
    clear_since: float | None = None

    def observe(self, now: float, sources: frozenset[str] | set[str]) -> str:
        """Feed one reading of the currently active external sources."""
        self.sources = frozenset(sources)
        self._expire_manual(now)
        if self.state == BATTERY_OWNER_MANUAL:
            return self.state
        if self.sources:
            self._reset_clear()
            if self.state in (BATTERY_OWNER_AUTOMATIC, BATTERY_OWNER_RETURNING):
                self.state = BATTERY_OWNER_EXTERNAL
        elif self.state == BATTERY_OWNER_EXTERNAL:
            if self.clear_since is None:
                self.clear_since = now
            self.clear_readings += 1
            if (
                self.clear_readings >= BATTERY_OWNER_CLEAR_READINGS
                and now - self.clear_since >= BATTERY_OWNER_CLEAR_SECONDS
            ):
                self.state = BATTERY_OWNER_RETURNING
                self._reset_clear()
        return self.state

    def start_manual(self, now: float, duration: float) -> str:
        """Take over manually; the duration is clamped to the allowed bounds."""
        duration = min(
            max(float(duration), BATTERY_OWNER_MIN_TAKEOVER_SECONDS),
            BATTERY_OWNER_MAX_TAKEOVER_SECONDS,
        )
        self.state = BATTERY_OWNER_MANUAL
        self.manual_until = now + duration
        self._reset_clear()
        return self.state

    def release_manual(self, now: float) -> str:
        """End a manual takeover early."""
        if self.state == BATTERY_OWNER_MANUAL:
            self.manual_until = None
            self._leave_manual()
        return self.state

    def tick(self, now: float) -> str:
        """Advance time without a new reading (expires ``manual``)."""
        self._expire_manual(now)
        return self.state

    def complete_return(self) -> str:
        """Finish handing back: ``returning`` becomes ``automatic``."""
        if self.state == BATTERY_OWNER_RETURNING:
            self.state = BATTERY_OWNER_AUTOMATIC
        return self.state

    def _expire_manual(self, now: float) -> None:
        if (
            self.state == BATTERY_OWNER_MANUAL
            and self.manual_until is not None
            and now >= self.manual_until
        ):
            self.manual_until = None
            self._leave_manual()

    def _leave_manual(self) -> None:
        self._reset_clear()
        self.state = BATTERY_OWNER_EXTERNAL if self.sources else BATTERY_OWNER_RETURNING

    def _reset_clear(self) -> None:
        self.clear_readings = 0
        self.clear_since = None
