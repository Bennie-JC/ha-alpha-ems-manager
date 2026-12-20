"""Evidence sections for a closed quarter (pure, no HA imports).

Turns a closed ``QuarterTrace`` and the committed ledger samples of that
quarter into JSON dicts for the evidence store: a ``plans`` and an
``execution`` section per day. Every value carries its label from
``value_labels``; a figure that could not be measured is ``not computed`` with
a reason, never 0. No prices and no settings are stored.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .plan_execution import QuarterTrace
from .value_labels import LABEL_MEASURED, LABEL_MODEL, not_computed

SECTION_PLANS = "plans"
SECTION_EXECUTION = "execution"
SECTION_QUARTER_HISTORY = "quarter_history"

#: Hours in one quarter: planned kW is planned kWh divided by this.
_QUARTER_H = 0.25

#: A planned charge counts as executed from this share of the plan upwards.
EXECUTION_GAP_FRACTION = 0.25


#: Minimum disagreement (kWh) between measured and SoC-implied energy that
#: counts as a mismatch: the SoC samples do not align to the quarter edges.
SOC_MISMATCH_FLOOR_KWH = 0.3
#: Share of the SoC-implied energy that is tolerated on top: AC (measured)
#: energy differs from DC (SoC) energy by the conversion loss.
SOC_MISMATCH_FRACTION = 0.35


def soc_cross_check(
    measured_kwh: float | None,
    soc_start_pct: float | None,
    soc_end_pct: float | None,
    capacity_kwh: float | None,
) -> tuple[float | None, bool | None]:
    """Return ``(soc_delta_kwh, soc_mismatch)``; charge positive.

    ``(None, None)`` when an input is missing, the capacity is not positive or
    the quarter was not measured (an unmeasured quarter is never a mismatch).
    A mismatch is a flag only; the measured value is never changed.
    """
    if (
        measured_kwh is None
        or soc_start_pct is None
        or soc_end_pct is None
        or capacity_kwh is None
        or capacity_kwh <= 0
    ):
        return None, None
    delta = (soc_end_pct - soc_start_pct) / 100.0 * capacity_kwh
    limit = max(SOC_MISMATCH_FLOOR_KWH, SOC_MISMATCH_FRACTION * abs(delta))
    return delta, abs(measured_kwh - delta) > limit


def _value(value: float | int | None, label: str, reason: str) -> dict[str, Any]:
    if value is None:
        return not_computed(reason)
    return {"value": value, "label": label}


def quarter_key(trace: QuarterTrace, tz: tzinfo) -> tuple[str, str]:
    """Return the local ISO day and ``HH:MM`` key of the quarter."""
    local = trace.slot_start.astimezone(tz)
    return local.date().isoformat(), local.strftime("%H:%M")


def plan_entry(trace: QuarterTrace, committed: Iterable[Any]) -> dict[str, Any]:
    """The ``plans`` entry: planned battery kWh and the plan as it carries it."""
    own = [c for c in committed if c.sample.slot_start == trace.slot_start]
    return {
        "planned_battery_kwh": _value(
            trace.planned_battery_kwh, LABEL_MODEL, "no_plan"
        ),
        "sources": sorted({c.sample.source for c in own}),
        "sequence": max((c.sequence for c in own), default=None),
    }


def execution_gap(trace: QuarterTrace) -> str | None:
    """Why a planned charge was not executed, or None (executed/unknown)."""
    planned = trace.planned_battery_kwh
    measured = trace.measured_battery_kwh
    if planned is None or measured is None or planned <= 0:
        return None
    if measured < 0:
        return "discharged_instead"
    if measured >= EXECUTION_GAP_FRACTION * planned:
        return None
    if trace.command_written is False:
        return "not_commanded"
    return "not_executed"


def execution_entry(trace: QuarterTrace) -> dict[str, Any]:
    """The ``execution`` entry: planned versus measured, per quarter."""
    return {
        "planned_battery_kwh": _value(
            trace.planned_battery_kwh, LABEL_MODEL, "no_plan"
        ),
        "measured_battery_kwh": _value(
            trace.measured_battery_kwh,
            LABEL_MEASURED,
            trace.measured_reason or "no_samples",
        ),
        "commanded_battery_kw": _value(
            trace.commanded_battery_kw, LABEL_MODEL, "no_command"
        ),
        "measured_battery_kw": _value(
            trace.measured_battery_kw,
            LABEL_MEASURED,
            trace.measured_reason or "no_samples",
        ),
        "measured_grid_kw": _value(
            trace.measured_grid_kw, LABEL_MEASURED, "no_grid_samples"
        ),
        "samples": trace.samples,
        "first_response_s": _value(
            trace.first_response_s, LABEL_MEASURED, "no_response"
        ),
        "execution_gap": execution_gap(trace),
    }


def history_entry(
    trace: QuarterTrace, capacity_kwh: float | None = None
) -> dict[str, Any]:
    """The ``quarter_history`` row: plain numbers, strings, bools or None.

    Every field is always present; a value that was not measured is None and
    ``measured_reason`` says why (None when measured).
    ``planned_battery_kw`` is ``planned_battery_kwh / 0.25`` (charge positive).
    """
    planned = trace.planned_battery_kwh
    soc_delta, soc_mismatch = soc_cross_check(
        trace.measured_battery_kwh,
        trace.soc_start_pct,
        trace.soc_end_pct,
        capacity_kwh,
    )
    return {
        "quarter_start": trace.slot_start.astimezone(UTC).isoformat(),
        "planned_action": trace.planned_action,
        "planned_battery_kw": None if planned is None else planned / _QUARTER_H,
        "planned_battery_kwh": planned,
        "price": trace.price,
        "measured_battery_kw": trace.measured_battery_kw,
        "measured_battery_kwh": trace.measured_battery_kwh,
        "measured_source": trace.measured_source,
        "measured_reason": trace.measured_reason
        or ("no_samples" if trace.measured_battery_kwh is None else None),
        "counter_reason": trace.counter_reason,
        "measured_coverage": trace.measured_coverage,
        "soc_start_pct": trace.soc_start_pct,
        "soc_end_pct": trace.soc_end_pct,
        "soc_delta_kwh": soc_delta,
        "soc_mismatch": soc_mismatch,
        "command_written": trace.command_written,
    }


def merge_quarter(
    existing: dict[str, Any] | None, key: str, entry: dict[str, Any]
) -> dict[str, Any]:
    """Return the day section with ``entry`` stored under ``key`` (replaces)."""
    quarters = dict((existing or {}).get("quarters") or {})
    quarters[key] = entry
    return {"quarters": dict(sorted(quarters.items()))}


NO_TRACE_REASON = "no_trace"


def no_trace_history_entry(slot_start: datetime) -> dict[str, Any]:
    """A ``quarter_history`` row for a quarter that left no closed trace."""
    return {
        "quarter_start": slot_start.astimezone(UTC).isoformat(),
        "planned_action": None,
        "planned_battery_kw": None,
        "planned_battery_kwh": None,
        "price": None,
        "measured_battery_kw": None,
        "measured_battery_kwh": None,
        "measured_source": None,
        "measured_reason": NO_TRACE_REASON,
        "counter_reason": None,
        "measured_coverage": None,
        "soc_start_pct": None,
        "soc_end_pct": None,
        "soc_delta_kwh": None,
        "soc_mismatch": None,
        "command_written": None,
    }


def missing_history_rows(
    existing: dict[str, Any] | None,
    day: str,
    tz: tzinfo,
    before: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """No-trace rows for the local quarters of ``day`` that have no row yet.

    Only quarters starting before ``before`` (all when None) are filled, and a
    key already present is never returned, so an existing row is kept.
    """
    have = (existing or {}).get("quarters") or {}
    local_day = date.fromisoformat(day)
    slot = datetime.combine(local_day, datetime.min.time(), tzinfo=tz).astimezone(UTC)
    rows: dict[str, dict[str, Any]] = {}
    while slot.astimezone(tz).date() == local_day:
        if before is not None and slot >= before:
            break
        key = slot.astimezone(tz).strftime("%H:%M")
        if key not in have and key not in rows:
            rows[key] = no_trace_history_entry(slot)
        slot += timedelta(minutes=15)
    return rows
