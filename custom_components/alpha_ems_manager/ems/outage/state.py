"""Confirmed-outage state machine with hysteresis.

Pure code with an injected clock: callers pass ``now`` (seconds, monotonic) to
``update``. An outage is confirmed only when at least two independent sources
are BAD continuously for ``confirm_s``. UNKNOWN never counts as BAD, so a
missing sensor or an internet outage never becomes an outage. Recovery is
declared only after a stable-grid window, longer after a flicker.

Why ``DEFAULT_CONFIRM_S`` is 30 s: a dip shorter than the window (a brief
sag or a reading glitch) resets ``_bad_since`` and falls back to NORMAL, so it
is never an outage; 30 s is also the default of the ``outage_confirm_seconds``
option, the single tunable value. A single fed source (phase voltage alone)
confirms on its own, after the same window.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from .detection import SourceState, SourceVerdict

DEFAULT_CONFIRM_S: float = 30.0
DEFAULT_RECOVERY_WINDOW_S: float = 600.0
DEFAULT_FLICKER_WINDOW_S: float = 1800.0
DEFAULT_PHASE_COUNT: int = 3
MIN_KNOWN_SOURCES: int = 2


class OutageState(StrEnum):
    """State of the outage machine."""

    NORMAL = "normal"
    SUSPECTED = "suspected"
    PARTIAL = "partial"
    CONFIRMED = "confirmed"
    RECOVERING = "recovering"
    FLICKERING = "flickering"


class OutageStateMachine:
    """Track the outage state from per-source tri-states."""

    def __init__(
        self,
        confirm_s: float = DEFAULT_CONFIRM_S,
        recovery_window_s: float = DEFAULT_RECOVERY_WINDOW_S,
        flicker_window_s: float = DEFAULT_FLICKER_WINDOW_S,
        phase_count: int = DEFAULT_PHASE_COUNT,
    ) -> None:
        self.confirm_s = confirm_s
        self.recovery_window_s = recovery_window_s
        self.flicker_window_s = flicker_window_s
        self.phase_count = phase_count
        self.state = OutageState.NORMAL
        self.since: float | None = None
        self.reason = "no data"
        self.sources: dict[str, SourceState] = {}
        self._bad_since: float | None = None
        self._stable_since: float | None = None
        self._flickered = False

    def _set(self, state: OutageState, now: float, reason: str) -> None:
        if state is not self.state:
            self.state = state
            self.since = now
        self.reason = reason

    def update(
        self, now: float, tri_states: Mapping[str, SourceState | SourceVerdict]
    ) -> OutageState:
        """Feed the latest source verdicts and return the new state."""
        sources: dict[str, SourceState] = {}
        partial = False
        for name, item in tri_states.items():
            if isinstance(item, SourceVerdict):
                sources[name] = item.state
                if (
                    item.state is SourceState.BAD
                    and 0 < len(item.bad_phases) < self.phase_count
                ):
                    partial = True
            else:
                sources[name] = SourceState(item)
        self.sources = sources
        if self.since is None:
            self.since = now

        bad = sorted(n for n, s in sources.items() if s is SourceState.BAD)
        good = sum(1 for s in sources.values() if s is SourceState.GOOD)
        # Two agreeing sources are needed, but a single fed source (for example
        # phase voltage alone) can stand on its own: it cannot be corroborated.
        needed = min(MIN_KNOWN_SOURCES, max(1, len(sources)))
        confirmable = len(bad) >= needed
        looks_good = not bad and good >= needed

        if confirmable:
            if self._bad_since is None:
                self._bad_since = now
        else:
            self._bad_since = None

        if self.state in (
            OutageState.NORMAL,
            OutageState.SUSPECTED,
            OutageState.PARTIAL,
        ):
            self._pre_confirm(now, bad, partial)
        elif self.state is OutageState.CONFIRMED:
            if looks_good:
                self._stable_since = now
                self._set(OutageState.RECOVERING, now, "grid looks good again")
        elif self.state is OutageState.RECOVERING:
            self._recovering(now, bad, looks_good)
        elif looks_good:  # FLICKERING
            self._stable_since = now
            self._set(OutageState.RECOVERING, now, "grid good after flicker")
        return self.state

    def _pre_confirm(self, now: float, bad: list[str], partial: bool) -> None:
        if not bad:
            self._flickered = False
            self._set(OutageState.NORMAL, now, "no source is bad")
            return
        if self._bad_since is not None and now - self._bad_since >= self.confirm_s:
            self._set(OutageState.CONFIRMED, now, "bad: " + ",".join(bad))
        elif partial:
            self._set(OutageState.PARTIAL, now, "some phases bad: " + ",".join(bad))
        else:
            self._set(OutageState.SUSPECTED, now, "bad: " + ",".join(bad))

    def _recovering(self, now: float, bad: list[str], looks_good: bool) -> None:
        if bad:
            self._flickered = True
            self._stable_since = None
            self._set(
                OutageState.FLICKERING, now, "grid dropped again: " + ",".join(bad)
            )
            return
        if not looks_good:
            self._stable_since = None  # not confirmed good: restart the window
            return
        if self._stable_since is None:
            self._stable_since = now
        window = self.flicker_window_s if self._flickered else self.recovery_window_s
        if now - self._stable_since >= window:
            self._flickered = False
            self._set(OutageState.NORMAL, now, "grid stable")
