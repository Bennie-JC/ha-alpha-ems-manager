"""Quarter and day findings above a reporting threshold (pure).

The owner sees a finding only when the absolute regret of a quarter or a day
reaches its threshold. The thresholds are reporting filters only: they never
steer control, are not user settings and touch no inverter limit or reserve.
They live here, in one place, and nowhere else.

Input is the ``regret`` section of a day written by ``regret_ladder`` (the
day ``regret_eur`` and the per-quarter diagnostic of the split). Every figure
keeps the label of the figure it was taken from (a modelled regret stays
``model``, never relabelled); a figure that cannot be computed is
``not computed`` with a reason, never 0 and never silently dropped. The
reason code of a finding names the dominant regret component.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any, Final

from .regret_ladder import COMPONENTS
from .value_labels import LABEL_MODEL, LABEL_NOT_COMPUTED, not_computed

SECTION_FINDINGS: Final = "findings"

#: A quarter is listed at or above this absolute regret (EUR).
QUARTER_FINDING_MIN_EUR: Final = 0.10
#: A day is listed at or above this absolute regret (EUR).
DAY_FINDING_MIN_EUR: Final = 0.50

REASON_DOMINANT_PREFIX: Final = "dominant_"
REASON_NO_SPLIT: Final = "split_unavailable"
REASON_NO_REGRET: Final = "no_regret_section"
_DECIMALS: Final = 6


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _finding(
    value: float, label: str, parts: Mapping[str, float | None]
) -> dict[str, Any]:
    known = {k: abs(v) for k, v in parts.items() if v is not None}
    dominant = max(known, key=lambda k: known[k]) if known else "unknown"
    return {
        "regret_eur": round(value, _DECIMALS),
        "label": label,
        "reason": f"{REASON_DOMINANT_PREFIX}{dominant}",
    }


def build_findings(regret: Mapping[str, Any] | None) -> dict[str, Any]:
    """The ``findings`` section of one day from its ``regret`` section."""
    if not isinstance(regret, Mapping):
        return {
            "day": not_computed(REASON_NO_REGRET),
            "quarters": not_computed(REASON_NO_REGRET),
        }
    components = regret.get("components")
    components = components if isinstance(components, Mapping) else {}
    cell = regret.get("regret_eur")
    cell = cell if isinstance(cell, Mapping) else {}
    value = _number(cell.get("value"))
    if value is None:
        reason = str(cell.get("reason") or "not_computed")
        day: dict[str, Any] = not_computed(reason)
    elif round(abs(value), _DECIMALS) >= DAY_FINDING_MIN_EUR:
        parts = {
            name: _number((components.get(name) or {}).get("value"))
            for name in COMPONENTS
        }
        day = _finding(value, str(cell.get("label") or LABEL_MODEL), parts)
    else:
        day = {"listed": False}
    quarters: dict[str, Any]
    rows = regret.get("quarters")
    if regret.get("split") != "computed" or not isinstance(rows, Mapping):
        failed = regret.get("failed_step")
        quarters = not_computed(
            f"{REASON_NO_SPLIT}:{failed}" if failed else REASON_NO_SPLIT
        )
    else:
        quarters = {}
        for label, row in rows.items():
            parts = {
                name: _number(row.get(name)) if isinstance(row, Mapping) else None
                for name in COMPONENTS
            }
            if any(v is None for v in parts.values()):
                quarters[str(label)] = not_computed("quarter_row_incomplete")
                continue
            total = math.fsum(v for v in parts.values() if v is not None)
            if round(abs(total), _DECIMALS) >= QUARTER_FINDING_MIN_EUR:
                quarters[str(label)] = _finding(total, LABEL_MODEL, parts)
    return {"day": day, "quarters": quarters}


def findings_counts(sections: Iterable[Any]) -> dict[str, int]:
    """Counts of listed quarter and day findings over stored ``findings`` sections."""
    quarter = day = 0
    for sec in sections:
        if not isinstance(sec, Mapping):
            continue
        d = sec.get("day")
        if isinstance(d, Mapping) and "regret_eur" in d:
            day += 1
        q = sec.get("quarters")
        if isinstance(q, Mapping) and q.get("label") != LABEL_NOT_COMPUTED:
            quarter += sum(
                1 for f in q.values() if isinstance(f, Mapping) and "regret_eur" in f
            )
    return {"findings_quarter": quarter, "findings_day": day}
