"""One continuous-timeline run of the planner variants (S5-*), whole 2026.

Every variant is ONE simulation over the whole bundle (modelled Jan-12 Mar rows
then measured rows): SoC, planner state and forecaster state carry across month
boundaries; months are only a reporting split. One process per variant.

    python benchmarks/2026-under-2027/runners/run_variants.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --calibration "$BENCH_CALIBRATION" \
        --out /scratch/bm/variants --planner-ref 79cf2ef [--only S5-h24,S5-zero]

Writes ``results.json`` (aggregates) and ``variants.json`` (the committed form)
to ``--out``; ``--out`` must be outside git. The reserve (0.40 local Nov-Mar,
else the calibration's reserve_frac) is a per-quarter bound by date.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import multiprocessing
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_HERE.parent / "scripts"), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import calibration_source as cs  # noqa: E402
import planner_versions as pv  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import run_planners as rp  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import check_out_path, check_sim_output  # noqa: E402

Q = st.PlannerSettings

FREE = "-free"  # suffix of the free-end (superseded) run of a variant

LABELS = {
    "S5-sigma0": "theoretical: load/PV forecast error 0 = near-perfect foresight",
    "S5-profile": "same settings as S3 (causal profile forecast, 48 h, hurdle 0)",
}

CALIBRATION_REL = cs.CANONICAL_REL  # label; the file itself lives outside git


def variants(cadence_q: int) -> dict[str, st.PlannerSettings]:
    base = {"cadence_q": cadence_q}
    return {
        "S5-h24": Q(horizon_h=24, **base),
        "S5-m002": Q(hurdle_eur_kwh=0.02, **base),
        "S5-m005": Q(hurdle_eur_kwh=0.05, **base),
        "S5-profile": Q(forecast="profile", **base),
        "S5-sigma0": Q(sigma=0.0, **base),  # theoretical: near-perfect foresight
        # Hurdle 0 (the replay never sets hold threshold, export margin or the
        # charge gate: all 0), explicit.
        "S5-zero": Q(hurdle_eur_kwh=0.0, **base),
    }


class TimevarPlanner(st.PlannerStrategy):
    """PlannerStrategy whose planner calibration carries the date's reserve.

    The reserve of the decision quarter (local date) is what the LP gets for its
    whole horizon (``emergency_floor_frac`` is one constant); the simulator bounds
    the discharge by the per-quarter reserve anyway. Wear is not touched: the LP
    gets the calibration's full rate (adapter fix, ``planner_versions.py:203``).
    """

    def __init__(self, *a, starts, winter_frac, winter_months, **kw):
        super().__init__(*a, **kw)
        self._starts = starts
        self._winter = (winter_frac, tuple(winter_months))

    def act(self, ctx):
        month = self._starts[ctx.t].astimezone(ctx.cal.tz).month
        frac = self._winter[0] if month in self._winter[1] else ctx.cal.reserve_frac
        cal = dataclasses.replace(ctx.cal, reserve_frac=frac)
        return super().act(dataclasses.replace(ctx, cal=cal))


_ADAPTER = None


def init_worker(root: str, sha: str) -> None:
    global _ADAPTER
    _ADAPTER = pv.PlannerAdapter(pv.load_planner(Path(root), sha))


def run_variant(task: dict) -> dict:
    t0 = time.monotonic()
    whole = task["whole"]
    cal = st.Calibration(**whole["cal"])
    view = st.PriceView(
        whole["starts"], whole["imp"], whole["exp"], cal.tz, whole["known_hour"]
    )
    strategy = TimevarPlanner(
        task["name"],
        _ADAPTER,
        task["load_all"],
        task["pv_all"],
        task["settings"],
        starts=whole["starts"],
        winter_frac=whole["winter_frac"],
        winter_months=whole["winter_months"],
        end_index=whole["idx"][-1] + 1,
    )
    reserve = rc.reserve_array(
        cal,
        whole["starts"],
        whole["idx"],
        whole["winter_frac"],
        whole["winter_months"],
    )
    n = len(whole["idx"])
    log = Path(task["progress"]).open("a", encoding="utf-8")  # noqa: SIM115
    orig_act = strategy.act
    state = {"k": 0}

    def act(ctx):
        state["k"] += 1
        if state["k"] % 2000 == 0:
            log.write(
                f"{time.strftime('%H:%M:%S')} {task['name']} {state['k']}/{n}"
                f" replans {strategy.replans}\n"
            )
            log.flush()
        return orig_act(ctx)

    strategy.act = act
    tr = rc.simulate_timevar(
        strategy, whole["idx"], whole["load"], whole["pv"], view, cal, reserve
    )
    return {
        "name": task["name"],
        "trace": tr,
        "replans": strategy.replans,
        "solve_failures": _ADAPTER.solve_failures,
        "failure_kinds": dict(_ADAPTER.failure_kinds),
        "dropped_fields": sorted(_ADAPTER.dropped_fields),
        "seconds": round(time.monotonic() - t0, 1),
    }


def month_row(tr, mc, cal) -> dict:
    r = rb.strategy_row(
        tr,
        mc["cal"],
        mc["t27"],
        mc["prices"],
        mc["fixed_eur"],
        mc["avg_import"],
        mc["tax_rate_incl_vat"],
        mc["tax_reduction_eur"],
    )
    r["import_cost_eur"] = sum(
        i * p.import_price for i, p in zip(tr.imp, mc["prices"], strict=True)
    )
    r["export_revenue_eur"] = sum(
        e * p.export_price for e, p in zip(tr.exp, mc["prices"], strict=True)
    )
    r["battery_loss_kwh"] = sum(tr.charge) * (1 - cal.eff_charge) + sum(
        tr.discharge
    ) * (1 / cal.eff_discharge - 1)
    return r


def simulate_all(names, allv, whole, load_all, pv_all, progress, root, sha) -> dict:
    """One process per variant, all in parallel (never across time)."""
    pools = {
        n: ProcessPoolExecutor(
            max_workers=1,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=init_worker,
            initargs=(str(root), sha),
        )
        for n in names
    }
    futs = {
        n: pools[n].submit(
            run_variant,
            {
                "name": n,
                "settings": allv[n],
                "whole": whole,
                "load_all": load_all,
                "pv_all": pv_all,
                "progress": str(progress),
            },
        )
        for n in names
    }
    done = {}
    for n, f in futs.items():
        done[n] = f.result()
        pools[n].shutdown()
    return done


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--planner-ref", required=True)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--only")
    ap.add_argument(
        "--end-soc-frac",
        type=float,
        default=0.5,
        help="hard end: SoC at the trace end = this x capacity (shared option "
        "PlannerSettings.end_soc_frac); the same variants without it are run as "
        "<name>-free and kept as superseded",
    )
    ap.add_argument("--reuse", action="store_true", help="reuse traces.pkl in --out")
    ap.add_argument("--cadence-q", type=int, default=4)
    ap.add_argument("--price-known-hour", type=int, default=13)
    args = ap.parse_args(argv)
    out = Path(args.out)
    check_out_path(out)
    out.mkdir(parents=True, exist_ok=True)
    cal_path = cs.canonical(args.calibration)  # sha256 checked, outside git
    ident = rc.calibration_identity(cal_path)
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
    base = variants(args.cadence_q)
    chosen = args.only.split(",") if args.only else list(base)
    if not 0.0 <= args.end_soc_frac <= 1.0:
        raise SystemExit("--end-soc-frac must be within [0, 1]")
    allv = {}
    for n in chosen:
        allv[n] = dataclasses.replace(base[n], end_soc_frac=args.end_soc_frac)
        allv[n + FREE] = base[n]
    names = list(allv)
    cache = out / "traces.pkl"
    if args.reuse and cache.is_file():
        done = pickle.loads(cache.read_bytes())
        sha = done.pop("_sha")
    else:
        with pv.worktree(_REPO, args.planner_ref) as (root, sha):
            done = simulate_all(
                names, allv, whole, load_all, pv_all, out / "progress.log", root, sha
            )
        cache.write_bytes(pickle.dumps({**done, "_sha": sha}))
    results = assemble(
        {n: d for n, d in done.items() if not n.endswith(FREE)},
        month_jobs,
        whole,
        cal,
        allv,
        sha,
        args,
    )
    free = {n.removesuffix(FREE): d for n, d in done.items() if n.endswith(FREE)}
    if free:
        results["end_soc_check"] = end_soc_check(results, done, month_jobs, whole, cal)
        sup = assemble(
            free,
            month_jobs,
            whole,
            cal,
            {k.removesuffix(FREE): v for k, v in allv.items() if k.endswith(FREE)},
            sha,
            args,
        )
        results["superseded_free_end"] = {
            k: sup[k] for k in ("variants", "monthly", "annual")
        }
    results["assumptions"] = {"end_soc_frac": args.end_soc_frac}
    results.update(ident)
    check_sim_output(results)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({n: d["seconds"] for n, d in done.items()}))
    return 0


EXTRA_SUM = ("import_cost_eur", "export_revenue_eur", "battery_loss_kwh")


def agg_rows(months, pick, names):
    chosen = [m for m in months if pick(m)]
    out = {}
    for n in names:
        a = {
            k: sum(m["strategies"][n][k] for m in chosen)
            for k in (*rb.SUM_KEYS, *EXTRA_SUM)
        }
        a["min_soc_kwh"] = min(
            (m["strategies"][n]["min_soc_kwh"] for m in chosen), default=None
        )
        a["months"] = len(chosen)
        out[n] = a
    return out


def end_soc_check(results, done, month_jobs, whole, cal) -> dict:
    """Start/end SoC and the cost before/after the residual correction, per run.

    The official run has a hard end (difference 0); the free-end run is only a
    side comparison, corrected at the year's average import price.
    """
    mc = rb.month_context(whole)
    out = {}
    for n, d in done.items():
        row = month_row(d["trace"], mc, cal)
        out[n] = {
            "start_soc_kwh": row["start_soc_kwh"],
            "end_soc_kwh": row["end_soc_kwh"],
            "end_soc_diff_kwh": row["residual_kwh"],
            "cost_before_correction_eur": row["total_cost_eur"],
            "cost_after_correction_eur": row["adjusted_cost_eur"],
            "correction_price_eur_kwh": mc["avg_import"],
        }
    return out


def assemble(done, month_jobs, whole, cal, allv, sha, args) -> dict:
    names = list(done)
    months, pos = [], 0
    soc_in = {n: done[n]["trace"].start_soc for n in names}
    for job in month_jobs:
        n_q = len(job["idx"])
        mc = rb.month_context(job)
        rows = {}
        for n in names:
            tr = rc._slice(done[n]["trace"], pos, pos + n_q, soc_in[n])
            rows[n] = month_row(tr, mc, cal)
            soc_in[n] = tr.soc[-1] if tr.soc else soc_in[n]
        pos += n_q
        expected = st.month_quarters(job["month"], cal.tz)
        months.append(
            {
                "month": job["month"],
                "strategies": rows,
                "quarters_simulated": n_q,
                "quarters_missing": expected - n_q,
                "complete": expected == n_q,
                "modelled_quarters": job["modelled_quarters"],
                "modelled": job["modelled_quarters"] > 0,
            }
        )
    mc = rb.month_context(whole)
    totals = {n: month_row(done[n]["trace"], mc, cal) for n in names}
    return {
        "schema_version": rb.SCHEMA_VERSION,
        "tariff_regime": "2027",
        "planner": {"ref": args.planner_ref, "sha": sha},
        "variants": {
            n: {
                "label": LABELS.get(n, "planner variant"),
                "settings": dataclasses.asdict(allv[n]),
                "replans": done[n]["replans"],
                "solve_failures": done[n]["solve_failures"],
                "failure_kinds": done[n]["failure_kinds"],
                "dropped_fields": done[n]["dropped_fields"],
                "seconds": done[n]["seconds"],
            }
            for n in names
        },
        "monthly": months,
        "annual": {
            "measured_only": agg_rows(
                months, lambda m: m["complete"] and not m["modelled"], names
            ),
            "modelled": agg_rows(
                months, lambda m: m["complete"] and m["modelled"], names
            ),
            "full_year": agg_rows(months, lambda m: m["complete"], names),
            "totals": totals,
        },
    }


if __name__ == "__main__":
    sys.exit(main())
