"""Performance KPIs over 7, 14 and 30 closed days from finance rows (pure).

Read-only: nothing is stored or written. Only closed days are used (the day
``today`` and later are ignored). Rows are compared on equal assumptions: the
reference day is the newest closed day of the window that carries
``wear_rate_eur_per_dc_kwh``, ``stored_value_rate_eur_kwh`` and
``efficiency_source``; a day whose three values differ from it, or that lacks
one, is excluded and counted in ``excluded_days``. The reserve is not stored in
the row and is not part of the comparison.

A KPI is ``known`` only with at least ``PERFORMANCE_MIN_DAYS`` usable days. A
missing field is never read as zero.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from .day_history import FinanceDay
from .recurring_faults import recurring_faults

PERFORMANCE_WINDOWS = (7, 14, 30)
PERFORMANCE_MIN_DAYS = 3
ASSUMPTION_FIELDS = (
    "wear_rate_eur_per_dc_kwh",
    "stored_value_rate_eur_kwh",
    "efficiency_source",
)

RecurringFn = Callable[..., dict[str, Any]]


def _kpi(value: Any, n_days: int, reason: str | None) -> dict[str, Any]:
    known = reason is None
    return {
        "value": value if known else None,
        "n_days": n_days,
        "status": "known" if known else "unknown",
        "reason": reason,
    }


def _unknown(reason: str, n_days: int = 0) -> dict[str, Any]:
    return _kpi(None, n_days, reason)


def _assumptions(day: FinanceDay) -> tuple[Any, ...] | None:
    values = tuple(getattr(day, f, None) for f in ASSUMPTION_FIELDS)
    return None if any(v is None for v in values) else values


def _mean(values: list[float], reason_if_short: str) -> dict[str, Any]:
    if len(values) < PERFORMANCE_MIN_DAYS:
        return _unknown(reason_if_short, len(values))
    return _kpi(round(sum(values) / len(values), 4), len(values), None)


def _window(
    rows: dict[date, FinanceDay], today: date, size: int, recurring_fn: RecurringFn
) -> dict[str, Any]:
    last = today - timedelta(days=1)
    first = today - timedelta(days=size)
    in_window = {d: r for d, r in rows.items() if first <= d <= last}
    reference = next(
        (
            _assumptions(in_window[d])
            for d in sorted(in_window, reverse=True)
            if _assumptions(in_window[d]) is not None
        ),
        None,
    )
    kept = {d: r for d, r in in_window.items() if _assumptions(r) == reference}
    if reference is None:
        kept = {}
    block: dict[str, Any] = {
        "days_requested": size,
        "days_with_data": len(kept),
        "excluded_days": len(in_window) - len(kept),
    }
    if len(kept) < PERFORMANCE_MIN_DAYS:
        reason = "no_rows_in_window" if not in_window else "insufficient_days"
        if in_window and reference is None:
            reason = "no_reference_day"
        block["kpis"] = {
            k: _unknown(reason, len(kept))
            for k in (
                "regret_eur_per_day",
                "net_saving_after_wear_eur",
                "execution_regret_eur_per_day",
                "recurring_cause",
            )
        }
        return block
    days = [kept[d] for d in sorted(kept)]
    missed = [d.missed_eur for d in days if d.missed_eur is not None]
    execution = [
        d.missed_execution_eur for d in days if d.missed_execution_eur is not None
    ]
    net = [
        d.net_result_eur
        for d in days
        if d.net_result_eur is not None and d.wear_eur is not None
    ]
    kpis: dict[str, Any] = {
        "regret_eur_per_day": _mean(missed, "insufficient_days_with_value"),
        "execution_regret_eur_per_day": _mean(
            execution, "insufficient_days_with_value"
        ),
    }
    if len(net) < PERFORMANCE_MIN_DAYS:
        kpis["net_saving_after_wear_eur"] = _unknown(
            "insufficient_days_with_value", len(net)
        )
    else:
        # net_result_eur is already booked after wear; wear_eur must be known.
        kpis["net_saving_after_wear_eur"] = _kpi(round(sum(net), 4), len(net), None)
    rec = recurring_fn(days, last, window_days=size)
    used = int(rec.get("days_in_window") or 0) - int(rec.get("days_unknown") or 0)
    if used < PERFORMANCE_MIN_DAYS:
        kpis["recurring_cause"] = _unknown("insufficient_days_with_value", max(used, 0))
    else:
        flagged = [c["cause"] for c in rec.get("causes", []) if c.get("flagged")]
        kpis["recurring_cause"] = _kpi(flagged, used, None)
    block["kpis"] = {
        k: kpis[k]
        for k in (
            "regret_eur_per_day",
            "net_saving_after_wear_eur",
            "execution_regret_eur_per_day",
            "recurring_cause",
        )
    }
    return block


def build_performance_windows(
    finance_days: Iterable[FinanceDay],
    today: date,
    recurring_fn: RecurringFn = recurring_faults,
) -> dict[str, Any]:
    """Per window 7/14/30: coverage, exclusions and the four KPIs."""
    rows: dict[date, FinanceDay] = {}
    for d in finance_days:
        try:
            rows[date.fromisoformat(d.date)] = d
        except (TypeError, ValueError, AttributeError):
            continue
    return {
        str(size): _window(rows, today, size, recurring_fn)
        for size in PERFORMANCE_WINDOWS
    }
