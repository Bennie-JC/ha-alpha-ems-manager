"""S4 check: does the line-116 planner plan differently from beta.113 by default?

Usage (one process per version; the planner package name is fixed per process):
    python s4_default_equivalence.py --root WORKTREE --out plans.json
    python s4_default_equivalence.py --compare a.json b.json

Builds seeded synthetic problems through the benchmark's own PlannerAdapter
(the exact wrapper S3/S4 use) and records the planned charge/discharge.
Synthetic data only; no household data. The battery and grid values come from
the canonical calibration (``--calibration`` or ``BENCH_CALIBRATION``, kept outside
git, sha256 checked), so the synthetic problems match the benchmark's battery.
"""

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import calibration_source as cs
import planner_versions as pv
import strategies as st


def inputs(seed, n, cal, winter_frac):
    r = random.Random(seed)
    imp = [
        0.05 + 0.3 * r.random() + (0.15 if 28 <= i % 96 <= 36 else 0) for i in range(n)
    ]
    exp = [max(0.0, p - 0.12) - (0.2 if r.random() < 0.05 else 0.0) for p in imp]
    load = [0.05 + 0.4 * r.random() for _ in range(n)]
    pvk = [
        max(0.0, 1.8 * r.random() * (1 if 40 <= i % 96 <= 70 else 0)) for i in range(n)
    ]
    return pv.PlanInputs(
        step_h=0.25,
        import_price=imp,
        export_price=exp,
        load_kwh=load,
        pv_kwh=pvk,
        soc0_kwh=r.uniform(2.5, 20.0),
        capacity_kwh=cal.capacity_kwh,
        floor_frac=cal.floor_frac,
        reserve_frac=r.choice([cal.reserve_frac, winter_frac]),
        max_charge_kw=cal.max_charge_kw,
        max_discharge_kw=cal.max_discharge_kw,
        eff_charge=cal.eff_charge,
        eff_discharge=cal.eff_discharge,
        wear_eur_per_dc_kwh=cal.wear_eur_per_dc_kwh,
        inverter_ac_max_kw=cal.inverter_ac_max_kw,
        grid_limit_kw=cal.grid_limit_kw,
        terminal_slope_eur_kwh=r.choice([0.0, 0.08]),
        hurdle_eur_kwh=r.choice([0.0, 0.01]),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--out")
    ap.add_argument("--compare", nargs=2)
    ap.add_argument("--cases", type=int, default=40)
    ap.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    a = ap.parse_args()
    if a.compare:
        x, y = (json.loads(Path(p).read_text()) for p in a.compare)
        same = x["plans"] == y["plans"]
        print(
            "identical plans:",
            same,
            "cases",
            len(x["plans"]),
            "digests",
            x["digest"],
            y["digest"],
        )
        print("dropped fields", x["dropped"], "|", y["dropped"])
        return 0 if same else 1
    cal_path = cs.canonical(a.calibration)
    cal = st.load_calibration(cal_path)
    winter = json.loads(cal_path.read_text()).get("reserve_frac_winter", 0.4)
    root = Path(a.root)
    sha = pv.git(root, "rev-parse", "HEAD")
    ad = pv.PlannerAdapter(pv.load_planner(root, sha))
    plans = []
    for s in range(a.cases):
        n = 96 if s % 2 == 0 else 192
        c, d = ad.plan(inputs(s, n, cal, winter))
        plans.append([[round(v, 12) for v in c], [round(v, 12) for v in d]])
    dig = hashlib.sha256(json.dumps(plans).encode()).hexdigest()[:16]
    Path(a.out).write_text(
        json.dumps(
            {
                "sha": sha,
                "digest": dig,
                "plans": plans,
                "dropped": sorted(ad.dropped_fields),
                "failures": ad.solve_failures,
            }
        )
    )
    print(sha[:9], dig, "failures", ad.solve_failures)
    return 0


if __name__ == "__main__":
    sys.exit(main())
