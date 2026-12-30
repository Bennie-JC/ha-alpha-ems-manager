"""One definition of "savings versus self-consumption" over sealed ledger days.

The saving of a sealed ledger day is its realised total (``total_eur``, else
``realized_eur``) minus ``self_consumption_total_eur``. Only days that carry the
baseline are summed; the others are listed in ``excluded`` with a reason. With
no qualifying day ``eur`` is ``None`` and ``reason`` says why (never 0.0).
Pure: stored figures are subtracted, nothing is recomputed.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

REASON_BASELINE_MISSING = "self_consumption_total_eur missing"
REASON_TOTAL_MISSING = "total_eur and realized_eur missing"
REASON_NO_DAYS = "no sealed ledger days"
REASON_NO_QUALIFYING_DAY = "no sealed ledger day carries self_consumption_total_eur"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def day_saving(day: Any) -> tuple[float | None, str | None]:
    """Saving of one ledger day, or ``(None, reason)``."""
    base = _num(getattr(day, "self_consumption_total_eur", None))
    if base is None:
        return None, REASON_BASELINE_MISSING
    total = _num(getattr(day, "total_eur", None))
    if total is None:
        total = _num(getattr(day, "realized_eur", None))
    if total is None:
        return None, REASON_TOTAL_MISSING
    return total - base, None


def savings_vs_self_consumption(days: Iterable[Any] | None) -> dict[str, Any]:
    """Sum the saving over the ledger days that carry the baseline (pure).

    Returns ``eur`` (None when no day qualifies), ``days_used``, ``date_from``,
    ``date_to``, ``excluded`` (``[{date, reason}]``) and ``reason`` (None when
    ``eur`` is a number).
    """
    figures: list[tuple[str, float]] = []
    excluded: list[dict[str, Any]] = []
    seen = 0
    for d in days or ():
        seen += 1
        date_ = getattr(d, "date", None)
        value, reason = day_saving(d)
        if value is None:
            excluded.append({"date": date_, "reason": reason})
        else:
            figures.append((date_, value))
    used = sorted(f[0] for f in figures if isinstance(f[0], str))
    reason = None
    if not figures:
        reason = REASON_NO_QUALIFYING_DAY if seen else REASON_NO_DAYS
    return {
        "eur": round(math.fsum(v for _, v in figures), 6) if figures else None,
        "days_used": len(figures),
        "dates_used": used,
        "date_from": used[0] if used else None,
        "date_to": used[-1] if used else None,
        "excluded": excluded,
        "reason": reason,
    }
