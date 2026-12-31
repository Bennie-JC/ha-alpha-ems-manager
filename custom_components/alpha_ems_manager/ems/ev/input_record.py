"""Per-day record of the inputs the EV plan used (diagnostics only, no behaviour).

Every figure carries its source; a missing one carries a named reason and a
``None`` value, never 0. The learned average daily use is recorded beside the
inputs for comparison only: it is not an input of the executed EV plan.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date
from typing import Any

REASON_NO_SOC_ENTITY = "no_soc_entity"
REASON_NOT_PLANNED = "ev_not_planned"
REASON_PLUG_UNKNOWN = "plug_state_unknown"
REASON_NO_SESSIONS = "no_learned_sessions"
SOURCE_PLAN = "plan"
SOURCE_SESSIONS = "ev_sessions"
SOURCE_NONE = "none"

#: Days kept in memory.
KEEP_DAYS = 7


def _entry(value: Any, source: str | None, reason: str | None = None) -> dict[str, Any]:
    missing = value is None
    return {
        "value": None if missing else value,
        "source": SOURCE_NONE if missing else source,
        "reason": reason if missing else None,
    }


def build_ev_input_record(
    *,
    soc_pct: float | None,
    soc_source: str | None,
    soc_reason: str | None,
    soc_configured: bool,
    plugged_in: bool | None,
    plug_source: str | None,
    wanted_soc_pct: float | None,
    wanted_source: str | None,
    wanted_reason: str | None,
    available_min: float | None,
    available_source: str | None,
    plan_reason: str | None,
    learned_avg_kwh: float | None,
) -> dict[str, Any]:
    """One planning-day record; all figures are plain values or ``None``."""
    soc_why = soc_reason or (None if soc_configured else REASON_NO_SOC_ENTITY)
    no_plan = plan_reason or REASON_NOT_PLANNED
    return {
        "audi_soc_pct": _entry(_round(soc_pct, 1), soc_source, soc_why or no_plan),
        "plugged_in": _entry(plugged_in, plug_source, REASON_PLUG_UNKNOWN),
        "wanted_soc_pct": _entry(
            _round(wanted_soc_pct, 1), wanted_source, wanted_reason or no_plan
        ),
        "available_min": _entry(_round(available_min, 0), available_source, no_plan),
        "learned_avg_kwh": _entry(
            _round(learned_avg_kwh, 3), SOURCE_SESSIONS, REASON_NO_SESSIONS
        ),
        "plan_reason": plan_reason,
        "learned_average_leads": False,
    }


def _round(value: float | None, digits: int) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(float(value), digits) if math.isfinite(value) else None


def keep_recent(days: dict[str, Any], day: date) -> None:
    """Drop everything but the newest ``KEEP_DAYS`` keys (ISO dates sort)."""
    for key in sorted(days)[: max(0, len(days) - KEEP_DAYS)]:
        days.pop(key, None)


def summarise(days: Mapping[str, Any] | None) -> dict[str, Any]:
    """Diagnostics block: newest day first; empty history is stated, not zero."""
    data = dict(days) if isinstance(days, Mapping) else {}
    return {
        "days": [{"day": k, **data[k]} for k in sorted(data, reverse=True)],
        "days_recorded": len(data),
        "note": (
            "inputs the EV plan used; learned_avg_kwh is for comparison only and "
            "never decides the planned charge (D-0553)"
        ),
    }
