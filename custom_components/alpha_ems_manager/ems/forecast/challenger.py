"""Challenger gate: switch only after 28 consecutive better days (pure, no I/O).

The gate state lives in ``LearnedState.extra["challenger"]`` as
``{"streak": int, "last_day": "YYYY-MM-DD", "switched": bool}``. Unknown extra
keys survive unchanged, so no schema version bump is needed.

Once ``switched`` is true the runner chooses the weather load series even when
the ``CONF_WEATHER_LOAD_ENABLED`` option is switched off explicitly; the option
is on by default.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from .state import LearnedState

GATE_KEY = "challenger"
REQUIRED_STREAK = 28
MIN_SCORED_STEPS = 20
# Days without a valid score that may pass before the streak is lost.
MAX_PAUSE_DAYS = 3


@dataclass(frozen=True)
class DailyInput:
    """Daily scores of champion and challenger (MAE in kWh, valid steps n)."""

    day: date
    champion_mae_kwh: float
    challenger_mae_kwh: float
    champion_n: int
    challenger_n: int


def fresh_gate() -> dict[str, Any]:
    return {"streak": 0, "last_day": None, "switched": False}


def _valid(item: DailyInput) -> bool:
    try:
        maes = (float(item.champion_mae_kwh), float(item.challenger_mae_kwh))
        ns = (item.champion_n, item.challenger_n)
    except (TypeError, ValueError):
        return False
    return all(math.isfinite(m) for m in maes) and all(
        isinstance(n, int) and not isinstance(n, bool) and n >= MIN_SCORED_STEPS
        for n in ns
    )


def _parse(prev: Any) -> dict[str, Any]:
    """Read a stored gate; anything malformed gives a fresh gate."""
    if not isinstance(prev, Mapping):
        return fresh_gate()
    streak = prev.get("streak")
    switched = prev.get("switched")
    last = prev.get("last_day")
    if (
        isinstance(streak, bool)
        or not isinstance(streak, int)
        or streak < 0
        or not isinstance(switched, bool)
    ):
        return fresh_gate()
    parsed_day = None
    if last is not None:
        if not isinstance(last, str):
            return fresh_gate()
        try:
            parsed_day = date.fromisoformat(last)
        except ValueError:
            return fresh_gate()
    return {
        "streak": streak,
        "last_day": parsed_day.isoformat() if parsed_day else None,
        "switched": switched,
    }


def update(
    prev: Mapping[str, Any] | None, day_input: DailyInput | None, day: date
) -> dict[str, Any]:
    """Return the gate after ``day``; pure, ``prev`` is never mutated.

    A day without a valid score (no input, a mismatching day or an invalid
    score) is a pause: streak and ``last_day`` stay, so a sensor outage does
    not restart the gate. Only a valid day that is not better, or a gap of
    more than ``MAX_PAUSE_DAYS`` missing days, resets the streak.
    """
    gate = _parse(prev)
    last = gate["last_day"]
    gap = None if last is None else (day - date.fromisoformat(last)).days
    in_range = gap is None or 1 <= gap <= MAX_PAUSE_DAYS + 1
    scored = day_input is not None and day_input.day == day and _valid(day_input)
    if not scored:
        if gap is None or gap <= MAX_PAUSE_DAYS:
            return {**gate, "last_day": last}
        # Paused for too long: the streak is no longer contiguous.
        return {"streak": 0, "last_day": day.isoformat(), "switched": gate["switched"]}
    better = in_range and float(day_input.challenger_mae_kwh) < float(
        day_input.champion_mae_kwh
    )
    streak = gate["streak"] + 1 if better else 0
    return {
        "streak": streak,
        "last_day": day.isoformat(),
        "switched": gate["switched"] or streak >= REQUIRED_STREAK,
    }


def read_gate(state: LearnedState) -> dict[str, Any]:
    """Gate stored in ``state.extra`` (fresh gate when absent or malformed)."""
    return _parse(state.extra.get(GATE_KEY))


def with_gate(state: LearnedState, gate: Mapping[str, Any]) -> LearnedState:
    """Copy of ``state`` carrying ``gate``; other extra keys are kept."""
    return replace(state, extra={**state.extra, GATE_KEY: dict(gate)})
