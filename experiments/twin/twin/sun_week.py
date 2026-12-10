"""Synthetic sun week: ``python -m twin.sun_week --out <dir> --seed 42``.

Runs no_battery, self_consumption, ems_lp, ems_lp_pessimistic and
perfect_foresight_lp on
the invented week of ``synthetic.generate_sun_week`` and writes aggregates only
(``summary.json``).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .battery import BatteryParams
from .run import bound_label, build_parser, build_strategy, pessimistic_frame
from .simulator import simulate
from .synthetic import generate_sun_week
from .tariff import TariffParams

PESSIMISTIC_SCALE = 1.5
STRATEGIES = ("no_battery", "self_consumption", "ems_lp", "perfect_foresight_lp")
PESSIMISTIC = "ems_lp_pessimistic"
CALIBRATION = "none"
KEYS = (
    "strategy", "total_cost_eur", "end_soc_kwh", "soc_adjusted_total_eur",
    "lp_objective_eur", "seed", "calibration",
)  # fmt: skip


def pf_label(
    statuses, same_physics=False, bands_vs_top_ok=None, tiebreak_ok=None
) -> str:
    """Perfect-foresight label; ``upper-bound`` only if every check holds."""
    label, _checks = bound_label(
        scenario="2027",
        lp_window_days=0,
        statuses=statuses,
        mip_rel_gap=None,
        same_physics=same_physics,
        bands_vs_top_ok=bands_vs_top_ok,
        tiebreak_ok=tiebreak_ok,
    )
    return label


def run_week(seed: int = 42, out_dir=None) -> dict:
    frame = generate_sun_week(seed)
    pess = pessimistic_frame(frame, PESSIMISTIC_SCALE)
    if pess is None:
        raise ValueError(
            "sun week needs an issue-based forecast model for the pessimistic run"
        )
    battery, tariff = BatteryParams(), TariffParams.scenario("2027")
    args = build_parser().parse_args(["--out", str(out_dir or ".")])
    runs = [(n, n, frame) for n in STRATEGIES]
    runs.insert(3, (PESSIMISTIC, "ems_lp", pess))
    entries = {}
    for key, name, run_frame in runs:
        strat = build_strategy(name, run_frame, tariff, battery, args)
        res = simulate(run_frame, tariff, battery, strat)
        diag = getattr(strat, "diagnostics", {})
        s = res.summary
        entry = {
            "strategy": key,
            "total_cost_eur": round(s["total_cost_eur"], 4),
            "end_soc_kwh": round(s["end_soc_kwh"], 4),
            "soc_adjusted_total_eur": round(s["soc_adjusted_total_eur"], 4),
            "lp_objective_eur": (
                round(diag["objective_eur"], 4) if "objective_eur" in diag else None
            ),
            "seed": seed,
            "calibration": CALIBRATION,
        }  # fmt: skip
        if (
            key == "perfect_foresight_lp"
        ):  # the label describes the perfect-foresight run only
            entry["bound_label"] = pf_label(diag["statuses"])
        entries[key] = entry
    summary = {"strategies": entries}
    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n"
        )
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    for e in run_week(a.seed, a.out)["strategies"].values():
        print(
            e["strategy"],
            e["total_cost_eur"],
            e["end_soc_kwh"],
            e["soc_adjusted_total_eur"],
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
