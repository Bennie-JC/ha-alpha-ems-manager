"""Replay the real planner of two versions (S3, S4) and variants (S5) over the year.

Usage (private bundle and calibration outside git, ``--out`` outside git too)::

    python benchmarks/2026-under-2027/scripts/run_planners.py \
        --bundle OUT_DIR/bundle_15min.csv --calibration PRIVATE_CAL.json \
        --out RUN_DIR --s3-ref 79cf2ef --s4-ref origin/agent/ems-beta116 \
        [--jobs 8] [--cadence-q 4] [--months 2026-04,2026-05] [--only S3,S4]
    python benchmarks/2026-under-2027/scripts/run_planners.py --time-replan \
        --bundle ... --calibration ... --s3-ref ... --s4-ref ...

Every planner version is checked out into its own temporary git worktree
(``planner_versions.py``); a pool of worker processes per version imports the
planner from there. The baselines S0-S2 and R come from ``run_benchmark.py`` with
the same calibration, so every row of the table shares physics, tariffs, the
no-lookahead price view and the equal-end-SoC accounting of the runner core.

Reserve: ``reserve_frac`` of the calibration is the WINTER reserve (local months
Nov-Mar); in the other months the reserve is the hard floor (``floor_frac``).
Writes ``results.json`` and ``summary.md`` (aggregates only, never raw series).
Progress goes to ``progress.log`` as every (variant, month) task finishes.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import multiprocessing
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import planner_versions as pv  # noqa: E402
import run_benchmark as rb  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import check_out_path, inside_git_tree  # noqa: E402

WINTER_MONTHS = (11, 12, 1, 2, 3)
BASELINES = ("S0", "S1", "S2", "R")
Q = st.PlannerSettings


def variants(cadence_q: int) -> dict[str, tuple[str, st.PlannerSettings]]:
    """name -> (version key, settings). S3 is the live version, the rest the newest."""
    base = {"cadence_q": cadence_q}
    return {
        "S3": ("s3", Q(**base)),
        "S4": ("s4", Q(**base)),
        "S5-h24": ("s4", Q(horizon_h=24, **base)),
        "S5-m0.02": ("s4", Q(hurdle_eur_kwh=0.02, **base)),
        "S5-m0.05": ("s4", Q(hurdle_eur_kwh=0.05, **base)),
        "S5-profile": ("s4", Q(forecast="profile", **base)),
        "S5-sigma0": ("s4", Q(sigma=0.0, **base)),
        "S3-profile": ("s3", Q(forecast="profile", **base)),
    }


def month_reserve(month: str, cal: st.Calibration) -> float:
    return cal.reserve_frac if int(month[5:]) in WINTER_MONTHS else cal.floor_frac


def build_series(bundle, starts, cal) -> tuple[list[float], list[float]]:
    """Measured load and PV by price-grid index.

    A quarter without a row, or one the runner drops as implausible (load above
    grid limit + battery discharge + PV, a counter jump), is 0 here: it is no
    simulated quarter and must not poison a forecast window (an infeasible LP).
    """
    load, pv_ = [], []
    for ts in starts:
        row = bundle.get(ts) or {}
        ld, p = row.get("house_load_kwh", 0.0), row.get("pv_kwh", 0.0)
        if ld > (cal.grid_limit_kw + cal.max_discharge_kw) * st.DT_H + p:
            ld = 0.0
        load.append(ld)
        pv_.append(p)
    return load, pv_


_ADAPTER: pv.PlannerAdapter | None = None


def init_worker(root: str, sha: str) -> None:
    global _ADAPTER
    _ADAPTER = pv.PlannerAdapter(pv.load_planner(Path(root), sha))


def plan_task(task: dict) -> dict:
    """One (variant, month) in a worker: the trace only. Scoring (tariffs) is the
    parent's job, because the tariff registry must never mix with the planner's
    package in one process."""
    t0 = time.monotonic()
    fail0, kinds0 = _ADAPTER.solve_failures, dict(_ADAPTER.failure_kinds)
    job = task["job"]
    cal = st.Calibration(**job["cal"])
    view = st.PriceView(
        job["starts"], job["imp"], job["exp"], cal.tz, job["known_hour"]
    )
    strategy = st.PlannerStrategy(
        task["name"], _ADAPTER, task["load_all"], task["pv_all"], task["settings"]
    )
    tr = st.simulate_month(strategy, job["idx"], job["load"], job["pv"], view, cal)
    return {
        "name": task["name"],
        "month": job["month"],
        "trace": tr,
        "extra": {
            "replans": strategy.replans,
            "solve_failures": _ADAPTER.solve_failures - fail0,
            "failure_kinds": {
                k: v - kinds0.get(k, 0)
                for k, v in _ADAPTER.failure_kinds.items()
                if v > kinds0.get(k, 0)
            },
            "dropped_fields": sorted(_ADAPTER.dropped_fields),
            "seconds": round(time.monotonic() - t0, 1),
        },
    }


def prepare(args) -> dict:
    cal = st.load_calibration(Path(args.calibration))
    if inside_git_tree(Path(args.calibration)) and not str(args.calibration).endswith(
        ".example.json"
    ):
        raise pv.PlannerLoadError("--calibration must not be inside a git tree")
    check_out_path(Path(args.out))
    bundle = rb.read_bundle(Path(args.bundle))
    p_starts, p_market = rb.read_prices(Path(args.prices))
    jobs = rb.build_jobs(
        bundle, p_starts, p_market, cal, args.fixed_monthly, args.price_known_hour
    )
    if args.months:
        wanted = set(args.months.split(","))
        jobs = [j for j in jobs if j["month"] in wanted]
    for job in jobs:
        job["cal"]["reserve_frac"] = month_reserve(job["month"], cal)
    load_all, pv_all = build_series(bundle, p_starts, cal)
    return {"cal": cal, "jobs": jobs, "load_all": load_all, "pv_all": pv_all}


def time_task(task: dict) -> str:
    """Worker: solve time of single re-plans in the middle of three months."""
    out = []
    for settings in (Q(), Q(horizon_h=24)):
        secs = []
        for job in task["picks"]:
            cal = st.Calibration(**job["cal"])
            view = st.PriceView(
                job["starts"], job["imp"], job["exp"], cal.tz, job["known_hour"]
            )
            strat = st.PlannerStrategy(
                task["key"], _ADAPTER, task["load_all"], task["pv_all"], settings
            )
            t = job["idx"][len(job["idx"]) // 2]
            ctx = st.Context(t, cal.start_soc_kwh, 0.1, 0.0, view.bind(t), cal)
            t0 = time.monotonic()
            strat._replan(ctx)
            secs.append(time.monotonic() - t0)
        out.append(
            f"{task['key']} {_ADAPTER.sha[:9]} horizon {settings.horizon_h} h: "
            f"solve {', '.join(f'{x:.2f}' for x in secs)} s"
        )
    return "\n".join(out)


def time_replan(args, prep) -> None:
    jobs = prep["jobs"]
    picks = [jobs[len(jobs) // 4], jobs[len(jobs) // 2], jobs[3 * len(jobs) // 4]]
    for key, ref in (("s3", args.s3_ref), ("s4", args.s4_ref)):
        with (
            pv.worktree(_REPO, ref) as (root, sha),
            ProcessPoolExecutor(
                max_workers=1,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=init_worker,
                initargs=(str(root), sha),
            ) as pool,
        ):
            task = {
                "key": key,
                "picks": picks,
                "load_all": prep["load_all"],
                "pv_all": prep["pv_all"],
            }
            print(pool.submit(time_task, task).result(), flush=True)


def run(args) -> dict:
    prep = prepare(args)
    cal, jobs = prep["cal"], prep["jobs"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    allv = variants(args.cadence_q)
    chosen = set(args.only.split(",")) if args.only else set(allv)
    log = (out / "progress.log").open("a", encoding="utf-8")

    def note(msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    note(f"{len(jobs)} months, variants {sorted(chosen)}")
    months = {j["month"]: rb.run_month(j) for j in jobs}  # S0-S2 and R: seconds
    mctx = {j["month"]: rb.month_context(j) for j in jobs}
    note("baselines done")
    refs = {"s3": args.s3_ref, "s4": args.s4_ref}
    versions: dict[str, dict] = {}
    rows: dict[tuple[str, str], dict] = {}
    for key, ref in refs.items():
        names = [n for n in allv if n in chosen and allv[n][0] == key]
        if not names:
            continue
        with pv.worktree(_REPO, ref) as (root, sha):
            versions[key] = {"ref": ref, "sha": sha}
            note(f"{key}: {ref} = {sha}")
            tasks = [
                {
                    "name": n,
                    "settings": allv[n][1],
                    "job": job,
                    "load_all": prep["load_all"],
                    "pv_all": prep["pv_all"],
                }
                for job in jobs
                for n in names
            ]
            with ProcessPoolExecutor(
                max_workers=args.jobs,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=init_worker,
                initargs=(str(root), sha),
            ) as pool:
                futs = [pool.submit(plan_task, t) for t in tasks]
                for fut in as_completed(futs):
                    res = fut.result()
                    mc = mctx[res["month"]]
                    r = (
                        rb.strategy_row(
                            res["trace"],
                            mc["cal"],
                            mc["t27"],
                            mc["prices"],
                            mc["fixed_eur"],
                            mc["avg_import"],
                            mc["tax_rate_incl_vat"],
                            mc["tax_reduction_eur"],
                        )
                        | res["extra"]
                    )
                    rows[(res["name"], res["month"])] = r
                    note(
                        f"{res['name']} {res['month']} done in {r['seconds']} s, "
                        f"cost {r['total_cost_eur']:.2f} EUR, "
                        f"replans {r['replans']}, solve failures {r['solve_failures']}"
                    )
    for m in months.values():
        for (name, month), row in rows.items():
            if month == m["month"]:
                m["strategies"][name] = row
    names = [*BASELINES[:3], *[n for n in allv if n in chosen], "R"]
    results = {
        "schema_version": 1,
        "tariff_regime": "2027",
        "versions": versions,
        "variants": {
            n: {
                "version": allv[n][0],
                "settings": dataclasses.asdict(allv[n][1]),
            }
            for n in allv
            if n in chosen
        },
        "calibration": {
            f: getattr(cal, f) for f in st.Calibration.__dataclass_fields__
        },
        "reserve_rule": (
            f"months {WINTER_MONTHS}: {cal.reserve_frac}, else floor {cal.floor_frac}"
        ),
        "strategy_order": names,
        "monthly": [month_entry(months[j["month"]], j, cal) for j in jobs],
    }
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    (out / "summary.md").write_text(render_markdown(results))
    return results


def month_entry(res: dict, job: dict, cal: st.Calibration) -> dict:
    missing = st.month_quarters(job["month"], cal.tz) - len(job["idx"])
    return res | {
        "quarters": len(job["idx"]),
        "quarters_missing": missing,
        "complete": missing == 0,
    }


def _total(months: list[dict], name: str, key: str = "adjusted_cost_eur") -> float:
    return sum(m["strategies"][name][key] for m in months if name in m["strategies"])


def gap_lines(months: list[dict], pairs: list[tuple[str, str, str]]) -> list[str]:
    """Gaps ``a - b`` in EUR and in percent of ``|a|`` and of the saving S0 - R."""
    span = _total(months, "S0") - _total(months, "R")
    lines = []
    for label, a, b in pairs:
        ta, tb = _total(months, a), _total(months, b)
        gap = ta - tb
        lines.append(
            f"| {label} | {a} {ta:.2f} | {b} {tb:.2f} | {gap:+.2f} | "
            f"{100 * gap / abs(ta):+.1f} % | {100 * gap / span:+.1f} % |"
        )
    return lines


def render_markdown(results: dict) -> str:
    """Per-month and total adjusted cost table (EUR) with the check columns."""
    names = results["strategy_order"]
    full = [m for m in results["monthly"] if m["quarters"] > 0]
    complete = [m for m in full if m.get("complete", True)]
    head = ["| month | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    lines = list(head)
    for m in full:
        cells = [
            f"{m['strategies'][n]['adjusted_cost_eur']:.2f}"
            if n in m["strategies"]
            else "-"
            for n in names
        ]
        tag = "" if m.get("complete", True) else " (partial)"
        lines.append(f"| {m['month']}{tag} | " + " | ".join(cells) + " |")
    for label, months in (("complete months", complete), ("all available", full)):
        cells = [f"**{_total(months, n):.2f}**" for n in names]
        lines.append(f"| **total {label}** | " + " | ".join(cells) + " |")
    res = [f"{_total(complete, n, 'residual_kwh'):+.1f}" for n in names]
    lines.append(
        "| end SoC - start SoC, kWh, sum over complete months | "
        + " | ".join(res)
        + " |"
    )
    ok = [
        str(
            all(
                m["strategies"][n]["end_soc_equal"]
                for m in full
                if n in m["strategies"]
            )
        )
        for n in names
    ]
    lines.append("| end SoC = start SoC in every month | " + " | ".join(ok) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--repo", default=str(_REPO))
    ap.add_argument("--s3-ref", required=True, help="git ref of the live version")
    ap.add_argument("--s4-ref", required=True, help="git ref of the newest version")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--cadence-q", type=int, default=4, help="re-plan every N quarters")
    ap.add_argument("--months", help="comma-separated YYYY-MM subset")
    ap.add_argument("--only", help="comma-separated variant names")
    ap.add_argument("--fixed-monthly", type=float, default=None)
    ap.add_argument("--price-known-hour", type=int, default=13)
    ap.add_argument("--time-replan", action="store_true")
    args = ap.parse_args(argv)
    if args.time_replan:
        time_replan(args, prepare(args))
        return 0
    run(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
