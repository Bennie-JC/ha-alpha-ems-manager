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

Fix register (signal only, nothing is planned from it): ``FIX_REGISTER`` holds
hand-maintained entries ``{"fix_id": str, "version": str, "cause": <one of
FAULT_CAUSES>, "start_day": "YYYY-MM-DD"}`` and ships empty. For each entry the
days with the cause in the 14 days before and the 14 days from ``start_day`` on
are counted (a day has the cause when a stored fault cause is above 0 or a
mapped dispatch gap was recorded, see ``GAP_CAUSE_MAP``). A cause seen on at
least ``RETURN_MIN_DAYS`` of the first ``RETURN_WINDOW_DAYS`` days after the fix
is a ``return``. Fewer than ``MIN_KNOWN_DAYS`` known days on either side give
``insufficient_days``, never a verdict. Gap kinds without a mapping are counted
under ``unmapped_gaps`` and never create a cause.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from .day_history import FAULT_CAUSES, FinanceDay

RECURRING_MIN_DAYS = 2
RECURRING_WINDOW_DAYS = 7
DAYS_PER_YEAR = 365
FIX_COMPARE_DAYS = 14
RETURN_WINDOW_DAYS = 7
RETURN_MIN_DAYS = 2
MIN_KNOWN_DAYS = 7
FIX_REGISTER: tuple[dict[str, str], ...] = ()
GAP_CAUSE_MAP: dict[str, str] = {
    "charge_not_started": "not_commanded",
    "start_refused": "not_commanded",
    "export_not_armed": "not_commanded",
    "quarter_not_opened": "not_commanded",
    "early_stop": "not_executed",
}
UNCLASSIFIED_CAUSE = "unclassified"
UNCLASSIFIED_REASON_CODES = (
    "fault_causes_unavailable",
    "no_cause_recorded",
    "partly_attributed",
    "charge_while_plan_hold",
)
CHARGE_WHILE_HOLD_MIN_KWH = 0.25
#: Codes of the stored per-quarter ``execution_gap`` (evidence_sections).
EXECUTION_GAP_CODES = (
    "hold_leak",
    "discharged_instead",
    "not_commanded",
    "not_executed",
)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def charge_while_hold_quarters(sections: Any) -> int:
    """Quarters whose latest plan action was hold and the battery charged.

    Reads the stored ``quarter_history`` section (``planned_action`` and the
    plain ``measured_battery_kwh``), falling back to the wrapped value of the
    ``execution`` section when the plain one is unknown. Unknown or malformed
    input counts nothing and never raises. Record only.
    """
    try:
        history = sections["quarter_history"]["quarters"]
        if not isinstance(history, dict):
            return 0
        execution = sections.get("execution")
        executed = execution.get("quarters") if isinstance(execution, dict) else None
        count = 0
        for label, entry in history.items():
            if not isinstance(entry, dict) or entry.get("planned_action") != "hold":
                continue
            kwh = _number(entry.get("measured_battery_kwh"))
            if kwh is None and isinstance(executed, dict):
                wrapped = executed.get(label)
                wrapped = (
                    wrapped.get("measured_battery_kwh")
                    if isinstance(wrapped, dict)
                    else None
                )
                kwh = (
                    _number(wrapped.get("value")) if isinstance(wrapped, dict) else None
                )
            if kwh is not None and kwh >= CHARGE_WHILE_HOLD_MIN_KWH:
                count += 1
        return count
    except Exception:
        return 0


def execution_gap_code_counts(sections: Any) -> dict[str, int]:
    """Quarters per stored ``execution_gap`` code of one evidence day.

    Reads ``sections["execution"]["quarters"]``; only codes of
    ``EXECUTION_GAP_CODES`` count. Malformed or pruned input returns ``{}``
    and never raises. Diagnostics only.
    """
    try:
        quarters = sections["execution"]["quarters"]
        if not isinstance(quarters, dict):
            return {}
        counts: dict[str, int] = {}
        for entry in quarters.values():
            code = entry.get("execution_gap") if isinstance(entry, dict) else None
            if isinstance(code, str) and code in EXECUTION_GAP_CODES:
                counts[code] = counts.get(code, 0) + 1
        return counts
    except Exception:
        return {}


def _unclassified_reason(day: FinanceDay, hold_charge: int = 0) -> str:
    """Why a day has an unexplained remainder (record only)."""
    if day.fault_causes:
        return "charge_while_plan_hold" if hold_charge > 0 else "partly_attributed"
    if day.reasons.get("fault_causes"):
        return "fault_causes_unavailable"
    return "charge_while_plan_hold" if hold_charge > 0 else "no_cause_recorded"


def gap_cause(
    kind: str,
    reason: str,
    overrides: dict[tuple[str, str], str] | None = None,
) -> str | None:
    """Cause code of a dispatch gap (kind, reason), or None when unmapped."""
    if overrides and (kind, reason) in overrides:
        code = overrides[(kind, reason)]
        return code if code in FAULT_CAUSES else None
    return GAP_CAUSE_MAP.get(kind)


def _gap_days(
    gaps_by_day: dict[str, Any] | None,
    overrides: dict[tuple[str, str], str] | None,
) -> tuple[dict[date, set[str]], int]:
    """Per date the mapped causes seen in ``gap_counts`` and the unmapped total."""
    causes: dict[date, set[str]] = {}
    unmapped = 0
    for key, counts in (gaps_by_day or {}).items():
        try:
            day = date.fromisoformat(str(key))
        except ValueError:
            continue
        seen = causes.setdefault(day, set())
        if not isinstance(counts, dict):
            continue
        for kind, reasons in counts.items():
            if not isinstance(reasons, dict):
                continue
            for reason, n in reasons.items():
                if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
                    continue
                code = gap_cause(str(kind), str(reason), overrides)
                if code is None:
                    unmapped += n
                else:
                    seen.add(code)
    return causes, unmapped


