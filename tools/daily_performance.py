#!/usr/bin/env python3
"""Planner performance for one 24 h window (17:00-17:00 Europe/Amsterdam).

Offline: reads diagnostics, recorder statistics and price files, never talks to
Home Assistant and never opens a network connection. See
``docs/DAILY_PERFORMANCE.md``.

The plan snapshot defaults to 16:30 local, 30 min before the window start; the
offset from 17:00 is stated in the output.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from daily_performance_lib import (
    assumptions,
    cost,
    inputs,
    optimum,
    report,
    snapshots,
)
from daily_performance_lib.window import STEP_H, TZ, build_window

_EPILOG = """\
Two modes, chosen by the arguments.

Legacy mode: --start-diagnostics, with --statistics, --entity-map, --prices,
--window-start and --history all required. Appends a JSON line to --history.

Snapshot mode (no --start-diagnostics):
  --snapshot-dir DIR     files plan_<ISO>.json and current_<ISO>.json (newest of
                         each), OR both --plan-snapshot FILE and
                         --current-snapshot FILE (diagnostics JSON)
  --snapshot-time ISO    required; when the snapshot was taken (ISO with offset;
                         a naive value means Europe/Amsterdam)
  --plan-snapshot-time ISO  optional; default 16:30 local (before the 17:00
                         window start) on the day of the plan's
                         plan_meta.generated_at
  --report-out FILE      required; the markdown report
  --chart-out FILE       required; chart data JSON (per day: actual, baseline,
                         plain, planned, optimum, missed)
  --statistics/--entity-map/--prices  optional, all three or none; none means
                         no hindsight optimum (flag optimum_skipped_no_inputs)
                         Gaps in the optimum inputs: up to 2 consecutive missing
                         quarters are filled (prices carry the previous value
                         forward, load and PV interpolate linearly, window edges
                         take the nearest value) and flagged gaps_filled:<n>; a
                         longer gap or more than 8 missing values in total gives
                         optimum_status incomplete_data
  --window-start         default 17:00 local on the day of the plan snapshot
  --history FILE         optional finance day rows (JSON or JSON lines); default:
                         finance_days of the current snapshot
