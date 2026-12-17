"""Evidence sections for a closed quarter (pure, no HA imports).

Turns a closed ``QuarterTrace`` and the committed ledger samples of that
quarter into JSON dicts for the evidence store: a ``plans`` and an
``execution`` section per day. Every value carries its label from
``value_labels``; a figure that could not be measured is ``not computed`` with
a reason, never 0. No prices and no settings are stored.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, tzinfo
from typing import Any

from .plan_execution import QuarterTrace
from .value_labels import LABEL_MEASURED, LABEL_MODEL, not_computed

SECTION_PLANS = "plans"
SECTION_EXECUTION = "execution"
SECTION_QUARTER_HISTORY = "quarter_history"

#: Hours in one quarter: planned kW is planned kWh divided by this.
_QUARTER_H = 0.25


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


def execution_entry(trace: QuarterTrace) -> dict[str, Any]:
    """The ``execution`` entry: planned versus measured, per quarter."""
    return {
        "planned_battery_kwh": _value(
            trace.planned_battery_kwh, LABEL_MODEL, "no_plan"
        ),
        "measured_battery_kwh": _value(
            trace.measured_battery_kwh, LABEL_MEASURED, "no_samples"
        ),
        "commanded_battery_kw": _value(
            trace.commanded_battery_kw, LABEL_MODEL, "no_command"
        ),
        "measured_battery_kw": _value(
            trace.measured_battery_kw, LABEL_MEASURED, "no_samples"
        ),
        "measured_grid_kw": _value(
            trace.measured_grid_kw, LABEL_MEASURED, "no_grid_samples"
        ),
        "samples": trace.samples,
        "first_response_s": _value(
            trace.first_response_s, LABEL_MEASURED, "no_response"
        ),
    }


def history_entry(trace: QuarterTrace) -> dict[str, Any]:
    """The ``quarter_history`` row: plain numbers, strings, bools or None.

    Every field is always present; a value that was not measured is None.
    ``planned_battery_kw`` is ``planned_battery_kwh / 0.25`` (charge positive).
    """
    planned = trace.planned_battery_kwh
    return {
        "quarter_start": trace.slot_start.astimezone(UTC).isoformat(),
        "planned_action": trace.planned_action,
        "planned_battery_kw": None if planned is None else planned / _QUARTER_H,
        "planned_battery_kwh": planned,
        "price": trace.price,
        "measured_battery_kw": trace.measured_battery_kw,
        "measured_battery_kwh": trace.measured_battery_kwh,
        "soc_start_pct": trace.soc_start_pct,
        "soc_end_pct": trace.soc_end_pct,
        "command_written": trace.command_written,
    }


def merge_quarter(
    existing: dict[str, Any] | None, key: str, entry: dict[str, Any]
) -> dict[str, Any]:
    """Return the day section with ``entry`` stored under ``key`` (replaces)."""
    quarters = dict((existing or {}).get("quarters") or {})
    quarters[key] = entry
    return {"quarters": dict(sorted(quarters.items()))}
