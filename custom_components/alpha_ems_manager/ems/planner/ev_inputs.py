"""Planner inputs for the EV: options and charger state to an ``EvCharger``.

Pure standard-library code (no Home Assistant). The function never raises on
missing or unknown input: an unknown charger state means "no EV load", which is
not the same as a zero reading, and is reported through ``reason``.

``reason`` is one of ``disabled``, ``state_unknown``, ``not_connected``,
``capped`` or ``None``. ``capped`` still returns a spec: the model caps the
required energy at the reachable energy itself.

The car's state of charge is not available to the integration, so the required
energy is a user-supplied option.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any

from ..assets.ev import EvCharger

REASON_DISABLED = "disabled"
REASON_STATE_UNKNOWN = "state_unknown"
REASON_NOT_CONNECTED = "not_connected"
REASON_CAPPED = "capped"

# Option keys (same strings as ``const.CONF_EV_*``; tests pin the equality).
KEY_ENABLED = "ev_planning_enabled"
KEY_DEPARTURE = "ev_departure_time"
KEY_REQUIRED_KWH = "ev_required_energy_kwh"
KEY_POWER_MIN_W = "ev_power_min_w"
KEY_POWER_MAX_W = "ev_power_max_w"

_STEP = timedelta(minutes=15)


@dataclass(frozen=True)
class EvState:
    """Plain charger state: ``connected`` is None when unknown."""

    connected: bool | None


@dataclass(frozen=True)
class EvInputs:
    spec: EvCharger | None
    reason: str | None


def _departure_time(value: Any) -> time | None:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError:
            return None
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def departure_step(
    now: datetime, departure: time, steps: int, step: timedelta = _STEP
) -> int:
    """Steps from the quarter containing ``now`` to the next local ``departure``.

    ``now`` is timezone-aware; the next occurrence of the local wall-clock time
    is resolved in its zone and the distance is measured in UTC, so a DST change
    in between shifts the result by the real elapsed time.
    """
    local = datetime.combine(now.date(), departure, tzinfo=now.tzinfo)
    if local <= now:
        local = datetime.combine(
            now.date() + timedelta(days=1), departure, tzinfo=now.tzinfo
        )
    now_utc = now.astimezone(UTC)
    first = now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % step
    delta = local.astimezone(UTC) - first
    return max(0, min(steps, math.ceil(delta / step)))


def ev_spec_from_state(
    options: Mapping[str, Any],
    state: EvState | None,
    now: datetime,
    *,
    steps: int = 96,
    step_hours: float = 0.25,
) -> EvInputs:
    """Build the EV for this cycle, or ``None`` with the reason why not."""
    if not options.get(KEY_ENABLED):
        return EvInputs(None, REASON_DISABLED)
    if state is None or state.connected is None or now.tzinfo is None:
        return EvInputs(None, REASON_STATE_UNKNOWN)
    if not state.connected:
        return EvInputs(None, REASON_NOT_CONNECTED)
    departure = _departure_time(options.get(KEY_DEPARTURE))
    required = _number(options.get(KEY_REQUIRED_KWH))
    p_min = _number(options.get(KEY_POWER_MIN_W))
    p_max = _number(options.get(KEY_POWER_MAX_W))
    if (
        departure is None
        or required is None
        or p_min is None
        or p_max is None
        or required < 0
        or p_min < 0
        or p_max < p_min
    ):
        return EvInputs(None, REASON_STATE_UNKNOWN)
    try:
        spec = EvCharger(
            steps=steps,
            plugged_in=True,
            departure_step=departure_step(
                now, departure, steps, timedelta(hours=step_hours)
            ),
            required_kwh=required,
            power_min_kw=p_min / 1000.0,
            power_max_kw=p_max / 1000.0,
            step_hours=step_hours,
        )
    except ValueError:
        return EvInputs(None, REASON_STATE_UNKNOWN)
    reason = REASON_CAPPED if spec.infeasible_reason is not None else None
    return EvInputs(spec, reason)
