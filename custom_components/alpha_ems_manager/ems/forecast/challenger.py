"""Challenger gate: switch only after 28 consecutive better days (pure, no I/O).

The gate state lives in ``LearnedState.extra["challenger"]`` as
``{"streak": int, "last_day": "YYYY-MM-DD", "switched": bool, "recent": [...]}``
where ``recent`` holds up to ``RECORD_WINDOW_DAYS`` same-basis per-day records
(MAE and bias of both forecasters). Unknown extra
keys survive unchanged, so no schema version bump is needed.

The latched ``switched`` flag is informational only: the runner uses the weather
load series solely when ``load_promotion.promotion_status`` is met on ``recent``.
``CONF_WEATHER_LOAD_ENABLED`` is an owner permission (explicit off keeps the
model in shadow forever; on, the default, means allowed once proven).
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
# Newest per-day records kept in the gate (same-basis MAE and bias window).
RECORD_WINDOW_DAYS = 28


@dataclass(frozen=True)
class DailyInput:
    """Daily scores of champion and challenger (MAE in kWh, valid steps n)."""

    day: date
    champion_mae_kwh: float
    challenger_mae_kwh: float
    champion_n: int
    challenger_n: int
    champion_bias_pct: float | None = None
    challenger_bias_pct: float | None = None
    # False for a split (trend-only) day: it feeds the streak, not the window.
    record: bool = True


def fresh_gate() -> dict[str, Any]:
    return {"streak": 0, "last_day": None, "switched": False, "recent": []}


def _bias(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _parse_record(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, Mapping):
        return None
    try:
        day = date.fromisoformat(item.get("day"))
    except (TypeError, ValueError):
        return None
    maes = []
    for key in ("champion_mae_kwh", "challenger_mae_kwh"):
        v = item.get(key)
        if isinstance(v, bool) or not isinstance(v, int | float):
            return None
        if not math.isfinite(v):
            return None
        maes.append(float(v))
    n = item.get("n")
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        return None
    return {
        "day": day.isoformat(),
        "champion_mae_kwh": maes[0],
        "challenger_mae_kwh": maes[1],
        "champion_bias_pct": _bias(item.get("champion_bias_pct")),
        "challenger_bias_pct": _bias(item.get("challenger_bias_pct")),
        "n": n,
    }


def _parse_recent(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    by_day: dict[str, dict[str, Any]] = {}
    for item in raw:
        rec = _parse_record(item)
        if rec is not None:
            by_day[rec["day"]] = rec
    return [by_day[d] for d in sorted(by_day)][-RECORD_WINDOW_DAYS:]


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
        "recent": _parse_recent(prev.get("recent")),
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
        return {
            "streak": 0,
            "last_day": day.isoformat(),
            "switched": gate["switched"],
            "recent": gate["recent"],
        }
    better = in_range and float(day_input.challenger_mae_kwh) < float(
        day_input.champion_mae_kwh
    )
    streak = gate["streak"] + 1 if better else 0
    recent = gate["recent"]
    if day_input.record:
        record = _parse_record(
            {
                "day": day.isoformat(),
                "champion_mae_kwh": day_input.champion_mae_kwh,
                "challenger_mae_kwh": day_input.challenger_mae_kwh,
                "champion_bias_pct": day_input.champion_bias_pct,
                "challenger_bias_pct": day_input.challenger_bias_pct,
                "n": min(day_input.champion_n, day_input.challenger_n),
            }
        )
        if record is not None:
            kept = [r for r in recent if r["day"] != record["day"]]
            recent = sorted([*kept, record], key=lambda r: r["day"])
            recent = recent[-RECORD_WINDOW_DAYS:]
    return {
        "streak": streak,
        "last_day": day.isoformat(),
        "switched": gate["switched"] or streak >= REQUIRED_STREAK,
        "recent": recent,
    }


def read_gate(state: LearnedState) -> dict[str, Any]:
    """Gate stored in ``state.extra`` (fresh gate when absent or malformed)."""
    return _parse(state.extra.get(GATE_KEY))


def with_gate(state: LearnedState, gate: Mapping[str, Any]) -> LearnedState:
    """Copy of ``state`` carrying ``gate``; other extra keys are kept."""
    return replace(state, extra={**state.extra, GATE_KEY: dict(gate)})