def _fix_entry(
    fix: dict[str, Any],
    finance: dict[date, FinanceDay],
    gap_causes: dict[date, set[str]],
    reference: date | None,
) -> dict[str, Any]:
    cause = fix.get("cause")
    entry: dict[str, Any] = {
        "fix_id": fix.get("fix_id"),
        "version": fix.get("version"),
        "cause": cause,
        "start_day": fix.get("start_day"),
        "before": None,
        "after": None,
        "verdict": None,
        "return": None,
        "reason": None,
    }
    try:
        start = date.fromisoformat(str(fix.get("start_day")))
    except ValueError:
        entry["reason"] = "invalid_start_day"
        return entry
    if cause not in FAULT_CAUSES:
        entry["reason"] = "unknown_cause"
        return entry

    def count(first: date, days: int) -> tuple[int, int]:
        known = with_cause = 0
        for i in range(days):
            d = first + timedelta(days=i)
            if reference is not None and d > reference:
                break
            row = finance.get(d)
            if row is None and d not in gap_causes:
                continue
            known += 1
            if cause in gap_causes.get(d, ()) or (
                row is not None and (row.fault_causes.get(cause) or 0) > 0
            ):
                with_cause += 1
        return with_cause, known

    b_with, b_known = count(start - timedelta(days=FIX_COMPARE_DAYS), FIX_COMPARE_DAYS)
    a_with, a_known = count(start, FIX_COMPARE_DAYS)
    entry["before"] = {"days_with_cause": b_with, "days_known": b_known}
    entry["after"] = {"days_with_cause": a_with, "days_known": a_known}
    if b_known < MIN_KNOWN_DAYS or a_known < MIN_KNOWN_DAYS:
        entry["verdict"] = "insufficient_days"
        entry["reason"] = "insufficient_days"
        return entry
    r_with, _ = count(start, RETURN_WINDOW_DAYS)
    entry["return"] = r_with >= RETURN_MIN_DAYS
    b_rate, a_rate = b_with / b_known, a_with / a_known
    entry["verdict"] = (
        "reduced"
        if a_rate < b_rate
        else "increased"
        if a_rate > b_rate
        else "unchanged"
    )
    return entry


def fix_register_report(
    days: Iterable[FinanceDay],
    gaps_by_day: dict[str, Any] | None = None,
    register: Iterable[dict[str, Any]] | None = None,
    overrides: dict[tuple[str, str], str] | None = None,
    reference: date | None = None,
) -> dict[str, Any]:
    """Per register entry the cause frequency before/after the fix (signal only)."""
    finance = {p: d for d in days if (p := _date(d)) is not None}
    gap_causes, unmapped = _gap_days(gaps_by_day, overrides)
    entries = [
        _fix_entry(dict(f), finance, gap_causes, reference)
        for f in (FIX_REGISTER if register is None else register)
    ]
    return {"fix_register": entries, "unmapped_gaps": unmapped}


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
    gaps_by_day: dict[str, Any] | None = None,
    hold_charge_by_day: dict[str, int] | None = None,
    gap_codes_by_day: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Per cause: days with it, mean EUR per day, annualised EUR and the flag.

    ``gaps_by_day`` (date -> ``gap_counts``) feeds the fix register keys.
    ``hold_charge_by_day`` (date -> ``charge_while_hold_quarters``) only picks
    the reason code of an unclassified day; amounts and causes never change.
    ``gap_codes_by_day`` (date -> ``execution_gap_code_counts``) adds quarter
    counts ``gap_code_counts`` to the unclassified entry; counts, not EUR.

    ``reference`` defaults to the newest sealed day; later rows are ignored.
    ``window_days`` defaults to 7 (``RECURRING_WINDOW_DAYS``).
    """
    days = list(days)
    block = _recurring_faults(
        days, reference, window_days, hold_charge_by_day, gap_codes_by_day
    )
    block.update(fix_register_report(days, gaps_by_day, reference=reference))
    return block


def _hold_count(mapping: dict[str, int] | None, day: FinanceDay) -> int:
    n = (mapping or {}).get(day.date)
    return n if isinstance(n, int) and not isinstance(n, bool) else 0


def _recurring_faults(
    days: list[FinanceDay],
    reference: date | None,
    window_days: int,
    hold_charge_by_day: dict[str, int] | None = None,
    gap_codes_by_day: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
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
        (r, _unclassified_reason(d, _hold_count(hold_charge_by_day, d)))
        for d in window
        if d.missed_execution_eur is not None
        and (r := d.missed_execution_eur - sum(d.fault_causes.values())) > 0
    ]
    remainders = [r for r, _ in remainder_days]
    gap_code_counts: dict[str, int] = {}
    if isinstance(gap_codes_by_day, dict):
        for d in window:
            if (
                d.missed_execution_eur is None
                or d.missed_execution_eur - sum(d.fault_causes.values()) <= 0
            ):
                continue
            counts = gap_codes_by_day.get(d.date)
            for c, n in counts.items() if isinstance(counts, dict) else ():
                if c in EXECUTION_GAP_CODES and type(n) is int and n > 0:
                    gap_code_counts[c] = gap_code_counts.get(c, 0) + n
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
            if gap_code_counts:
                entry["gap_code_counts"] = gap_code_counts
        causes.append(entry)
    return _block(
        None if causes else "no fault cause in the window",
        window_days,
        days_in_window=len(window),
        days_unknown=unknown,
        causes=causes,
    )
