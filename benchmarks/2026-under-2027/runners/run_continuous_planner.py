"""One continuous-timeline run of a planner version (S3 = beta.113, S4 = beta.116).

The planner is the real LP of a git ref (``--name S3``: default tag commit
79cf2ef = release 1.0.0-beta.113; ``--name S4``: default the head of
``origin/agent/ems-beta116``, all new options at their defaults), re-planned
hourly over a 48 h horizon, run ONCE over the whole bundle: the SoC and the
planner/forecaster state carry across month boundaries, the reserve is a
time-varying bound by local date (0.40 Nov-Mar, 0.30 Apr-Oct), never a reset.

No future information: the load/PV forecast is the causal ``profile`` forecast
(``PlannerSettings(forecast="profile")``: mean of the same quarter on earlier
days, measured before the decision quarter only); prices come through the
no-lookahead price view (published until 13:00 local for the next day,
persistence beyond that). The "noisy oracle" default of ``run_planners.py``
(actual value x log-normal error) is NOT used.

    python benchmarks/2026-under-2027/runners/run_continuous_planner.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --calibration "$BENCH_CALIBRATION" \
        --out /scratch/bm/run_s3

    # S4 next to S3 on the same input (both planners, one invocation):
    git fetch origin agent/ems-beta116:refs/remotes/origin/agent/ems-beta116
    python benchmarks/2026-under-2027/runners/run_continuous_planner.py \
        --name S4 --compare S3 --end-soc-frac 0.5 --bundle ... --out /scratch/bm/run_s4

With ``--compare`` the second version runs on exactly the same job (same
bundle, prices, calibration, forecast settings and reserve rule) in its own
spawned worker, and ``results.json`` gets an ``equivalence`` block: per re-plan
the planned charge/discharge kW of the first executed hour, per 15-min quarter
the SoC and executed flows, and the total cost of both (also per local
calendar quarter Q1-Q4).

``--end-soc-frac F`` (shared with the official S3 run) adds a hard end
condition: every re-plan whose horizon reaches the trace end must leave the SoC
at F x capacity there (``PlannerSettings.end_soc_frac``), for ``--name`` and
``--compare`` alike. The ``--name`` planner then also runs once without it
(``<name>-free``, in ``comparison``), and ``end_soc_check`` lists start/end SoC,
residual and the cost before/after the residual correction for every run.

The calibration comes from ``--calibration`` or ``BENCH_CALIBRATION`` (a file
outside git, ``calibration_source``); its sha256 is recorded in the results.
The winter reserve and its months come from the calibration file's
``reserve_frac_winter`` / ``reserve_winter_months`` (``run_continuous.winter_rule``,
0.40 Nov-Mar); ``reserve_frac`` is the Apr-Oct reserve.

Writes ``results.json`` (reference-run schema, strategy key = ``--name``) to
``--out`` outside git. Each planner runs in its own spawned worker (one version
per process; its package must never share a process with the tariff registry);
the parent scores the traces. The planner worktrees live under
``--worktree-parent`` (default /tmp), never inside the repository tree.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import multiprocessing
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from itertools import zip_longest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SCRIPTS = _HERE.parents[0] / "scripts"
for _p in (str(_SCRIPTS), str(_HERE), str(_HERE.parents[2])):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import calibration_source as cs  # noqa: E402
import planner_versions as pv  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import run_planners as rp  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation import privacy  # noqa: E402
from tools.simulation.privacy import (  # noqa: E402
    check_out_path,
    check_sim_output,
    sha256_file,
)

#: Default git ref per planner version.
VERSIONS = {
    "S3": "79cf2ef",  # Release 1.0.0-beta.113
    "S4": "origin/agent/ems-beta116",  # programme line 116, options at defaults
}
NAME = "S3"  # default version (kept for callers of the S3 run)
S3_REF = VERSIONS["S3"]
CALIBRATION_REL = cs.CANONICAL_REL  # label of the canonical file (outside git)
_sha256 = sha256_file  # file hash, also used by continuous_planner.py
TARIFF_FILES = (
    "benchmarks/2026-under-2027/scripts/tariffs_2027.py",
    "custom_components/alpha_ems_manager/ems/tariffs",
)
TOL_KW = 1e-6  # a planned or executed kW difference above this counts
TOL_KWH = 1e-6  # a SoC difference above this counts
TOL_EUR = 1e-6
CAL_QUARTERS = ("Q1", "Q2", "Q3", "Q4")
# tools/simulation/privacy.py (not changed here) has no S3/S4 strategy key and
# none of the planner/loss/equivalence fields: allow exactly those, keep every
# other rule (allow-list for all other keys, no entity ids in any string).
EXTRA_KEYS = frozenset(
    {
        *VERSIONS,
        *CAL_QUARTERS,
        "planner",
        "compare_planner",
        "ref",
        "sha",
        "forecast",
        "horizon_h",
        "cadence_q",
        "replans",
        "solve_failures",
        "failure_kinds",
        "dropped_fields",
        "runtime_s",
        "reserve_frac_winter_nov_mar",
        "battery_loss_kwh",
        "calibration_file",
        "calibration_sha256",
        "tariff_module",
        "tariff_module_sha256",
        "tariff_registry_sha256",
        "tariff_commit",
        "import_cost_eur",
        "export_revenue_eur",
        "equivalence",
        "versions",
        "tolerance_kw",
        "tolerance_kwh",
        "replans_compared",
        "replans_only_in_one",
        "replans_with_difference",
        "max_abs_diff_kw",
        "first_difference_replan",
        "first_difference_utc",
        "quarters_compared",
        "quarters_with_soc_difference",
        "max_abs_soc_diff_kwh",
        "quarters_with_flow_difference",
        "max_abs_flow_diff_kw",
        "total_cost_eur",
        "total_cost_diff_eur",
        "by_calendar_quarter",
        "identical",
    }
)


class SeasonalReserve(st.PlannerStrategy):
    """PlannerStrategy whose planner reserve follows the local date (no reset).

    Every re-plan also records ``(t, charge_kw, discharge_kw)`` of its first
    executed hour (the first ``cadence_q`` steps of the plan) in ``first_hour``.
    """

    _seen_month = None
    winter_frac = rc.WINTER_RESERVE_FRAC  # replaced by the calibration's rule
    winter_months = rc.WINTER_MONTHS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.first_hour: list[tuple[int, list[float], list[float]]] = []

    def _replan(self, ctx) -> None:
        super()._replan(ctx)
        n = min(self.cfg.cadence_q, len(self._plan[0]))
        self.first_hour.append(
            (
                ctx.t,
                [v / st.DT_H for v in self._plan[0][:n]],
                [v / st.DT_H for v in self._plan[1][:n]],
            )
        )

    def act(self, ctx):
        local = self.starts[ctx.t].astimezone(ctx.cal.tz)
        if (local.year, local.month) != self._seen_month:
            self._seen_month = (local.year, local.month)
            print(
                f"{time.strftime('%H:%M:%S')} {self.name} {local:%Y-%m} start, "
                f"SoC {ctx.soc_kwh:.2f} kWh, replans {self.replans}",
                flush=True,
            )
        frac = (
            self.winter_frac
            if local.month in self.winter_months
            else ctx.cal.reserve_frac
        )
        cal = dataclasses.replace(ctx.cal, reserve_frac=frac)
        return super().act(dataclasses.replace(ctx, cal=cal))


def _worker(task):
    root, sha = task["root"], task["sha"]
    adapter = pv.PlannerAdapter(pv.load_planner(Path(root), sha))
    t0 = time.monotonic()
    cal = st.Calibration(**task["job"]["cal"])
    job = task["job"]
    view = st.PriceView(
        job["starts"], job["imp"], job["exp"], cal.tz, job["known_hour"]
    )
    strat = SeasonalReserve(
        task.get("name", NAME),
        adapter,
        task["load_all"],
        task["pv_all"],
        st.PlannerSettings(forecast="profile", end_soc_frac=task.get("end_soc_frac")),
        end_index=job["idx"][-1] + 1,
    )
    strat.starts = job["starts"]
    winter = job.get("winter_frac", rc.WINTER_RESERVE_FRAC)
    months = tuple(job.get("winter_months", rc.WINTER_MONTHS))
    strat.winter_frac, strat.winter_months = winter, months
    reserve = rc.reserve_array(cal, job["starts"], job["idx"], winter, months)
    tr = rc.simulate_timevar(
        strat, job["idx"], job["load"], job["pv"], view, cal, reserve
    )
    return {
        "trace": tr,
        "first_hour": strat.first_hour,
        "replans": strat.replans,
        "solve_failures": adapter.solve_failures,
        "failure_kinds": dict(adapter.failure_kinds),
        "dropped_fields": sorted(adapter.dropped_fields),
        "seconds": round(time.monotonic() - t0, 1),
    }


def run_versions(tasks: list[dict]) -> list[dict]:
    """Run every task in its own fresh spawned process (one planner per process)."""
    with ProcessPoolExecutor(
        max_workers=len(tasks),
        mp_context=multiprocessing.get_context("spawn"),
        max_tasks_per_child=1,
    ) as pool:
        futures = [pool.submit(_worker, t) for t in tasks]
        return [f.result() for f in futures]


def calibration_ref(path: Path, repo: Path) -> dict:
    """``calibration_file`` + sha256: the canonical label for the canonical bytes,
    the repo-relative path inside the repo, else None (only the hash identifies it).
    """
    path = Path(path).resolve()
    return {
        "calibration_file": cs.label(path, repo),
        "calibration_sha256": sha256_file(path),
    }


def _last_commit(paths, repo) -> str:
    """Commit that last touched ``paths`` (the tariff code the run scored with)."""
    return subprocess.run(
        ["git", "-C", str(repo), "log", "-1", "--format=%H", "--", *paths],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _money(tr, prices) -> dict:
    """Import cost and export revenue (EUR) of a trace; their difference is the
    runner's ``variable_cost_eur``."""
    return {
        "import_cost_eur": sum(
            i * p.import_price for i, p in zip(tr.imp, prices, strict=True)
        ),
        "export_revenue_eur": sum(
            e * p.export_price for e, p in zip(tr.exp, prices, strict=True)
        ),
    }


