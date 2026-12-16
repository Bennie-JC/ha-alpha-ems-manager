"""Readers for the file inputs (diagnostics, statistics, prices).

The recorder export shape is assumed to be ``{statistic_id: [{start, sum |
change | state}]}``; the whole mapping lives in :func:`quarter_series` and
:func:`level_series` so a different export only touches this module.
"""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path
from typing import Any

from .window import Window, parse_instant

CUMULATIVE = (
    "grid_import",
    "grid_export",
    "battery_charge",
    "battery_discharge",
    "pv",
    "load",
)
OPTIONAL_CUMULATIVE = (
    "grid_export",
    "battery_charge",
    "battery_discharge",
    "pv",
    "load",
)


class InputError(Exception):
    """Unusable input: the CLI exits non-zero."""


def read_json(path: str | Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise InputError(f"cannot read {path}: {err}") from err


def _rows(raw: Any, statistic_id: str) -> list[dict[str, Any]]:
    rows = raw.get(statistic_id) if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and "start" in r]


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _resolution_seconds(starts: list[float]) -> float:
    gaps = [b - a for a, b in pairwise(starts) if b > a]
    return min(gaps) if gaps else 900.0


def quarter_series(
    raw: Any, statistic_id: str, window: Window, name: str, flags: list[str]
) -> list[float | None]:
    """Per-quarter energy deltas (kWh) of one cumulative statistic.

    ``change`` is used when a row has it, else the delta of ``sum`` (or
    ``state``) against the row one period earlier. Hourly rows are spread
    evenly over their four quarters. Missing quarters stay ``None`` and are
    reported, never filled.
    """
    rows = _rows(raw, statistic_id)
    by_start: dict[float, dict[str, Any]] = {}
    for row in rows:
        by_start[parse_instant(row["start"]).timestamp()] = row
    res = _resolution_seconds(sorted(by_start))
    hourly = res >= 3600.0
    if hourly:
        flags.append(f"resolution_hourly:{name}")
    out: list[float | None] = []
    negative = 0
    for q in window.quarters:
        ts = q.timestamp()
        row_ts = ts - (ts % 3600.0) if hourly else ts
        row = by_start.get(row_ts)
        value: float | None = None
        if row is not None:
            value = _num(row.get("change"))
            if value is None:
                cur = _num(row.get("sum", row.get("state")))
                prev_row = by_start.get(row_ts - (3600.0 if hourly else 900.0))
                prev = (
                    None
                    if prev_row is None
                    else _num(prev_row.get("sum", prev_row.get("state")))
                )
                if cur is not None and prev is not None:
                    value = cur - prev
            if value is not None and value < 0:
                negative += 1
                value = None
            elif value is not None and hourly:
                value /= 4.0
        out.append(value)
    gaps = sum(1 for v in out if v is None) - negative
    if gaps:
        flags.append(f"statistics_gap:{name}:{gaps}")
    if negative:
        flags.append(f"negative_delta:{name}:{negative}")
    return out


def level_series(
    raw: Any, statistic_id: str, window: Window
) -> tuple[list[float | None], float | None]:
    """Per-quarter level (``state``) of a statistic and the level at window end."""
    by_start: dict[float, float | None] = {}
    for row in _rows(raw, statistic_id):
        by_start[parse_instant(row["start"]).timestamp()] = _num(row.get("state"))
    levels = [by_start.get(q.timestamp()) for q in window.quarters]
    return levels, by_start.get(window.end.timestamp())


def read_prices(
    raw: Any, window: Window
) -> tuple[list[float | None], list[float | None]]:
    """Import and export price per quarter from rows of start and both prices."""
    if not isinstance(raw, list):
        raise InputError("prices file must hold a list of rows")
    imp: dict[float, float | None] = {}
    exp: dict[float, float | None] = {}
    for row in raw:
        if not isinstance(row, dict) or "start" not in row:
            continue
        ts = parse_instant(row["start"]).timestamp()
        imp[ts] = _num(row.get("import_eur_kwh"))
        exp[ts] = _num(row.get("export_eur_kwh"))
    return (
        [imp.get(q.timestamp()) for q in window.quarters],
        [exp.get(q.timestamp()) for q in window.quarters],
    )


def diagnostics_root(raw: Any) -> dict[str, Any]:
    """The diagnostics dict, also when wrapped in a ``data`` envelope."""
    if (
        isinstance(raw, dict)
        and isinstance(raw.get("data"), dict)
        and "insight" not in raw
    ):
        raw = raw["data"]
    if not isinstance(raw, dict):
        raise InputError("diagnostics must be a JSON object")
    return raw


def plan_series_rows(diag: dict[str, Any]) -> list[dict[str, Any]]:
    rows = diag.get("lp_plan_series")
    if isinstance(rows, dict):
        rows = rows.get("rows", rows.get("series"))
    return (
        [r for r in rows if isinstance(r, dict) and "start" in r]
        if isinstance(rows, list)
        else []
    )


def row_cost_eur(row: dict[str, Any]) -> float | None:
    """Cash cost of one ``lp_plan_series`` quarter (kW x 0.25 h x price)."""
    vals = [
        _num(row.get(k))
        for k in ("import_kw", "export_kw", "import_price", "export_price")
    ]
    if any(v is None for v in vals):
        return None
    ikw, ekw, ip, ep = vals  # type: ignore[misc]
    return ikw * 0.25 * ip - ekw * 0.25 * ep


def planned_from_diagnostics(
    start_diag: dict[str, Any],
    later: list[dict[str, Any]],
    window: Window,
    flags: list[str],
) -> dict[str, Any]:
    """PLANNED cost: ``plan_net_cost_eur`` or the summed ``lp_plan_series`` quarters."""
    insight = start_diag.get("insight")
    planned = (
        _num(insight.get("plan_net_cost_eur")) if isinstance(insight, dict) else None
    )
    source = "plan_net_cost_eur"
    rows = plan_series_rows(start_diag)
    if planned is None:
        source = "lp_plan_series"
        starts = {q.timestamp() for q in window.quarters}
        costs = [
            row_cost_eur(r)
            for r in rows
            if parse_instant(r["start"]).timestamp() in starts
        ]
        costs = [c for c in costs if c is not None]
        if costs:
            planned = sum(costs)
        else:
            source = None
            flags.append("planned_unavailable")
    current = _current_plan_sum(start_diag, later, window)
    return {
        "planned_eur": planned,
        "planned_source": source,
        "planned_current_eur": current,
    }


def _current_plan_sum(
    start_diag: dict[str, Any], later: list[dict[str, Any]], window: Window
) -> float | None:
    """Sum per quarter of the newest plan that already existed at that quarter."""
    if not later:
        return None
    plans: list[tuple[float, dict[float, float]]] = []
    for diag in [start_diag, *later]:
        costs: dict[float, float] = {}
        for r in plan_series_rows(diag):
            c = row_cost_eur(r)
            if c is not None:
                costs[parse_instant(r["start"]).timestamp()] = c
        if costs:
            plans.append((min(costs), costs))
    total = 0.0
    seen = False
    for q in window.quarters:
        ts = q.timestamp()
        usable = [p for p in plans if p[0] <= ts and ts in p[1]]
        if usable:
            total += max(usable, key=lambda p: p[0])[1][ts]
            seen = True
    return total if seen else None
