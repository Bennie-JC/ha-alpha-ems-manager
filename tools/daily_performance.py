#!/usr/bin/env python3
"""Planner performance for one 24 h window (17:00-17:00 Europe/Amsterdam).

Offline: reads diagnostics, recorder statistics and price files, never talks to
Home Assistant and never opens a network connection. See
``docs/DAILY_PERFORMANCE.md``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from daily_performance_lib import cost, inputs, report
from daily_performance_lib.window import build_window


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start-diagnostics", required=True)
    p.add_argument("--end-diagnostics")
    p.add_argument("--later-diagnostics", action="append", default=[])
    p.add_argument("--statistics", required=True)
    p.add_argument("--entity-map", required=True)
    p.add_argument("--prices", required=True)
    p.add_argument("--window-start", required=True)
    p.add_argument("--history", required=True)
    p.add_argument("--battery-capacity-kwh", type=float)
    return p


def _iso(dt: Any) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _capacity(diag: dict[str, Any], override: float | None) -> float | None:
    block = diag.get("battery_capacity")
    value = block.get("value_kwh") if isinstance(block, dict) else None
    if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
        return float(value)
    return override


def run(args: argparse.Namespace) -> dict[str, Any]:
    window = build_window(args.window_start)
    flags: list[str] = []
    if window.n != 96:
        flags.append(f"dst_window:{window.n}")
    start_diag = inputs.diagnostics_root(inputs.read_json(args.start_diagnostics))
    later = [
        inputs.diagnostics_root(inputs.read_json(p)) for p in args.later_diagnostics
    ]
    raw_stats = inputs.read_json(args.statistics)
    entity_map = inputs.read_json(args.entity_map)
    if not isinstance(raw_stats, dict) or not raw_stats:
        raise inputs.InputError("statistics hold no series")
    if not isinstance(entity_map, dict) or "grid_import" not in entity_map:
        raise inputs.InputError("entity map needs at least grid_import")
    imp_id = entity_map["grid_import"]
    if not inputs._rows(raw_stats, imp_id):
        raise inputs.InputError("statistics hold no grid_import rows")

    series: dict[str, list[float | None]] = {}
    for name in inputs.CUMULATIVE:
        sid = entity_map.get(name)
        if sid and inputs._rows(raw_stats, sid):
            series[name] = inputs.quarter_series(raw_stats, sid, window, name, flags)
        else:
            flags.append(f"missing_entity:{name}")
            series[name] = [None] * window.n
    pi, pe = inputs.read_prices(inputs.read_json(args.prices), window)
    gaps = sum(1 for v in (*pi, *pe) if v is None)
    if gaps:
        flags.append(f"price_gap:{gaps}")

    dates = window.local_dates()
    actual = cost.window_cost(
        series["grid_import"], series["grid_export"], pi, pe, dates
    )
    b_imp, b_exp = cost.baseline_flows(
        series["load"],
        series["pv"],
        series["grid_import"],
        series["grid_export"],
        series["battery_charge"],
        series["battery_discharge"],
        flags,
    )
    baseline = cost.window_cost(b_imp, b_exp, pi, pe, dates)
    planned = inputs.planned_from_diagnostics(start_diag, later, window, flags)

    charge, discharge = series["battery_charge"], series["battery_discharge"]
    have_battery = all(v is not None for v in (*charge, *discharge))
    throughput = (
        sum(charge) + sum(discharge) if have_battery else None  # type: ignore[arg-type]
    )
    capacity = _capacity(start_diag, args.battery_capacity_kwh)
    soc_id = entity_map.get("battery_soc")
    levels, end_level = (
        inputs.level_series(raw_stats, soc_id, window)
        if soc_id
        else ([None] * window.n, None)
    )
    start_soc = levels[0]
    end_soc = (
        end_level
        if end_level is not None
        else next((v for v in reversed(levels) if v is not None), None)
    )
    losses = None
    if have_battery and capacity and start_soc is not None and end_soc is not None:
        stored = (end_soc - start_soc) / 100.0 * capacity
        losses = sum(charge) - sum(discharge) - stored  # type: ignore[arg-type]
    elif have_battery:
        flags.append("losses_unavailable")
    rec: dict[str, Any] = {
        "schema": report.SCHEMA,
        "window_start": _iso(window.start),
        "window_end": _iso(window.end),
        "quarters": window.n,
        "planned_eur": planned["planned_eur"],
        "planned_source": planned["planned_source"],
        "planned_current_eur": planned["planned_current_eur"],
        "actual_eur": actual["total_eur"],
        "actual_netting_credit_eur": actual["netting_credit_eur"],
        "baseline_eur": baseline["total_eur"],
        "actual_minus_planned_eur": (
            None
            if planned["planned_eur"] is None
            else actual["total_eur"] - planned["planned_eur"]
        ),
        "optimum_eur": None,
        "battery_throughput_kwh": throughput,
        "battery_losses_kwh": losses,
        "quality": flags,
    }
    return rec


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        rec = run(args)
    except (inputs.InputError, ValueError) as err:
        print(f"daily_performance: {err}", file=sys.stderr)
        return 2
    report.append_history(args.history, rec)
    sys.stdout.write(report.markdown_table(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main())
