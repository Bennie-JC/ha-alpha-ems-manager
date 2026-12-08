"""CLI: ``python -m twin.run --data synthetic --year 2025 --scenario 2027 --out results/x/``."""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import replace
from pathlib import Path

import pandas as pd

from .battery import BatteryParams
from .loaders import load_data
from .simulator import simulate
from .strategies import NoBattery, PerfectForesightLP, SelfConsumption
from .tariff import TariffParams

STRATEGY_NAMES = ("no_battery", "self_consumption", "perfect_foresight_lp", "current_integration")


def build_strategy(name, frame, tariff, battery, args):
    if name == "no_battery":
        return NoBattery()
    if name == "self_consumption":
        return SelfConsumption()
    if name == "perfect_foresight_lp":
        window = args.lp_window_days * 96 if args.lp_window_days else None
        commit = args.lp_commit_days * 96 if args.lp_commit_days else None
        return PerfectForesightLP(frame, tariff, battery, window_steps=window, commit_steps=commit, binary=args.lp_binary)
    if name == "current_integration":
        from .strategies import current_dp

        return current_dp.from_args(args)
    raise SystemExit(f"unknown strategy {name!r}; choose from {', '.join(STRATEGY_NAMES)}")


def markdown_table(summary: dict) -> str:
    head = "| Strategy | Net cost € | Degradation € | Total € | Savings vs no_battery € | Import kWh | Export kWh | Cycles |"
    rows = [head, "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, s in summary["strategies"].items():
        rows.append(
            f"| {name} | {s['net_cost_eur']:.2f} | {s['degradation_eur']:.2f} | {s['total_cost_eur']:.2f} | "
            f"{s['savings_vs_no_battery_eur']:.2f} | {s['import_kwh']:.1f} | {s['export_kwh']:.1f} | {s['cycles']:.1f} |"
        )
    return "\n".join(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m twin.run")
    ap.add_argument("--data", default="synthetic", choices=["synthetic", "ha-stats", "ha-history"])
    ap.add_argument("--file", help="HA CSV export (ha-stats / ha-history)")
    ap.add_argument("--mapping", help="YAML/JSON entity mapping (ha-stats / ha-history)")
    ap.add_argument("--year", type=int, default=2025)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--kwp", type=float, default=5.0)
    ap.add_argument("--annual-load-kwh", type=float, default=3500.0)
    ap.add_argument("--scenario", default="2027", choices=["2026", "2027"])
    ap.add_argument("--strategies", default=",".join(STRATEGY_NAMES[:3]))
    ap.add_argument("--out", required=True)
    ap.add_argument("--capacity-kwh", type=float)
    ap.add_argument("--power-kw", type=float, help="max charge and discharge power")
    ap.add_argument("--degradation-eur-kwh", type=float, help="sensitivity range 0.01-0.07")
    ap.add_argument("--lp-window-days", type=int, default=0, help="0 = solve the whole period once")
    ap.add_argument("--lp-commit-days", type=int, default=0, help="rolling: days executed per solve (default = window)")
    ap.add_argument("--lp-binary", action="store_true", help="MILP: forbid simultaneous charge/discharge")
    ap.add_argument("--window", help="START:END dates (inclusive) to cut out of the frame, e.g. 2025-01-13:2025-01-19")
    from .strategies import current_dp

    current_dp.add_cli_args(ap)
    args = ap.parse_args(argv)

    frame = load_data(
        args.data, args.file, args.mapping,
        **({"year": args.year, "seed": args.seed, "kwp": args.kwp, "annual_load_kwh": args.annual_load_kwh} if args.data == "synthetic" else {}),
    )
    if args.window:
        frame = frame.loc[args.window.split(":")[0] : args.window.split(":")[1]]
    battery = BatteryParams()
    over = {k: v for k, v in {"capacity_kwh": args.capacity_kwh, "degradation_eur_kwh": args.degradation_eur_kwh}.items() if v is not None}
    if args.power_kw is not None:
        over.update(max_charge_kw=args.power_kw, max_discharge_kw=args.power_kw)
    battery = replace(battery, **over)
    tariff = TariffParams.scenario(args.scenario)

    results, timings, daily = {}, {}, []
    for name in [s.strip() for s in args.strategies.split(",") if s.strip()]:
        strat = build_strategy(name, frame, tariff, battery, args)
        t0 = time.perf_counter()
        res = simulate(frame, tariff, battery, strat)
        timings[name] = {"total_s": round(time.perf_counter() - t0, 2)}
        if hasattr(strat, "diagnostics"):
            d = strat.diagnostics
            timings[name].update(solves=d["solves"], solve_time_s=round(d["solve_time_s"], 2))
            res.summary["lp_simultaneous_steps"] = d["simultaneous_steps"]
        if hasattr(strat, "runtime_stats"):
            timings[name].update(strat.runtime_stats())
        results[name] = res
        daily.append(res.daily())

    base = results.get("no_battery")
    summary = {
        "scenario": args.scenario,
        "data": args.data,
        "period": [str(frame.index[0]), str(frame.index[-1])],
        "steps": len(frame),
        "battery": {k: (v if v != float("inf") else "inf") for k, v in battery.__dict__.items()},
        "tariff": tariff.__dict__,
        "external_files_sha256": {f: __import__("hashlib").sha256(Path(f).read_bytes()).hexdigest() for f in (args.file, args.mapping) if f} or "none",
        "strategies": {},
    }
    for name, res in results.items():
        s = {k: round(v, 4) for k, v in res.summary.items()}
        s["savings_vs_no_battery_eur"] = round(base.summary["total_cost_eur"] - res.summary["total_cost_eur"], 4) if base else None
        summary["strategies"][name] = s

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    md = f"# Backtest summary ({args.data}, scenario {args.scenario}, {summary['period'][0][:10]} to {summary['period'][1][:10]})\n\n"
    md += markdown_table(summary) if base else "(add no_battery for savings)\n"
    md += "\n\nNet cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation; savings are on Total.\n"
    (out / "summary.md").write_text(md)
    pd.concat(daily).round(6).to_csv(out / "daily.csv")
    (out / "timings.json").write_text(json.dumps(timings, indent=2) + "\n")
    print(markdown_table(summary) if base else json.dumps(summary["strategies"], indent=2))
    print(json.dumps(timings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