def score(name, tr, month_jobs, whole, cal):
    """Monthly entries (strategy key ``name``) and the whole-trace row of ``tr``."""
    months, pos = [], 0
    soc_in = tr.start_soc
    for job in month_jobs:
        n_q = len(job["idx"])
        mc = rb.month_context(job)
        sub = rc._slice(tr, pos, pos + n_q, soc_in)
        row = rb.strategy_row(
            sub,
            mc["cal"],
            mc["t27"],
            mc["prices"],
            mc["fixed_eur"],
            mc["avg_import"],
            mc["tax_rate_incl_vat"],
            mc["tax_reduction_eur"],
        )
        row |= _money(sub, mc["prices"])
        row["min_soc_kwh"] = min(sub.soc) if sub.soc else None
        row["battery_loss_kwh"] = sum(sub.charge) * (1 - cal.eff_charge) + sum(
            sub.discharge
        ) * (1 / cal.eff_discharge - 1)
        soc_in = sub.soc[-1] if sub.soc else soc_in
        pos += n_q
        expected = st.month_quarters(job["month"], cal.tz)
        m = {
            "month": job["month"],
            "avg_import_price_eur_kwh": mc["avg_import"],
            "strategies": {name: row},
            "quarters_simulated": n_q,
            "quarters_implausible": job["implausible"],
            "quarters_negative_load": job["negative_load"],
            "quarters_missing": expected - n_q,
            "complete": expected == n_q,
            "sensor_gap_roles": [],
            "house_kwh": sum(job["load"]),
            "pv_kwh": sum(job["pv"]),
            "modelled_quarters": job["modelled_quarters"],
            "modelled": job["modelled_quarters"] > 0,
        }
        m["headline"] = m["complete"] and not m["modelled"]
        months.append(m)
    assert pos == len(whole["idx"])

    mc = rb.month_context(whole)
    year_row = rb.strategy_row(
        tr,
        mc["cal"],
        mc["t27"],
        mc["prices"],
        mc["fixed_eur"],
        mc["avg_import"],
        mc["tax_rate_incl_vat"],
        mc["tax_reduction_eur"],
    )
    year_row |= _money(tr, mc["prices"])
    year_row["min_soc_kwh"] = min(tr.soc)
    year_row["battery_loss_kwh"] = sum(tr.charge) * (1 - cal.eff_charge) + sum(
        tr.discharge
    ) * (1 / cal.eff_discharge - 1)
    return months, year_row


