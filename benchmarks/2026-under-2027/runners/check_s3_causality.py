"""Causality check of S3: decisions must not change when the future is garbage.

Runs the S3 worker twice over the first N quarters of the continuous timeline,
once with the real series and once with the load, PV and prices of every
quarter after the horizon the planner may see (N + 8 days) replaced by
random garbage (load/PV x random 0..5, prices random), plus the measured
load/PV after quarter N. Charge/discharge traces must be identical.

    python benchmarks/2026-under-2027/runners/check_s3_causality.py \
        --bundle BUNDLE [--calibration CAL] [--quarters 2880] [--end-soc-frac 0.5]
"""

from __future__ import annotations

import argparse
import copy
import multiprocessing
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import run_continuous_planner as rcp  # noqa: E402
from run_continuous_planner import pv, rb, rp, st  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help="default $BENCH_CALIBRATION")
    ap.add_argument("--quarters", type=int, default=2880)
    ap.add_argument("--end-soc-frac", type=float, default=0.5)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    args = ap.parse_args()
    args.calibration = str(rcp.cs.given(args.calibration))
    cal = st.load_calibration(Path(args.calibration))
    bundle = rb.read_bundle(Path(args.bundle))
    p_starts, p_market = rb.read_prices(Path(args.prices))
    jobs = rb.build_jobs(bundle, p_starts, p_market, cal, None, 13)
    whole = dict(jobs[0])
    for k in ("idx", "load", "pv"):
        whole[k] = [x for j in jobs for x in j[k]]
    whole["winter_frac"], whole["winter_months"] = rcp.rc.winter_rule(
        Path(args.calibration)
    )
    n = args.quarters
    load_all, pv_all = rp.build_series(bundle, p_starts, cal)
    # the first n decision quarters only; the planner may look 48 h ahead at
    # prices/forecast slots, and prices up to the next day: cut at n + 8 days
    cut = whole["idx"][n - 1] + 1 + 8 * 96
    real = dict(whole, idx=whole["idx"][:n], load=whole["load"][:n], pv=whole["pv"][:n])
    bad = copy.deepcopy(real)
    rng = random.Random(1)
    lo, pv_b = list(load_all), list(pv_all)
    for i in range(whole["idx"][n - 1] + 1, len(lo)):
        lo[i], pv_b[i] = lo[i] * rng.uniform(0, 5), pv_b[i] * rng.uniform(0, 5)
    for i in range(cut, len(bad["imp"])):
        bad["imp"][i], bad["exp"][i] = rng.uniform(-1, 1), rng.uniform(-1, 1)
    with pv.worktree(rp._REPO, rcp.S3_REF) as (root, sha):
        outs = []
        for job, la, pa in ((real, load_all, pv_all), (bad, lo, pv_b)):
            task = {
                "name": rcp.NAME,
                "end_soc_frac": args.end_soc_frac,
                "root": str(root),
                "sha": sha,
                "job": job,
                "load_all": la,
                "pv_all": pa,
            }
            with ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn")
            ) as pool:
                outs.append(pool.submit(rcp._worker, task).result()["trace"])
    same = outs[0].charge == outs[1].charge and outs[0].discharge == outs[1].discharge
    print(f"quarters {n}: charge/discharge identical with garbage future: {same}")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