A plan generated after --snapshot-time is refused (exit 2, plan_after_snapshot).
A plan snapshot without plan_meta.generated_at is flagged plan_time_unknown.
Every time is printed as local time with zone name and UTC offset.
"""

_LEGACY_REQUIRED = (
    "statistics",
    "entity_map",
    "prices",
    "window_start",
    "history",
)
_SNAPSHOT_ONLY = (
    "snapshot_dir",
    "plan_snapshot",
    "current_snapshot",
    "snapshot_time",
    "plan_snapshot_time",
    "report_out",
    "chart_out",
)


def _opt(name: str) -> str:
    return "--" + name.replace("_", "-")


def validate_args(args: argparse.Namespace) -> str:
    """Return ``"legacy"`` or ``"snapshot"``; exit 2 with a message when invalid."""

    def fail(message: str) -> None:
        print(f"daily_performance: {message}", file=sys.stderr)
        raise SystemExit(2)

    given = [n for n in _SNAPSHOT_ONLY if getattr(args, n)]
    if args.start_diagnostics:
        if given:
            fail(
                "--start-diagnostics cannot be combined with "
                + ", ".join(_opt(n) for n in given)
            )
        missing = [n for n in _LEGACY_REQUIRED if not getattr(args, n)]
        if missing:
            fail("legacy mode requires " + ", ".join(_opt(n) for n in missing))
        return "legacy"
    if not given:
        fail("give --start-diagnostics (legacy) or --snapshot-dir (snapshot mode)")
    if args.snapshot_dir and (args.plan_snapshot or args.current_snapshot):
        fail(
            "--snapshot-dir cannot be combined with --plan-snapshot/--current-snapshot"
        )
    if not args.snapshot_dir and bool(args.plan_snapshot) != bool(
        args.current_snapshot
    ):
        fail("--plan-snapshot and --current-snapshot must be given together")
    if not args.snapshot_dir and not args.plan_snapshot:
        fail("snapshot mode needs --snapshot-dir or --plan-snapshot/--current-snapshot")
    missing = [
        n for n in ("snapshot_time", "report_out", "chart_out") if not getattr(args, n)
    ]
    if missing:
        fail("snapshot mode requires " + ", ".join(_opt(n) for n in missing))
    group = [getattr(args, n) for n in ("statistics", "entity_map", "prices")]
    if any(group) and not all(group):
        fail("--statistics, --entity-map and --prices must be given together")
    for name in ("snapshot_time", "plan_snapshot_time", "window_start"):
        value = getattr(args, name)
        if value:
            try:
                snapshots.parse_local(value)
            except ValueError:
                fail(f"{_opt(name)} is not an ISO time: {value!r}")
    return "snapshot"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--start-diagnostics")
    p.add_argument("--end-diagnostics")
    p.add_argument("--later-diagnostics", action="append", default=[])
    p.add_argument("--statistics")
    p.add_argument("--entity-map")
    p.add_argument("--prices")
    p.add_argument("--window-start")
    p.add_argument("--history")
    p.add_argument("--snapshot-dir")
    p.add_argument("--plan-snapshot")
    p.add_argument("--current-snapshot")
    p.add_argument("--snapshot-time")
    p.add_argument("--plan-snapshot-time")
    p.add_argument("--report-out")
    p.add_argument("--chart-out")
    p.add_argument("--battery-capacity-kwh", type=float)
    p.add_argument("--battery-spec")
    p.add_argument("--wear-eur-per-dc-kwh", type=float)
    p.add_argument("--round-trip-percent", type=float)
    p.add_argument("--sensitivity-round-trip-percent", type=float)
    p.add_argument(
        "--allow-mismatch",
        action="store_true",
        help=(
            "continue on an assumption mismatch between results (flag "
            "assumption_mismatch) and on an optimum worse than the actual on "
            "the same basis (flag optimum_worse_than_actual, no exit 2)"
        ),
    )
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


def _add_basis(
    rec, series, pi, pe, dates, assume, opt_import, opt_export, opt_dc
):  # fmt: skip
    """Actual and optimum on one basis: clamped export price, netting, wear."""
    if opt_import is None or opt_export is None or opt_dc is None:
        return
    pe_c = [
        None if i is None or e is None else min(e, i)
        for i, e in zip(pi, pe, strict=True)
    ]
    imp, exp = series["grid_import"], series["grid_export"]
    act = cost.window_cost(imp, exp, pi, pe_c, dates)
    low = cost.window_cost(opt_import, opt_export, pi, pe_c, dates)
    rate = assume["wear_eur_per_dc_kwh"]
    discharge = series["battery_discharge"]
    have_battery = all(v is not None for v in discharge)
    actual_dc = sum(discharge) if have_battery else 0.0  # type: ignore[arg-type]
    wear_actual = rate * actual_dc
    wear_opt = rate * opt_dc
    rec["actual_basis_cash_eur"] = act["cash_eur"]
    rec["actual_basis_netting_eur"] = act["netting_credit_eur"]
    rec["optimum_basis_cash_eur"] = low["cash_eur"]
    rec["optimum_basis_netting_eur"] = low["netting_credit_eur"]
    rec["wear_actual_eur"] = wear_actual
    rec["wear_opt_eur"] = wear_opt
    rec["actual_basis_eur"] = act["total_eur"] + wear_actual
    rec["optimum_basis_eur"] = low["total_eur"] + wear_opt


OPTIMUM_TOLERANCE_EUR = 0.01


def _check_optimum_not_worse(rec, flags) -> None:
    """Flag a hindsight optimum that costs more than the actual (same basis)."""
    actual = rec.get("actual_basis_eur")
    optimum_basis = rec.get("optimum_basis_eur")
    if actual is None or optimum_basis is None:
        return
    if optimum_basis <= actual + OPTIMUM_TOLERANCE_EUR:
        return
    flags.append("optimum_worse_than_actual")
    rec["_check_error"] = (
        f"optimum_worse_than_actual: optimum {optimum_basis:.4f} EUR is above "
        f"actual {actual:.4f} EUR on the same basis (tolerance "
        f"{OPTIMUM_TOLERANCE_EUR} EUR); "
        f"cash actual {rec['actual_basis_cash_eur']:.4f} / optimum "
        f"{rec['optimum_basis_cash_eur']:.4f}, "
        f"netting credit actual {rec['actual_basis_netting_eur']:.4f} / optimum "
        f"{rec['optimum_basis_netting_eur']:.4f}, "
        f"wear actual {rec['wear_actual_eur']:.4f} / optimum "
        f"{rec['wear_opt_eur']:.4f}"
    )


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
    opt_import = out.pop("_opt_import", None)
    opt_export = out.pop("_opt_export", None)
    opt_dc = out.pop("_opt_dc", None)
    labels = out.pop("_labels", None)
    rec.update(out)
    rec["optimum_eur"] = out["optimum_eur"]
    if out["optimum_status"] != "ok":
        return
    if actual["netting_active"]:
        flags.append("optimum_netting_approximation")
    _add_basis(
        rec,
        series,
        pi,
        pe,
        window.local_dates(),
        assume,
        opt_import,
        opt_export,
        opt_dc,
    )
    _check_optimum_not_worse(rec, flags)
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


def run_snapshot(args: argparse.Namespace) -> int:
    """Snapshot mode: table and chart data from the snapshot directory."""
    if args.snapshot_dir:
        plan_path = snapshots.newest(args.snapshot_dir, "plan")
        current_path = snapshots.newest(args.snapshot_dir, "current")
    else:
        plan_path, current_path = Path(args.plan_snapshot), Path(args.current_snapshot)
    plan_diag = inputs.diagnostics_root(inputs.read_json(str(plan_path)))
    current = inputs.diagnostics_root(inputs.read_json(str(current_path)))
    flags: list[str] = []
    times = snapshots.resolve_times(
        plan_diag,
        args.snapshot_time,
        args.plan_snapshot_time,
        args.window_start,
        flags,
    )
    rows = snapshots.finance_rows(current, args.history)
    reasons = snapshots.finance_reasons(current)
    if not rows:
        flags.append("no_sealed_days")
    spec_file = inputs.read_json(args.battery_spec) if args.battery_spec else {}
    if not isinstance(spec_file, dict):
        raise inputs.InputError("battery spec must be a JSON object")
    assume = assumptions.resolve_assumptions(
        plan_diag,
        {
            "round_trip_percent": args.round_trip_percent,
            "wear_eur_per_dc_kwh": args.wear_eur_per_dc_kwh,
        },
        spec_file,
    )
    flags.extend(assume.pop("flags"))
    window_note = None
    window_optimum = None
    window_row = None
    rec_error = None
    if args.statistics:
        args.start_diagnostics = str(plan_path)
        args.later_diagnostics = [str(current_path)]
        args.window_start = times["window_start"]
        rec = run(args)
        rec_error = rec.get("_check_error")
        flags.extend(f for f in rec["quality"] if f not in flags)
        opt = rec.get("optimum_eur")
        if rec.get("optimum_status") == "ok" and opt is not None:
            day = snapshots.parse_local(rec["window_start"]).astimezone(TZ).date()
            window_optimum = (day.isoformat(), opt)
        if rec.get("actual_eur") is not None:
            window_row = {
                "date": snapshots.parse_local(rec["window_start"])
                .astimezone(TZ)
                .date()
                .isoformat(),
                "window_start": rec["window_start"],
                "window_end": rec["window_end"],
                "quarters": rec["quarters"],
                "source": "statistics",
                "actual_net_cost_eur": rec["actual_eur"],
                "cost_without_battery_eur": rec.get("baseline_eur"),
                "planned_net_cost_eur": rec.get("planned_eur"),
            }
        window_note = report.markdown_table(rec)
        optimum_line = f"Optimum status: {rec.get('optimum_status')}"
    else:
        flags.append("optimum_skipped_no_inputs")
        flags.append(
            "window_actual_unavailable:missing "
            + ", ".join(_opt(n) for n in ("statistics", "entity_map", "prices"))
        )
        optimum_line = "Optimum status: skipped (no statistics, entity map, prices)"
    text = snapshots.table(
        rows, times, assume, flags, optimum_line, reasons, window_row
    )
    if window_note:
        text += "\nWindow detail:\n\n" + window_note
    chart = snapshots.chart_data(rows, times, window_optimum, window_row)
    chart["quality"] = flags
    Path(args.report_out).write_text(text, encoding="utf-8")
    Path(args.chart_out).write_text(
        json.dumps(chart, sort_keys=True, indent=1) + "\n", encoding="utf-8"
    )
    sys.stdout.write(text)
    return _check_exit(args, rec_error)


def _check_exit(args: argparse.Namespace, error: str | None) -> int:
    """Exit 2 with the check message unless --allow-mismatch downgrades it."""
    if error and not args.allow_mismatch:
        print(f"daily_performance: {error}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    mode = validate_args(args)
    if mode == "snapshot":
        try:
            return run_snapshot(args)
        except (inputs.InputError, ValueError, OSError) as err:
            print(f"daily_performance: {err}", file=sys.stderr)
            return 2
    try:
        rec = run(args)
    except (inputs.InputError, ValueError) as err:
        print(f"daily_performance: {err}", file=sys.stderr)
        return 2
    check_error = rec.get("_check_error")
    for key in [k for k in rec if k.startswith("_")]:
        del rec[key]
    report.append_history(args.history, rec)
    sys.stdout.write(report.markdown_table(rec))
    return _check_exit(args, check_error)


if __name__ == "__main__":
    sys.exit(main())
