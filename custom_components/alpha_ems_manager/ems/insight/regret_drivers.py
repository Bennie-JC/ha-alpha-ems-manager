"""The quarters that carry most of the planning regret of a closed day.

Diagnostic only: the day value is the KPI. ``model_threshold`` partly stays
unavoidable (the hindsight rung assumes perfect prices and forecasts), so these
numbers are evidence for analysis, never an achievable saving.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from .day_history import missed_split_fields

TOP_N = 5
#: Planning totals at or below this (EUR) are treated as zero for ``top_share``.
_ZERO_EUR = 1e-9


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def planning_regret_drivers(
    regret: Mapping[str, Any] | None, top_n: int = TOP_N
) -> dict[str, Any] | None:
    """Top ``top_n`` quarters by ``forecast + model_threshold``, or ``None``.

    Values are the stored per-quarter numbers (not rounded again). ``top_share``
    is their sum over the day's planning total, ``None`` when that is about 0.
    """
    try:
        fields, _ = missed_split_fields(regret)
        total = fields["missed_planning_eur"]
        if total is None or not isinstance(regret, Mapping):
            return None
        quarters = regret.get("quarters")
        if not isinstance(quarters, Mapping) or not quarters:
            return None
        rows: list[dict[str, Any]] = []
        for label, cell in quarters.items():
            if not isinstance(cell, Mapping):
                return None
            fc = _num(cell.get("forecast"))
            mt = _num(cell.get("model_threshold"))
            if fc is None or mt is None:
                return None
            rows.append(
                {
                    "quarter": str(label),
                    "forecast_eur": cell["forecast"],
                    "model_threshold_eur": cell["model_threshold"],
                    "planning_eur": fc + mt,
                }
            )
        rows.sort(key=lambda r: r["planning_eur"], reverse=True)
        top = rows[: max(top_n, 0)]
        share = None
        if abs(total) > _ZERO_EUR:
            share = math.fsum(r["planning_eur"] for r in top) / total
            if not math.isfinite(share):
                share = None
        return {
            "quarters": top,
            "top_share": share,
            "quarters_total": len(rows),
            "planning_total_eur": total,
            "note": "diagnostic only; the day value is the KPI",
        }
    except (KeyError, TypeError, ValueError):
        return None
