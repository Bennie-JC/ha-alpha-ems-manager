"""Compact, JSON-safe record of the inputs one LP run received and its plan.

``build_plan_input_record`` turns a ``Problem`` and its ``PlanResult`` into a
small versioned dict (one row per step) so the per-quarter forecasts the plan
used can be recovered later. Pure: duck-typed, no Home Assistant, no IO, the
arguments are never mutated. Non-finite numbers become ``None``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

PLAN_INPUT_SCHEMA_VERSION = 2
_DECIMALS = 4

# Row layout. The first 7 columns are the v1 layout; v2 appends the last 3.
COLUMNS: tuple[str, ...] = (
    "load",
    "pv",
    "import",
    "export",
    "charge",
    "discharge",
    "soc",
    "market_price",
    "price_estimated",
    "temperature_c",
)
_V1_COLUMNS = 7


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


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _flag(seq: Any, i: int) -> int | None:
    """1 or 0 for a boolean entry, None when missing."""
    try:
        v = seq[i]
    except (TypeError, IndexError, KeyError):
        return None
    if v is None:
        return None
    return 1 if v else 0


def row_value(record: Any, row: Any, name: str) -> Any:
    """Return the named column of a row; None for a v1 row or unknown name."""
    cols = record.get("columns") if hasattr(record, "get") else None
    names = tuple(cols) if isinstance(cols, (list, tuple)) else COLUMNS[:_V1_COLUMNS]
    try:
        return row[names.index(name)]
    except (ValueError, IndexError, TypeError):
        return None


def estimated_for(
    records: Sequence[Any], quarter_start: datetime
) -> tuple[int | None, str | None]:
    """``(price_estimated, reason)`` of a quarter from the plan-input archive.

    Uses the newest record whose ``start`` is at or before ``quarter_start`` and
    whose steps cover it, and reads its ``price_estimated`` cell. ``(None,
    reason)`` with ``no_plan_input_record``, ``plan_input_v1`` or ``no_flag``;
    a ``null`` is never treated as published. Pure, no IO.
    """
    best: tuple[datetime, Any, int] | None = None
    v1 = False
    for record in records or ():
        if not hasattr(record, "get"):
            continue
        try:
            start = datetime.fromisoformat(str(record.get("start")))
            step_h = float(record.get("step_h"))
            steps = int(record.get("steps"))
            if start.tzinfo is None or not step_h > 0:
                continue
            offset = (quarter_start - start).total_seconds() / 3600.0 / step_h
        except (TypeError, ValueError):
            if record.get("start") is None and record.get("columns") is None:
                v1 = True
            continue
        index = round(offset)
        if abs(offset - index) > 1e-6 or index < 0 or index >= steps:
            continue
        if best is None or start >= best[0]:
            best = (start, record, index)
    if best is None:
        return None, "plan_input_v1" if v1 else "no_plan_input_record"
    _, record, index = best
    rows = record.get("rows")
    try:
        row = rows[best[2]]
    except (TypeError, IndexError, KeyError):
        return None, "no_plan_input_record"
    cols = record.get("columns")
    if not isinstance(cols, (list, tuple)) or "price_estimated" not in cols:
        return None, "plan_input_v1"
    value = _flag(row, tuple(cols).index("price_estimated")) if row else None
    if value is None:
        return None, "no_flag"
    return value, None


def build_plan_input_record(
    problem: Any,
    plan: Any,
    trigger: str | None,
    now: datetime,
    extras: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the compact plan-input record (schema ``PLAN_INPUT_SCHEMA_VERSION``).

    ``extras`` may carry ``start``, ``market_price``, ``price_estimated``,
    ``temperature_c``, ``temperature_reason`` and ``temperature_source``.
    """
    extras = extras or {}
    market = extras.get("market_price")
    estimated = extras.get("price_estimated")
    temperature = extras.get("temperature_c")
    step_list = list(getattr(plan, "steps", None) or ())
    battery = getattr(problem, "battery", None)
    rows = []
    for i, step in enumerate(step_list):
        rows.append(
            [
                _at(getattr(problem, "load_kwh", None), i),
                _at(getattr(problem, "pv_kwh", None), i),
                _at(getattr(problem, "import_price", None), i),
                _at(getattr(problem, "export_price", None), i),
                _num(getattr(step, "charge_ac_kwh", None)),
                _num(getattr(step, "discharge_ac_kwh", None)),
                _num(getattr(step, "soc_kwh", None)),
                _at(market, i),
                _flag(estimated, i),
                _at(temperature, i),
            ]
        )
    return {
        "v": PLAN_INPUT_SCHEMA_VERSION,
        "t": now.isoformat(),
        "trigger": None if trigger is None else str(trigger),
        "start": None if extras.get("start") is None else str(extras["start"]),
        "columns": list(COLUMNS),
        "temperature_reason": _text(extras.get("temperature_reason")),
        "temperature_source": _text(extras.get("temperature_source")),
        "steps": len(step_list),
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
