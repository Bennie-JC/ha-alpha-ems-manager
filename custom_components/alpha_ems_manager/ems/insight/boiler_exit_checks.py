"""Read-only shadow-exit readiness checks for the boiler diagnostics.

Pure: plain inputs in, a list of ``{name, status, evidence}`` out, in the same
status vocabulary as ``ems.ev.exit_checks`` (ok / missing / unknown). It never
releases anything, never calls a service, never persists and never changes an
option. Every check names its source in the evidence. ``ok`` appears only with
measured evidence; a source that does not exist reports ``unknown`` with a
reason.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

STATUS_OK: Final = "ok"
STATUS_MISSING: Final = "missing"
STATUS_UNKNOWN: Final = "unknown"

CHECK_SETTLED_DAYS: Final = "settled_days"
CHECK_PLAN_ACCURACY: Final = "plan_accuracy"
CHECK_SETPOINT_READBACK: Final = "setpoint_readback"
CHECK_OTHER_WRITER: Final = "other_writer"
CHECK_LEGIONELLA: Final = "legionella_under_ems"
CHECK_COMFORT: Final = "comfort_minutes_below_t_min"

REQUIRED_SETTLED_DAYS: Final = 7
PLAN_TOLERANCE: Final = 0.2
LEGIONELLA_WINDOW: Final = timedelta(days=7)
COMFORT_MIN_COVERAGE: Final = 0.80

# Plain words: the diagnostics privacy scan flags snake_case ids as tokens.
SRC_SETTLEMENT: Final = "boiler settlement 7d"
SRC_WRITER: Final = "boiler write state"
SRC_OWNERSHIP: Final = "boiler ownership state"
SRC_LEGIONELLA: Final = "boiler legionella report"
SRC_COMFORT: Final = "boiler day record comfort counters"

#: ``WriteResult.status`` values (boiler_write.py) that prove a verified write.
_VERIFIED = frozenset({"written", "unchanged"})
_FAILED = frozenset({"failed", "timeout", "verify_failed"})


def _check(name: str, status: str, source: str, **evidence: Any) -> dict[str, Any]:
    return {"name": name, "status": status, "source": source, "evidence": evidence}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _settled(days: Any) -> list[tuple[float, float]] | None:
    """(planned, measured) kWh of every settled day; ``None`` when unreadable."""
    if not isinstance(days, Sequence) or isinstance(days, str | bytes):
        return None
    out: list[tuple[float, float]] = []
    for day in days:
        if not isinstance(day, Mapping) or day.get("coverage") is None:
            continue
        planned, measured = (
            _number(day.get("planned_kwh")),
            _number(day.get("measured_kwh")),
        )
        if planned is None or measured is None:
            continue
        out.append((planned, measured))
    return out


def settled_days_check(days: Any) -> dict[str, Any]:
    """Count of settled boiler days; ok at ``REQUIRED_SETTLED_DAYS``."""
    settled = _settled(days)
    if settled is None:
        return _check(
            CHECK_SETTLED_DAYS, STATUS_UNKNOWN, SRC_SETTLEMENT, reason="days_unreadable"
        )
    status = STATUS_OK if len(settled) >= REQUIRED_SETTLED_DAYS else STATUS_MISSING
    return _check(
        CHECK_SETTLED_DAYS,
        status,
        SRC_SETTLEMENT,
        settled_days=len(settled),
        required=REQUIRED_SETTLED_DAYS,
    )


def plan_accuracy_check(days: Any) -> dict[str, Any]:
    """Share of settled days with measured kWh within +-20 % of planned."""
    name = CHECK_PLAN_ACCURACY
    settled = _settled(days)
    if settled is None:
        return _check(name, STATUS_UNKNOWN, SRC_SETTLEMENT, reason="days_unreadable")
    if not settled:
        return _check(name, STATUS_MISSING, SRC_SETTLEMENT, reason="no_settled_days")
    within = sum(
        1
        for planned, measured in settled
        if abs(measured - planned) <= PLAN_TOLERANCE * planned
    )
    evidence = {
        "settled_days": len(settled),
        "days_within_tolerance": within,
        "share_within": round(within / len(settled), 4),
        "tolerance": PLAN_TOLERANCE,
    }
    ok = len(settled) >= REQUIRED_SETTLED_DAYS and within == len(settled)
    return _check(name, STATUS_OK if ok else STATUS_MISSING, SRC_SETTLEMENT, **evidence)


def setpoint_readback_check(write_state: Any) -> dict[str, Any]:
    """Whether the boiler writer proved a set-point write by read-back.

    ``write_state`` is ``{"last_written_c", "last_status"}`` taken from
    ``BoilerWriteState`` (``last_result.status`` is ``written`` only after the
    read-back matched, ``verify_failed`` otherwise).
    """
    name = CHECK_SETPOINT_READBACK
    if not isinstance(write_state, Mapping):
        return _check(name, STATUS_UNKNOWN, SRC_WRITER, reason="write_state_unreadable")
    written = _number(write_state.get("last_written_c"))
    status = write_state.get("last_status")
    if status is not None and not isinstance(status, str):
        return _check(name, STATUS_UNKNOWN, SRC_WRITER, reason="write_state_unreadable")
    if status in _VERIFIED and written is not None:
        return _check(
            name, STATUS_OK, SRC_WRITER, last_status=status, last_written_c=written
        )
    if status is None and written is None:
        return _check(
            name,
            STATUS_MISSING,
            SRC_WRITER,
            reason="writer_never_ran",
            detail="no write was attempted yet",
        )
    if status in _FAILED:
        return _check(name, STATUS_MISSING, SRC_WRITER, last_status=status)
    return _check(
        name,
        STATUS_MISSING,
        SRC_WRITER,
        reason="no_verified_write",
        last_status=status,
    )


def other_writer_check(
    ownership: Any, now: datetime | None, yield_windows_7d: int | None = None
) -> dict[str, Any]:
    """Whether another writer holds or took the set-point.

    ``yield_windows_7d`` is the count of yield windows in the last 7 days. The
    runner keeps only the current ``OwnershipState``, no history, so the
    diagnostics wrapper passes ``None`` today: the check then shows an open
    window (``missing``) but cannot prove the 7 days clean (``unknown``).
    """
    name = CHECK_OTHER_WRITER
    if not isinstance(ownership, Mapping) or "yield_until" not in ownership:
        return _check(name, STATUS_UNKNOWN, SRC_OWNERSHIP, reason="state_unreadable")
    until = ownership.get("yield_until")
    if until is not None and not isinstance(until, datetime):
        return _check(name, STATUS_UNKNOWN, SRC_OWNERSHIP, reason="state_unreadable")
    if until is not None and now is not None and now < until:
        return _check(
            name,
            STATUS_MISSING,
            SRC_OWNERSHIP,
            yield_window_open=True,
            yield_until=until.isoformat(),
        )
    count = yield_windows_7d
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return _check(
            name,
            STATUS_OK if count == 0 else STATUS_MISSING,
            SRC_OWNERSHIP,
            yield_window_open=False,
            yield_windows_7d=count,
        )
    return _check(
        name,
        STATUS_UNKNOWN,
        SRC_OWNERSHIP,
        reason="no_window_history",
        yield_window_open=False,
    )


def legionella_check(
    report: Any,
    now: datetime | None,
    planned_by_ems: bool | None = None,
    due_in_horizon: bool | None = None,
) -> dict[str, Any]:
    """Whether the last legionella cycle ran under EMS control.

    The tracker records per cycle whether the plan held a legionella heat-up at
    its start (attribution by plan content, not proof of causation): ``True``
    is ``ok``, ``False`` is ``missing``. ``None`` (plan state unavailable, or a
    cycle stored before attribution existed) reports ``unknown``
    (``attribution_not_recorded``).
    """
    name = CHECK_LEGIONELLA
    if not isinstance(report, Mapping) or now is None:
        return _check(name, STATUS_UNKNOWN, SRC_LEGIONELLA, reason="report_unreadable")
    raw = report.get("last_cycle")
    if raw is None:
        return _check(
            name,
            STATUS_UNKNOWN,
            SRC_LEGIONELLA,
            reason="no_cycle_completed",
            due_in_horizon=due_in_horizon,
        )
    try:
        last = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return _check(name, STATUS_UNKNOWN, SRC_LEGIONELLA, reason="report_unreadable")
    if last.tzinfo is None or now - last > LEGIONELLA_WINDOW:
        return _check(
            name,
            STATUS_UNKNOWN,
            SRC_LEGIONELLA,
            reason="no_cycle_in_window",
            last_cycle=raw,
            due_in_horizon=due_in_horizon,
        )
    evidence = {"last_cycle": raw, "due_in_horizon": due_in_horizon}
    if planned_by_ems is None:
        return _check(
            name,
            STATUS_UNKNOWN,
            SRC_LEGIONELLA,
            reason="attribution_not_recorded",
            **evidence,
        )
    status = STATUS_OK if planned_by_ems else STATUS_MISSING
    return _check(
        name, status, SRC_LEGIONELLA, planned_by_ems=planned_by_ems, **evidence
    )


def comfort_check(days: Any = None) -> dict[str, Any]:
    """Minutes below ``t_min`` over the settled days, from the shadow counters.

    ``days`` holds, per settled day, ``covered_s`` (seconds covered by accepted
    temperature samples), ``below_s`` (the part under ``t_min``) and
    ``elapsed_s`` (the day's length). ``None`` means no temperature sensor:
    unknown ``no_source``. Coverage (covered over elapsed) under
    ``COMFORT_MIN_COVERAGE`` is unknown ``insufficient_coverage``; otherwise
    ``ok`` without minutes below ``t_min`` and ``missing`` with. Counting only.
    """
    if days is None:
        return _check(CHECK_COMFORT, STATUS_UNKNOWN, "none", reason="no_source")
    covered = below = elapsed = 0.0
    count = 0
    if isinstance(days, Sequence) and not isinstance(days, str | bytes):
        for day in days:
            if not isinstance(day, Mapping):
                continue
            day_elapsed = _number(day.get("elapsed_s"))
            if day_elapsed is None or day_elapsed <= 0:
                continue
            count += 1
            elapsed += day_elapsed
            day_covered = max(0.0, _number(day.get("covered_s")) or 0.0)
            covered += day_covered
            below += min(max(0.0, _number(day.get("below_s")) or 0.0), day_covered)
    coverage = covered / elapsed if elapsed > 0 else 0.0
    evidence = {
        "settled_days": count,
        "coverage": round(coverage, 4),
        "minutes_below_t_min": round(below / 60, 1),
    }
    if coverage < COMFORT_MIN_COVERAGE:
        return _check(
            CHECK_COMFORT,
            STATUS_UNKNOWN,
            SRC_COMFORT,
            reason="insufficient_coverage",
            **evidence,
        )
    status = STATUS_OK if below <= 0 else STATUS_MISSING
    return _check(CHECK_COMFORT, status, SRC_COMFORT, **evidence)


def build_boiler_shadow_exit_checks(
    *,
    settlement_days: Any,
    write_state: Any,
    ownership: Any,
    legionella_report: Any,
    now: datetime | None,
    legionella_planned_by_ems: bool | None = None,
    legionella_due_in_horizon: bool | None = None,
    yield_windows_7d: int | None = None,
    comfort_days: Any = None,
) -> list[dict[str, Any]]:
    """The six checks, in a fixed order."""
    return [
        settled_days_check(settlement_days),
        plan_accuracy_check(settlement_days),
        setpoint_readback_check(write_state),
        other_writer_check(ownership, now, yield_windows_7d),
        legionella_check(
            legionella_report,
            now,
            legionella_planned_by_ems,
            legionella_due_in_horizon,
        ),
        comfort_check(comfort_days),
    ]
