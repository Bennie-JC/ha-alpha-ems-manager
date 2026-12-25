"""Pure translation of the planned EV power into a charger limit intent.

Data only: nothing here sends a command, names a service or an entity. A caller
in the execution layer decides whether and how to write the intent.

Units: power kW (intent limit in W and A), time as aware datetimes, minutes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

#: Synthetic defaults; real values come from the caller's configuration.
DEFAULT_STEP_MINUTES = 15.0
DEFAULT_MIN_DWELL_MINUTES = 5.0
DEFAULT_HYSTERESIS_KW = 0.1
DEFAULT_VOLTS = 230.0
DEFAULT_PHASES = 3

#: Hard charger limits: an intent never exceeds them, whatever the input.
MAX_CHARGER_A = 16.0
MIN_CHARGER_A = 6.0
MAX_CHARGER_KW = 11.0


@dataclass(frozen=True, slots=True)
class EvIntent:
    """What the charger limit should be from ``since`` on."""

    on: bool
    limit_w: float
    limit_a: float
    since: datetime

    @property
    def hold(self) -> bool:
        """Explicit hold state: the charger waits at 0 A."""
        return not self.on


def _make(kw: float, now: datetime, volts: float, phases: int) -> EvIntent:
    if kw <= 0.0:
        return EvIntent(False, 0.0, 0.0, now)
    kw = min(kw, MAX_CHARGER_KW, MAX_CHARGER_A * volts * phases / 1000.0)
    watts = kw * 1000.0
    return EvIntent(True, watts, watts / (volts * phases), now)


def ev_intent(
    planned_kw: float,
    previous: EvIntent | None,
    *,
    now: datetime,
    min_kw: float,
    max_kw: float,
    step_minutes: float = DEFAULT_STEP_MINUTES,
    min_dwell_minutes: float | None = None,
    hysteresis_kw: float = DEFAULT_HYSTERESIS_KW,
    volts: float = DEFAULT_VOLTS,
    phases: int = DEFAULT_PHASES,
) -> EvIntent:
    """Return the intent for the current quarter.

    A plan below ``min_kw`` is off (never rounded up: no extra energy is bought);
    a plan above ``max_kw`` is clamped to it. A change of the previous intent is
    held back until ``min_dwell_minutes`` (default: one step) have passed, and a
    limit change smaller than ``hysteresis_kw`` keeps the previous intent.
    """
    if min_kw <= 0.0 or max_kw < min_kw:
        raise ValueError("charger limits need 0 < min_kw <= max_kw")
    dwell = step_minutes if min_dwell_minutes is None else min_dwell_minutes
    if not math.isfinite(planned_kw) or planned_kw < min_kw:
        target = 0.0
    else:
        target = min(planned_kw, max_kw, MAX_CHARGER_KW)

    if previous is None:
        return _make(target, now, volts, phases)

    prev_kw = previous.limit_w / 1000.0 if previous.on else 0.0
    if (target > 0.0) == previous.on and abs(target - prev_kw) < max(
        hysteresis_kw, 1e-9
    ):
        return previous
    if target == prev_kw:
        return previous
    if now - previous.since < timedelta(minutes=dwell):
        return previous
    return _make(target, now, volts, phases)
