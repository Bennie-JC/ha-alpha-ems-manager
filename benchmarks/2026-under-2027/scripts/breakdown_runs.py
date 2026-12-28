"""Heavy step of the cost breakdown: re-run the six strategies and keep their traces.

    python benchmarks/2026-under-2027/scripts/breakdown_runs.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --out /scratch/bm/breakdown_runs [--jobs 8]

Runs, each in its own process and in ONE parallel batch (no serial loop):
S0, S1, S2, R (``run_continuous``), S3 (planner of release 1.0.0-beta.113, causal
``profile`` forecast, hard end SoC 0.5, as ``run_continuous_planner.py``),
J_causal and J_perfect_foresight_theoretical (``run_joint``), plus ONE extra
variant, ``S3-pvoracle``: S3 with the actual PV in place of the PV forecast (load
forecast, prices, reserve, end condition unchanged). Its difference with S3 is
the cost of the PV forecast error (``breakdown.py``).

Writes ``traces.pkl`` (per-quarter flows, PRIVATE, outside git) and ``meta.json``
(input sha256 values, no household figures) to ``--out``; ``--out`` inside a git
tree is refused. The calibration is the canonical ``config/calibration.2026.json``,
read from outside git (``--calibration`` or ``BENCH_CALIBRATION``, sha256 checked
by ``calibration_source``); nothing new holds installation values.
``breakdown.py analyse`` turns the traces into the committed euro tables.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import multiprocessing
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_RUNNERS = _HERE.parent / "runners"
for _p in (str(_HERE), str(_RUNNERS), str(_HERE.parents[2])):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import calibration_source as cs  # noqa: E402
import flex_loads as fl  # noqa: E402
import planner_versions as pv  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import run_continuous_planner as rcp  # noqa: E402
import run_joint as rj  # noqa: E402
import run_planners as rp  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation import privacy  # noqa: E402

END_SOC_FRAC = 0.5  # hard end SoC = start (official configuration)
REFERENCE = ("S0", "S1", "S2", "R")
JOINT = ("J_causal", "J_perfect_foresight_theoretical")
PLANNER = ("S3", "S3-pvoracle")


class PvOracleReserve(rcp.SeasonalReserve):
    """SeasonalReserve whose PV forecast is the actual PV (load stays causal)."""

    def forecast(self, kind: str, k: int, t: int) -> float:
        if kind == "pv":
            return self._pv[k] if k < len(self._pv) else 0.0
        return super().forecast(kind, k, t)


def _planner_worker(task):
    """``run_continuous_planner._worker`` with the PV oracle for ``S3-pvoracle``."""
    adapter = pv.PlannerAdapter(pv.load_planner(Path(task["root"]), task["sha"]))
    t0 = time.monotonic()
    job = task["job"]
    cal = st.Calibration(**job["cal"])
    view = st.PriceView(
        job["starts"], job["imp"], job["exp"], cal.tz, job["known_hour"]
    )
    cls = PvOracleReserve if task["name"] == "S3-pvoracle" else rcp.SeasonalReserve
    strat = cls(
        task["name"],
        adapter,
        task["load_all"],
        task["pv_all"],
        st.PlannerSettings(forecast="profile", end_soc_frac=END_SOC_FRAC),
        end_index=job["idx"][-1] + 1,
    )
    strat.starts = job["starts"]
    strat.winter_frac, strat.winter_months = (
        job["winter_frac"],
        tuple(job["winter_months"]),
    )
    reserve = rc.reserve_array(
        cal, job["starts"], job["idx"], strat.winter_frac, strat.winter_months
    )
    tr = rc.simulate_timevar(
        strat, job["idx"], job["load"], job["pv"], view, cal, reserve
    )
    return task["name"], tr, {"seconds": round(time.monotonic() - t0, 1)}


def _plain(tr) -> dict:
    return {
        k: list(getattr(tr, k)) for k in ("imp", "exp", "charge", "discharge", "soc")
    } | {"start_soc": tr.start_soc}


def _reference_worker(args):
    name, tr, secs = rc._run_strategy(args)
    return name, tr, {"seconds": round(secs, 1)}


def _joint_worker(args):
    name, tr, _fx, meta, secs = rj._run(args)
    return name, tr, {"seconds": round(secs, 1), "replans": meta["replans"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--worktree-parent", default="/scratch/wt")
    ap.add_argument("--repo", default=str(rp._REPO))
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--price-known-hour", type=int, default=13)
    args = ap.parse_args(argv)
    out = Path(args.out)
    privacy.check_out_path(out)
    if privacy.inside_git_tree(Path(args.worktree_parent)):
        ap.error("--worktree-parent must not be inside a git tree")
    cal_path = cs.canonical(args.calibration)  # sha256 checked, outside git
    cal = st.load_calibration(cal_path)
    bundle = rb.read_bundle(Path(args.bundle))
    p_starts, p_market = rb.read_prices(Path(args.prices))
    month_jobs = rb.build_jobs(
        bundle, p_starts, p_market, cal, None, args.price_known_hour
    )
    whole = dict(month_jobs[0])
    whole["idx"] = [i for j in month_jobs for i in j["idx"]]
    whole["load"] = [x for j in month_jobs for x in j["load"]]
    whole["pv"] = [x for j in month_jobs for x in j["pv"]]
    assert whole["idx"] == sorted(whole["idx"])
    whole["winter_frac"], whole["winter_months"] = rc.winter_rule(cal_path)
    load_all, pv_all = rp.build_series(bundle, p_starts, cal)
    spec = fl.load_flex_spec(cal_path)
    sub = {p_starts[i]: bundle[p_starts[i]] for i in whole["idx"]}

    results: dict[str, dict] = {}
    t0 = time.time()
    ctx = multiprocessing.get_context("spawn")
    with (
        contextlib.ExitStack() as stack,
        ProcessPoolExecutor(max_workers=args.jobs, mp_context=ctx) as pool,
    ):
        root, sha = stack.enter_context(
            pv.worktree(Path(args.repo), rcp.VERSIONS["S3"], Path(args.worktree_parent))
        )
        futures = []
        for n in REFERENCE:
            futures.append(pool.submit(_reference_worker, (n, whole)))
        for n in JOINT:
            futures.append(pool.submit(_joint_worker, (n, whole, spec, sub, True)))
        for n in PLANNER:
            task = {
                "name": n,
                "root": str(root),
                "sha": sha,
                "job": whole,
                "load_all": load_all,
                "pv_all": pv_all,
            }
            futures.append(pool.submit(_planner_worker, task))
        for f in futures:
            name, tr, info = f.result()
            results[name] = _plain(tr) | {"info": info}
            print(f"done {name} {info}", flush=True)

    months = []
    pos = 0
    for job in month_jobs:
        months.append(
            {
                "month": job["month"],
                "start": pos,
                "n": len(job["idx"]),
                "modelled_quarters": job["modelled_quarters"],
            }
        )
        pos += len(job["idx"])
    payload = {
        "idx": whole["idx"],
        "starts": [p_starts[i].isoformat() for i in whole["idx"]],
        "market": [p_market[i] for i in whole["idx"]],
        "months": months,
        "traces": {
            n: {k: v for k, v in r.items() if k != "info"} for n, r in results.items()
        },
    }
    meta = {
        "planner_sha": sha,
        "end_soc_frac": END_SOC_FRAC,
        "calibration_sha256": rcp.calibration_ref(cal_path, rp._REPO)[
            "calibration_sha256"
        ],
        "bundle_sha256": privacy.sha256_file(Path(args.bundle)),
        "prices_sha256": privacy.sha256_file(Path(args.prices)),
        "quarters": len(whole["idx"]),
        "wall_seconds": round(time.time() - t0, 1),
        "runtime_s": {n: r["info"]["seconds"] for n, r in results.items()},
    }
    out.mkdir(parents=True, exist_ok=True)
    with (out / "traces.pkl").open("wb") as fh:
        pickle.dump(payload, fh)
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
