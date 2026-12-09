#!/usr/bin/env python3
"""Solve a tiny synthetic battery LP with highspy and report timing as JSON.

Self-contained smoke check that the solver loads and solves on the target
platform (for example aarch64/musl). It uses only synthetic numbers and does
not import anything from ``homeassistant``.

Prints ``{ok, steps, solve_ms, platform, highspy_version}``; the exit code is 1
when the model is not solved to optimality. ``--infeasible`` adds a SoC lower
bound above the battery capacity, so the model is infeasible by construction.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import platform
import sys
import time

STEPS = 192  # 48 h of quarter-hour steps
DT_H = 0.25
CAPACITY_KWH = 10.0
POWER_KW = 5.0
START_SOC_KWH = 5.0


def _prices(steps: int) -> list[float]:
    """Synthetic import prices (EUR/kWh): a daily sine plus a fixed offset."""
    return [0.25 + 0.10 * math.sin(2 * math.pi * i / 96) for i in range(steps)]


def run(steps: int = STEPS, infeasible: bool = False) -> dict:
    """Build and solve the LP; return the JSON-serialisable report."""
    import highspy

    prices = _prices(steps)
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    inf = highspy.kHighsInf

    charge, discharge, soc, imp, exp = [], [], [], [], []
    for p in prices:
        # Variable order per step: charge, discharge, soc, import, export.
        charge.append(h.getNumCol())
        h.addVar(0.0, POWER_KW)
        discharge.append(h.getNumCol())
        h.addVar(0.0, POWER_KW)
        soc.append(h.getNumCol())
        h.addVar(0.0, CAPACITY_KWH)
        imp.append(h.getNumCol())
        h.addVar(0.0, inf)
        h.changeColCost(imp[-1], p * DT_H)
        exp.append(h.getNumCol())
        h.addVar(0.0, inf)
        h.changeColCost(exp[-1], -0.8 * p * DT_H)

    for t in range(steps):
        # Grid balance: import - export = charge - discharge (no load, no PV).
        h.addRow(
            0.0,
            0.0,
            4,
            [imp[t], exp[t], charge[t], discharge[t]],
            [1.0, -1.0, -1.0, 1.0],
        )
        # SoC dynamics (lossless): soc[t] - soc[t-1] - dt*(charge - discharge) = 0.
        if t == 0:
            h.addRow(
                START_SOC_KWH,
                START_SOC_KWH,
                3,
                [soc[0], charge[0], discharge[0]],
                [1.0, -DT_H, DT_H],
            )
        else:
            h.addRow(
                0.0,
                0.0,
                4,
                [soc[t], soc[t - 1], charge[t], discharge[t]],
                [1.0, -1.0, -DT_H, DT_H],
            )
    # End the horizon at least where it started, so energy is not drained for free.
    h.addRow(START_SOC_KWH, inf, 1, [soc[-1]], [1.0])
    if infeasible:
        # SoC lower bound above the capacity: no feasible schedule exists.
        h.addRow(CAPACITY_KWH + 1.0, inf, 1, [soc[0]], [1.0])

    started = time.perf_counter()
    h.run()
    solve_ms = (time.perf_counter() - started) * 1000.0

    optimal = h.getModelStatus() == highspy.HighsModelStatus.kOptimal
    objective = h.getInfo().objective_function_value if optimal else None
    ok = bool(
        optimal and objective is not None and math.isfinite(objective) and objective < 0
    )
    return {
        "ok": ok,
        "steps": steps,
        "solve_ms": round(solve_ms, 3),
        "platform": platform.platform(),
        "highspy_version": importlib.metadata.version("highspy"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--infeasible", action="store_true", help="make the model infeasible"
    )
    args = parser.parse_args(argv)
    try:
        report = run(infeasible=args.infeasible)
    except ImportError as err:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"highspy unavailable: {err}",
                    "platform": platform.platform(),
                }
            )
        )
        return 1
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
