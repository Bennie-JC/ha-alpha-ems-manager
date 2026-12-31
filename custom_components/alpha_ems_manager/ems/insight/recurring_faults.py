"""Recurring execution faults with their annualised value (pure).

Per fault cause code (``FAULT_CAUSES``, including ``hold_leak``) the stored
per-day cause values of the
last 7 CALENDAR dates ending at the reference day are counted. A cause seen on
at least ``RECURRING_MIN_DAYS`` days is ``flagged``. There is deliberately no
EUR minimum: a small recurring cause is still a recurring cause.

``annualised_eur`` is an EXTRAPOLATION of the window mean (mean EUR per day
with the cause times 365), not a measured yearly figure. A day whose
``fault_causes`` is empty with a recorded reason is UNKNOWN (``days_unknown``),
never a zero. A day with no causes and no reason simply has no fault.

``unclassified`` is a remainder, not a diagnosed fault: per day the part of
``missed_execution_eur`` that the stored ``fault_causes`` do not explain. It is
counted only when positive and only when ``missed_execution_eur`` is known. It
is local to this block; ``FAULT_CAUSES`` and the stored causes are unchanged.
Its entry carries ``reason_codes`` (code -> days, from
``UNCLASSIFIED_REASON_CODES``) saying why those days are unclassified.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from .day_history import FAULT_CAUSES, FinanceDay

RECURRING_MIN_DAYS = 2
RECURRING_WINDOW_DAYS = 7
DAYS_PER_YEAR = 365
UNCLASSIFIED_CAUSE = "unclassified"
UNCLASSIFIED_REASON_CODES = (
    "fault_causes_unavailable",
    "no_cause_recorded",
    "partly_attributed",
)


def _unclassified_reason(day: FinanceDay) -> str:
    """Why a day has an unexplained remainder (record only)."""
    if day.fault_causes:
        return "partly_attributed"
    if day.reasons.get("fault_causes"):
        return "fault_causes_unavailable"
    return "no_cause_recorded"


def _date(day: FinanceDay) -> date | None:
    try:
        return date.fromisoformat(day.date)
    except (TypeError, ValueError):
        return None


def _block(
    reason: str | None, window_days: int = RECURRING_WINDOW_DAYS, **extra: Any
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "window_days": window_days,
        "min_days": RECURRING_MIN_DAYS,
        "days_in_window": 0,
        "days_unknown": 0,
        "causes": [],
        "reason": reason,
    }
    block.update(extra)
    return block


def recurring_faults(
    days: Iterable[FinanceDay],
    reference: date | None = None,
    window_days: int = RECURRING_WINDOW_DAYS,
) -> dict[str, Any]:
    """Per cause: days with it, mean EUR per day, annualised EUR and the flag.

    ``reference`` defaults to the newest sealed day; later rows are ignored.
    ``window_days`` defaults to 7 (``RECURRING_WINDOW_DAYS``).
    """
    dated: dict[date, FinanceDay] = {}
    for d in days:
        parsed = _date(d)
        if parsed is not None and (reference is None or parsed <= reference):
            dated[parsed] = d
    if not dated:
        return _block("no sealed finance days stored yet", window_days)
    newest = max(dated)
    start = newest - timedelta(days=window_days - 1)
    window = [v for k, v in sorted(dated.items()) if k >= start]
    unknown = sum(
        1 for d in window if not d.fault_causes and d.reasons.get("fault_causes")
    )
    causes: list[dict[str, Any]] = []
    remainder_days = [
        (r, _unclassified_reason(d))
        for d in window
        if d.missed_execution_eur is not None
        and (r := d.missed_execution_eur - sum(d.fault_causes.values())) > 0
    ]
    remainders = [r for r, _ in remainder_days]
    for code, values in [
        *(
            (
                code,
                [
                    v
                    for d in window
                    if (v := d.fault_causes.get(code)) is not None and v > 0
                ],
            )
            for code in FAULT_CAUSES
        ),
        (UNCLASSIFIED_CAUSE, remainders),
    ]:
        if not values:
            continue
        mean = sum(values) / len(values)
        entry: dict[str, Any] = {
            "cause": code,
            "days_with_cause": len(values),
            "total_eur": round(sum(values), 2),
            "mean_eur_per_day": round(mean, 2),
            "annualised_eur": round(mean * DAYS_PER_YEAR, 2),
            "flagged": len(values) >= RECURRING_MIN_DAYS,
        }
        if code == UNCLASSIFIED_CAUSE:
            entry["reason_codes"] = {
                c: n
                for c in UNCLASSIFIED_REASON_CODES
                if (n := sum(1 for _, rc in remainder_days if rc == c))
            }
        causes.append(entry)
    return _block(
        None if causes else "no fault cause in the window",
        window_days,
        days_in_window=len(window),
        days_unknown=unknown,
        causes=causes,
    )
