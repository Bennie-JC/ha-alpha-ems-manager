"""Compact, JSON-safe record of the inputs one LP run received and its plan.

``build_plan_input_record`` turns a ``Problem`` and its ``PlanResult`` into a
small versioned dict (one row per step) so the per-quarter forecasts the plan
used can be recovered later. Pure: duck-typed, no Home Assistant, no IO, the
arguments are never mutated. Non-finite numbers become ``None``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime
from typing import Any

PLAN_INPUT_SCHEMA_VERSION = 1
_DECIMALS = 4


def _num(value: Any) -> float | None:
    """Round a number to 4 decimals; None for missing or non-finite values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return round(x, _DECIMALS) if math.isfinite(x) else None


def _at(seq: Any, i: int) -> float | None:
    try:
        return _num(seq[i])
    except (TypeError, IndexError, KeyError):
        return None


def _scalar_or_list(value: Any) -> float | list[float | None] | None:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [_num(v) for v in value]
    if value is not None and hasattr(value, "__iter__") and not hasattr(value, "real"):
        return [_num(v) for v in value]
    return _num(value)


def build_plan_input_record(
    problem: Any, plan: Any, trigger: str | None, now: datetime
) -> dict[str, Any]:
    """Return the compact plan-input record (schema ``PLAN_INPUT_SCHEMA_VERSION``)."""
    plan_steps = list(getattr(plan, "steps", None) or ())
    battery = getattr(problem, "battery", None)
    rows = []
    for i, step in enumerate(plan_steps):
        rows.append(
            [
                _at(getattr(problem, "load_kwh", None), i),
                _at(getattr(problem, "pv_kwh", None), i),
                _at(getattr(problem, "import_price", None), i),
                _at(getattr(problem, "export_price", None), i),
                _num(getattr(step, "charge_ac_kwh", None)),
                _num(getattr(step, "discharge_ac_kwh", None)),
                _num(getattr(step, "soc_kwh", None)),
            ]
        )
    return {
        "v": PLAN_INPUT_SCHEMA_VERSION,
        "t": now.isoformat(),
        "trigger": None if trigger is None else str(trigger),
        "steps": len(plan_steps),
        "step_h": _num(getattr(problem, "step_h", None)),
        "soc0_kwh": _num(getattr(problem, "soc0_kwh", None)),
        "wear_eur_per_dc_kwh": _num(getattr(battery, "wear_eur_per_dc_kwh", None)),
        "hurdle_eur_kwh": _num(getattr(problem, "hurdle_eur_kwh", 0.0)),
        "hold_threshold_eur_kwh": _num(getattr(problem, "hold_threshold_eur_kwh", 0.0)),
        "min_charge_net_benefit_eur": _num(
            getattr(problem, "min_charge_net_benefit_eur", 0.0)
        ),
        "export_margin_eur_kwh": _scalar_or_list(
            getattr(problem, "export_margin_eur_kwh", 0.0)
        ),
        "rows": rows,
    }
