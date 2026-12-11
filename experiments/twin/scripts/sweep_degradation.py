"""Degradation-cost sweep for mpc_lp and perfect_foresight_lp (nl-real 2025, scenario 2027).

Each value A is the degradation cost the strategy *plans* with (EUR per kWh discharged, DC).
Table: cycles/year, net savings (at A), savings before degradation and degradation cost.
Matrix: planned with A, evaluated at the true cost B, by re-pricing each run's throughput:
``net savings(A, B) = savings_before_degradation(A) - B x throughput(A)``.

Usage: python scripts/sweep_degradation.py [--jobs 2] [--out results/degradation-sweep-2025]
Runs are cached in ``<out>/runs.json`` (delete it to recompute).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALUES = (0.0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.07, 0.10)
MATRIX = (0.0, 0.02, 0.04, 0.07)
STRATS = ("mpc_lp", "perfect_foresight_lp")


def run_one(a: float, year: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [sys.executable, "-m", "twin.run", "--data", "nl-real", "--year", str(year), "--scenario", "2027",
               "--strategies", "no_battery," + ",".join(STRATS), "--degradation-eur-kwh", str(a), "--out", tmp]
        subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        s = json.loads((Path(tmp) / "summary.json").read_text())["strategies"]
    out = {}
    for n in STRATS:
        x = s[n]
        out[n] = {"cycles": x["cycles"], "throughput_kwh": x["throughput_kwh"], "degradation_eur": x["degradation_eur"],
                  "net_savings_eur": x["savings_vs_no_battery_eur"],
                  "savings_before_degradation_eur": x["savings_vs_no_battery_eur"] + x["degradation_eur"]}
    return out


def render(runs: dict, year: int) -> str:
    md = [f"# Degradation sweep (nl-real {year}, scenario 2027)", "",
          "Planning cost A in EUR per kWh discharged (DC). Net savings are SoC-adjusted vs `no_battery`, "
          "evaluated at the same cost A. `mpc_lp` uses the issue-forecast model (estimate); "
          "`perfect_foresight_lp` is a near-upper-bound (simplified LP, re-simulated).", ""]
    for n in STRATS:
        md += [f"## {n}", "", "| A €/kWh | Cycles/yr | Net savings € | Savings before degradation € | Degradation € |", "|---:|---:|---:|---:|---:|"]
        for a in VALUES:
            r = runs[str(a)][n]
            md.append(f"| {a:.2f} | {r['cycles']:.1f} | {r['net_savings_eur']:.2f} | {r['savings_before_degradation_eur']:.2f} | {r['degradation_eur']:.2f} |")
        md += ["", f"Net savings € when planned with A (rows) and evaluated at the true cost B (columns), `{n}`:", "",
               "| A \\ B | " + " | ".join(f"{b:.2f}" for b in MATRIX) + " |", "|---|" + "---:|" * len(MATRIX)]
        for a in MATRIX:
            r = runs[str(a)][n]
            md.append(f"| {a:.2f} | " + " | ".join(f"{r['savings_before_degradation_eur'] - b * r['throughput_kwh']:.2f}" for b in MATRIX) + " |")
        md.append("")
    return "\n".join(md)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=2025)
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--out", default=str(ROOT / "results" / "degradation-sweep-2025"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cache = out / "runs.json"
    runs = json.loads(cache.read_text()) if cache.exists() else {}
    todo = [a for a in VALUES if str(a) not in runs]
    with ThreadPoolExecutor(args.jobs) as ex:
        for a, r in zip(todo, ex.map(lambda v: run_one(v, args.year), todo)):
            runs[str(a)] = r
    cache.write_text(json.dumps(runs, indent=2, sort_keys=True) + "\n")
    (out / "SWEEP.md").write_text(render(runs, args.year))
    print(render(runs, args.year))


if __name__ == "__main__":
    main()
