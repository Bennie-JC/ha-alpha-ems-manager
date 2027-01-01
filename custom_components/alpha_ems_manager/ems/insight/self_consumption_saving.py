"""One definition of "savings versus self-consumption" over sealed ledger days.

The saving of a sealed ledger day is its realised total (``total_eur``, else
``realized_eur``) minus ``self_consumption_total_eur``. Only days that carry the
baseline are summed; the others are listed in ``excluded`` with a reason. With
no qualifying day ``eur`` is ``None`` and ``reason`` says why (never 0.0).
Pure: stored figures are subtracted, nothing is recomputed.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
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


RECON_OK = "ok"
RECON_MISMATCH = "mismatch"
RECON_UNAVAILABLE = "unavailable"
#: Tolerance (EUR) between the sensor figure and the day-row sum of one day set.
RECON_TOLERANCE_EUR = 0.01


def reconcile_savings(
    sensor_value: Any,
    rows: Iterable[Any] | None,
    window: Iterable[str] | None,
    tolerance_eur: float = RECON_TOLERANCE_EUR,
    day_savings: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Compare the sensor figure with the finance-day rows over one day set (pure).

    ``window`` is the day set the sensor sums. The row figure is
    ``plain_self_consumption_cost_eur`` minus ``actual_net_cost_eur`` of each row
    of that set, summed. ``status`` is ``ok`` (difference within ``tolerance_eur``),
    ``mismatch`` (above it) or ``unavailable`` (no sensor value, no day, or no
    comparable day; ``reason`` says which, never a zero). Display only.

    Days without a usable row figure are left out and listed in ``excluded_dates``
    (``excluded_count``). When ``day_savings`` (date to the per-day ledger saving)
    covers every included day, the sensor side is summed over the included days
    and compared with the row sum over them. Without ``day_savings``, with a
    missing date in it, or with every day excluded, the result is ``unavailable``
    and ``reason`` lists the excluded dates.
    """
    dates = sorted({d for d in (window or ()) if isinstance(d, str)})
    sensor = _num(sensor_value)
    result: dict[str, Any] = {
        "status": RECON_UNAVAILABLE,
        "sensor_eur": None if sensor is None else round(sensor, 6),
        "rows_eur": None,
        "difference_eur": None,
        "dates": dates,
        "days": len(dates),
        "tolerance_eur": tolerance_eur,
        "reason": None,
        "excluded_dates": [],
        "excluded_count": 0,
    }
    if sensor is None:
        result["reason"] = "no sensor value"
        return result
    if not dates:
        result["reason"] = "no day set"
        return result
    by_date: dict[str, float] = {}
    for r in rows or ():
        date_ = getattr(r, "date", None)
        plain = _num(getattr(r, "plain_self_consumption_cost_eur", None))
        real = _num(getattr(r, "actual_net_cost_eur", None))
        if isinstance(date_, str) and plain is not None and real is not None:
            by_date[date_] = plain - real
    included = [d for d in dates if d in by_date]
    excluded = [d for d in dates if d not in by_date]
    result["excluded_dates"] = excluded
    result["excluded_count"] = len(excluded)
    sensor_side = sensor
    if excluded:
        per_day = (
            [_num(day_savings.get(d)) for d in included]
            if day_savings is not None
            else []
        )
        if not included or day_savings is None or any(v is None for v in per_day):
            result["reason"] = "no finance-day row figure for " + ", ".join(excluded)
            return result
        sensor_side = math.fsum(per_day)  # type: ignore[arg-type]
    total = math.fsum(by_date[d] for d in included)
    diff = sensor_side - total
    result["rows_eur"] = round(total, 6)
    result["difference_eur"] = round(diff, 6)
    ok = abs(diff) <= tolerance_eur
    result["status"] = RECON_OK if ok else RECON_MISMATCH
    if not ok:
        result["reason"] = (
            f"sensor {sensor_side:.2f} EUR differs from day rows {total:.2f} EUR "
            f"over {len(included)} days"
        )
    return result
