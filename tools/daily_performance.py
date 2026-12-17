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

from daily_performance_lib import assumptions, cost, inputs, optimum, report
from daily_performance_lib.window import STEP_H, build_window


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
    p.add_argument("--battery-spec")
    p.add_argument("--wear-eur-per-dc-kwh", type=float)
    p.add_argument("--round-trip-percent", type=float)
    p.add_argument("--sensitivity-round-trip-percent", type=float)
    p.add_argument("--allow-mismatch", action="store_true")
    p.add_argument("--max-charge-kw", type=float)
    p.add_argument("--max-discharge-kw", type=float)
    p.add_argument("--terminal-value", type=float)
    p.add_argument("--no-export", action="store_true")
    p.add_argument("--no-grid-charge", action="store_true")
    p.add_argument("--start-soc-percent", type=float)
    p.add_argument("--end-soc-percent", type=float)
    p.add_argument("--time-limit-s", type=float)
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
    spec_file = inputs.read_json(args.battery_spec) if args.battery_spec else {}
    if not isinstance(spec_file, dict):
        raise inputs.InputError("battery spec must be a JSON object")
    for name in ("round_trip_percent", "sensitivity_round_trip_percent"):
        given = getattr(args, name)
        if given is not None and not 0.0 < given <= 100.0:
            raise inputs.InputError(f"--{name.replace('_', '-')} must be in (0, 100]")
    assume = assumptions.resolve_assumptions(
        start_diag,
        {
            "round_trip_percent": args.round_trip_percent,
            "wear_eur_per_dc_kwh": args.wear_eur_per_dc_kwh,
        },
        spec_file,
    )
    flags.extend(assume.pop("flags"))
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
        "_capacity": capacity,
        "_end_soc": end_soc,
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
        "round_trip_source": assume["round_trip_source"],
        "wear_source": assume["wear_source"],
        "assumptions": assume,
        "quality": flags,
    }
    main_echo = assumptions.echo(assume)
    echoes = {name: dict(main_echo) for name in ("planned", "actual", "baseline")}
    _add_optimum(
        rec, args, start_diag, spec_file, assume, series, levels, pi, pe, window,
        actual, flags,
    )  # fmt: skip
    opt_echo = rec.pop("assumptions_optimum", None)
    if opt_echo is not None:
        echoes["optimum"] = opt_echo
    rec["result_assumptions"] = echoes
    differing = assumptions.mismatches(echoes)
    if differing:
        if not args.allow_mismatch:
            raise inputs.InputError(
                "assumption mismatch between results: " + ", ".join(differing)
            )
        flags.append("assumption_mismatch")
    return rec


def _reserve(diag: dict[str, Any]) -> Any:
    return diag.get("emergency_reserve")


def _add_optimum(
    rec, args, start_diag, spec_file, assume, series, levels, pi, pe, window, actual,
    flags,
):  # fmt: skip
    """Hindsight optimum fields; never raises for missing optional inputs."""
    if args.end_diagnostics:
        end_diag = inputs.diagnostics_root(inputs.read_json(args.end_diagnostics))
        floors = [
            (r.get("write_floor_percent") if isinstance(r, dict) else None)
            for r in (_reserve(start_diag), _reserve(end_diag))
        ]
        if floors[0] != floors[1]:
            flags.append("reserve_changed_in_window")
    charge, discharge = series["battery_charge"], series["battery_discharge"]
    have_battery = all(v is not None for v in (*charge, *discharge))
    soc_start = args.start_soc_percent
    soc_end = args.end_soc_percent
    if soc_start is None:
        soc_start = levels[0]
    if soc_end is None:
        soc_end = rec["_end_soc"]
    plan_rows = {
        inputs.parse_instant(r["start"]).timestamp(): r
        for r in inputs.plan_series_rows(start_diag)
    }

    def solve(round_trip: float | None) -> dict[str, Any]:
        return optimum.compute_optimum(
            window=window,
            import_price=pi,
            export_price=pe,
            load_kwh=series["load"],
            pv_kwh=series["pv"],
            capacity_kwh=rec["_capacity"],
            spec_file=spec_file,
            overrides={
                "wear_eur_per_dc_kwh": assume["wear_eur_per_dc_kwh"],
                "max_charge_kw": args.max_charge_kw,
                "max_discharge_kw": args.max_discharge_kw,
            },
            reserve=_reserve(start_diag),
            start_soc_percent=soc_start,
            end_soc_percent=soc_end,
            terminal_value=args.terminal_value,
            no_export=args.no_export,
            no_grid_charge=args.no_grid_charge,
            actual_dc_discharge_kwh=sum(discharge) if have_battery else None,
            actual_cash=cost.quarter_cash(
                series["grid_import"], series["grid_export"], pi, pe
            ),
            soc_percent=levels,
            actual_load_kw=[None if v is None else v / STEP_H for v in series["load"]],
            plan_rows=plan_rows,
            time_limit_s=args.time_limit_s,
            round_trip_percent=round_trip,
        )

    try:
        out = solve(assume["round_trip_percent"])
    except ImportError:  # the integration package cannot be imported
        flags.append("optimum_unavailable")
        rec["optimum_status"] = "package_unavailable"
        return
    if args.sensitivity_round_trip_percent is not None:
        rec["sensitivity"] = _sensitivity(
            solve, args.sensitivity_round_trip_percent, rec, assume
        )
    flags.extend(out.pop("_flags"))
    if out.get("assumptions") is not None:
        rec["assumptions_optimum"] = out.pop("assumptions")
    opt_cash = out.pop("_opt_cash", None)
    labels = out.pop("_labels", None)
    rec.update(out)
    rec["optimum_eur"] = out["optimum_eur"]
    if out["optimum_status"] != "ok":
        return
    if actual["netting_active"]:
        flags.append("optimum_netting_approximation")
    opt_eur = out["optimum_eur"]
    rec["actual_minus_optimum_eur"] = rec["actual_eur"] - opt_eur
    rec["actual_gap_pct_of_saving"] = optimum.gap_percent(
        rec["actual_minus_optimum_eur"], rec["baseline_eur"], opt_eur, flags
    )
    planned = rec["planned_eur"]
    rec["planned_gap_pct_of_saving"] = optimum.gap_percent(
        None if planned is None else planned - opt_eur,
        rec["baseline_eur"],
        opt_eur,
        flags,
    )
    rec["top_missed_quarters"] = optimum.top_missed(
        cost.quarter_cash(series["grid_import"], series["grid_export"], pi, pe),
        opt_cash,
        window,
        labels,
    )


def _sensitivity(solve, round_trip, rec, assume) -> dict[str, Any]:
    """Separate, labelled optimum under a meter-derived round trip."""
    out = solve(round_trip)
    out.pop("_flags", None)
    ok = out["optimum_status"] == "ok"
    return {
        "label": "sensitivity",
        "round_trip_percent": round_trip,
        "round_trip_source": "cli_sensitivity",
        "wear_eur_per_dc_kwh": assume["wear_eur_per_dc_kwh"],
        "wear_source": assume["wear_source"],
        "optimum_status": out["optimum_status"],
        "optimum_eur": out["optimum_eur"],
        "actual_minus_optimum_eur": (
            rec["actual_eur"] - out["optimum_eur"] if ok else None
        ),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        rec = run(args)
    except (inputs.InputError, ValueError) as err:
        print(f"daily_performance: {err}", file=sys.stderr)
        return 2
    for key in [k for k in rec if k.startswith("_")]:
        del rec[key]
    report.append_history(args.history, rec)
    sys.stdout.write(report.markdown_table(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main())