def _cal_quarter(month: str) -> str:
    return CAL_QUARTERS[(int(month[5:7]) - 1) // 3]


def compare(a: dict, b: dict, idx: list[int], starts, tz) -> dict:
    """Equivalence numbers of two runs of the same job.

    ``a``/``b``: ``{"name", "first_hour", "trace", "total_cost_eur",
    "monthly_cost"}`` with ``first_hour`` as recorded by ``SeasonalReserve``,
    ``trace`` a ``MonthTrace`` over ``idx`` and ``monthly_cost`` ``{month: EUR}``.
    """
    fa = {t: (c, d) for t, c, d in a["first_hour"]}
    fb = {t: (c, d) for t, c, d in b["first_hour"]}
    common = sorted(fa.keys() & fb.keys())

    def gap(x, y):
        return max(
            (abs(u - v) for u, v in zip_longest(x, y, fillvalue=float("inf"))),
            default=0.0,
        )

    per_t = {t: max(gap(fa[t][0], fb[t][0]), gap(fa[t][1], fb[t][1])) for t in common}
    differing = [t for t in common if per_t[t] > TOL_KW]
    first = differing[0] if differing else None

    ta, tb = a["trace"], b["trace"]
    soc_gap = [abs(x - y) for x, y in zip(ta.soc, tb.soc, strict=True)]
    flow_gap = [
        max(abs(c1 - c2), abs(d1 - d2)) / st.DT_H
        for c1, c2, d1, d2 in zip(
            ta.charge, tb.charge, ta.discharge, tb.discharge, strict=True
        )
    ]
    na, nb = a["name"], b["name"]
    by_q: dict[str, dict] = {}
    for q in CAL_QUARTERS:
        months = sorted(m for m in a["monthly_cost"] if _cal_quarter(m) == q)
        ts = [t for t in common if _cal_quarter(st.local_month(starts[t], tz)) == q]
        if not months and not ts:
            continue
        by_q[q] = {
            "replans_compared": len(ts),
            "replans_with_difference": sum(per_t[t] > TOL_KW for t in ts),
            "max_abs_diff_kw": max((per_t[t] for t in ts), default=0.0),
            "total_cost_eur": {
                na: sum(a["monthly_cost"][m] for m in months),
                nb: sum(b["monthly_cost"].get(m, 0.0) for m in months),
            },
        }
    cost_diff = a["total_cost_eur"] - b["total_cost_eur"]
    out = {
        "versions": [na, nb],
        "tolerance_kw": TOL_KW,
        "tolerance_kwh": TOL_KWH,
        "replans_compared": len(common),
        "replans_only_in_one": len(fa.keys() ^ fb.keys()),
        "replans_with_difference": len(differing),
        "max_abs_diff_kw": max(per_t.values(), default=0.0),
        "first_difference_replan": common.index(first) if first is not None else None,
        "first_difference_utc": starts[first].isoformat()
        if first is not None
        else None,
        "quarters_compared": len(soc_gap),
        "quarters_with_soc_difference": sum(g > TOL_KWH for g in soc_gap),
        "max_abs_soc_diff_kwh": max(soc_gap, default=0.0),
        "quarters_with_flow_difference": sum(g > TOL_KW for g in flow_gap),
        "max_abs_flow_diff_kw": max(flow_gap, default=0.0),
        "total_cost_eur": {na: a["total_cost_eur"], nb: b["total_cost_eur"]},
        "total_cost_diff_eur": cost_diff,
        "by_calendar_quarter": by_q,
    }
    out["identical"] = (
        not differing
        and out["replans_only_in_one"] == 0
        and out["quarters_with_soc_difference"] == 0
        and out["quarters_with_flow_difference"] == 0
        and abs(cost_diff) <= TOL_EUR
    )
    assert len(idx) == len(soc_gap)
    return out


def _planner_block(ref, sha, res):
    return {
        "ref": ref,
        "sha": sha,
        "forecast": "profile",
        "horizon_h": 48,
        "cadence_q": 4,
        "replans": res["replans"],
        "solve_failures": res["solve_failures"],
        "failure_kinds": res["failure_kinds"],
        "dropped_fields": res["dropped_fields"],
        "runtime_s": res["seconds"],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--name", choices=sorted(VERSIONS), default=NAME)
    ap.add_argument("--planner-ref", "--s3-ref", dest="planner_ref", default=None)
    ap.add_argument("--compare", choices=sorted(VERSIONS), default=None)
    ap.add_argument("--compare-ref", default=None)
    ap.add_argument("--worktree-parent", default="/tmp")
    ap.add_argument("--repo", default=str(rp._REPO))
    ap.add_argument("--price-known-hour", type=int, default=13)
    ap.add_argument(
        "--end-soc-frac",
        type=float,
        default=None,
        help="hard end condition: SoC at the trace end = this x capacity, for "
        "--name and --compare alike; the --name run without it is added as "
        "<name>-free for comparison",
    )
    args = ap.parse_args(argv)
    args.calibration = str(cs.given(args.calibration))
    if args.compare == args.name:
        ap.error("--compare must name another version than --name")
    out = Path(args.out)
    check_out_path(out)
    repo, wt_parent = Path(args.repo), Path(args.worktree_parent)
    if privacy.inside_git_tree(wt_parent):
        ap.error("--worktree-parent must not be inside a git tree")
    cal = st.load_calibration(Path(args.calibration))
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
    whole["winter_frac"], whole["winter_months"] = rc.winter_rule(
        Path(args.calibration)
    )
    load_all, pv_all = rp.build_series(bundle, p_starts, cal)

    runs = [(args.name, args.planner_ref or VERSIONS[args.name])]
    if args.compare:
        runs.append((args.compare, args.compare_ref or VERSIONS[args.compare]))
    free_name = f"{args.name}-free" if args.end_soc_frac is not None else None
    with contextlib.ExitStack() as stack:
        trees = [
            stack.enter_context(pv.worktree(repo, ref, wt_parent)) for _, ref in runs
        ]
        tasks = [
            {
                "name": name,
                "end_soc_frac": args.end_soc_frac,
                "root": str(root),
                "sha": sha,
                "job": whole,
                "load_all": load_all,
                "pv_all": pv_all,
            }
            for (name, _), (root, sha) in zip(runs, trees, strict=True)
        ]
        if free_name:  # same planner as --name, no end condition
            tasks.append(tasks[0] | {"name": free_name, "end_soc_frac": None})
        all_results = run_versions(tasks)
    results_by_run = all_results[: len(runs)]
    shas = [sha for _, sha in trees]

    scored = [
        score(name, res["trace"], month_jobs, whole, cal)
        for (name, _), res in zip(runs, results_by_run, strict=True)
    ]
    name = args.name
    months, year_row = scored[0]
    mc = rb.month_context(whole)
    names = [name]
    rows = {n: y_row for (n, _), (_, y_row) in zip(runs, scored, strict=True)}
    if free_name:
        rows[free_name] = score(
            free_name, all_results[-1]["trace"], month_jobs, whole, cal
        )[1]
    end_soc_check = {
        n: {
            "start_soc_kwh": row["start_soc_kwh"],
            "end_soc_kwh": row["end_soc_kwh"],
            "end_soc_diff_kwh": row["residual_kwh"],
            "cost_before_correction_eur": row["total_cost_eur"],
            "cost_after_correction_eur": row["adjusted_cost_eur"],
            "correction_price_eur_kwh": mc["avg_import"],
        }
        for n, row in rows.items()
    }
    results = {
        "schema_version": rb.SCHEMA_VERSION,
        "tariff_regime": "2027",
        "planner": _planner_block(runs[0][1], shas[0], results_by_run[0]),
        **calibration_ref(Path(args.calibration), rp._REPO),
        "assumptions": {
            **calibration_ref(Path(args.calibration), rp._REPO),
            "tariff_module": "tariffs_2027",
            "tariff_module_sha256": sha256_file(rp._REPO / TARIFF_FILES[0]),
            "tariff_registry_sha256": mc["t27"].registry_sha256(),
            "tariff_commit": _last_commit(TARIFF_FILES, rp._REPO),
            # fractions only: absolute battery and grid values, efficiency and wear
            # are installation data (D-0488); calibration_sha256 identifies them
            "reserve_frac": cal.reserve_frac,
            "reserve_frac_winter_nov_mar": whole["winter_frac"],
            "floor_frac": cal.floor_frac,
            "start_soc_frac": cal.start_soc_frac,
            "price_known_until_hour": args.price_known_hour,
            "end_soc_frac": args.end_soc_frac,
        },
        "end_soc_check": end_soc_check,
        "monthly": months,
        "annual": {
            "measured_only": rc._agg(
                months, lambda m: m["complete"] and not m["modelled"], names
            ),
            "modelled": rc._agg(
                months, lambda m: m["complete"] and m["modelled"], names
            ),
            "full_year": rc._agg(months, lambda m: m["complete"], names),
            "totals": {name: year_row},
        },
    }
    if args.compare:
        sides = []
        for (n, _), res, (m_rows, y_row) in zip(
            runs, results_by_run, scored, strict=True
        ):
            sides.append(
                {
                    "name": n,
                    "first_hour": res["first_hour"],
                    "trace": res["trace"],
                    "total_cost_eur": y_row["total_cost_eur"],
                    "monthly_cost": {
                        m["month"]: m["strategies"][n]["total_cost_eur"] for m in m_rows
                    },
                }
            )
        results["compare_planner"] = _planner_block(
            runs[1][1], shas[1], results_by_run[1]
        )
        results["equivalence"] = compare(
            sides[0], sides[1], whole["idx"], whole["starts"], cal.tz
        )
    if free_name:
        free = all_results[-1]
        results["comparison"] = {
            free_name: rows[free_name]
            | {"replans": free["replans"], "solve_failures": free["solve_failures"]}
        }
    privacy.SIM_ALLOWED_KEYS = privacy.SIM_ALLOWED_KEYS | EXTRA_KEYS
    check_sim_output(results)  # before anything is written
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    summary = {"planner": results["planner"]}
    if args.compare:
        eq = results["equivalence"]
        summary["equivalence"] = {
            k: v for k, v in eq.items() if k != "by_calendar_quarter"
        }
    print(json.dumps(summary))
    print(json.dumps(end_soc_check))
    return 0


if __name__ == "__main__":
    sys.exit(main())
