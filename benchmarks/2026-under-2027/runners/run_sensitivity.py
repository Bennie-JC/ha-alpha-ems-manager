# ruff: noqa: E501
"""Sensitivity of the annual figure to the modelled January to 12 March part.

R and S3, each as ONE continuous run over the whole timeline, with the gap model
rows (``simulated=1``) scaled by one cross-validation error (CV) of the model:
house load +-22.6 %, PV +-8.5 %. Measured rows are never touched.

    python benchmarks/2026-under-2027/runners/run_sensitivity.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --calibration "$BENCH_CALIBRATION" \
        --work /scratch/sens --out benchmarks/2026-under-2027/results/sensitivity

Writes ``<out>.json`` and ``<out>.md`` (aggregates only).
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import continuous_planner as cp
import planner_versions as pv

from tools.simulation.privacy import check_sim_output

CV_LOAD, CV_PV = 0.226, 0.085
# case -> (load factor, PV factor)
CASES = {
    "base": (1.0, 1.0),
    "load_plus_1cv": (1 + CV_LOAD, 1.0),
    "load_minus_1cv": (1 - CV_LOAD, 1.0),
    "pv_minus_1cv": (1.0, 1 - CV_PV),
    "pv_plus_1cv": (1.0, 1 + CV_PV),
    "unfavourable_load_plus_pv_minus": (1 + CV_LOAD, 1 - CV_PV),
    "favourable_load_minus_pv_plus": (1 - CV_LOAD, 1 + CV_PV),
}


def r_task(tl: dict) -> dict:
    mc = cp.rb.month_context(tl["whole"])
    w = tl["whole"]
    reserve = cp.rc.reserve_array(tl["cal"], w["starts"], w["idx"])
    tr = cp.rc.perfect_foresight_timevar(
        w["load"], w["pv"], mc["imp_p"], mc["exp_p"], tl["cal"], reserve
    )
    return cp.score(tl, tr)


def pick(row: dict) -> dict:
    keys = (
        "adjusted_cost_eur",
        "total_cost_eur",
        "import_kwh",
        "export_kwh",
        "end_soc_kwh",
        "cycles",
    )
    return {k: row[k] for k in keys}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help="default $BENCH_CALIBRATION")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--s3-ref", default=cp.S3_REF)
    args = ap.parse_args(argv)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    tls = {}
    for case, (lf, pf) in CASES.items():
        b = work / f"bundle_{case}.csv"
        cp.scale_bundle(Path(args.bundle), b, lf, pf)
        tls[case] = cp.load_timeline(b, args.calibration)
    with pv.worktree(cp._REPO, args.s3_ref) as (root, sha):

        def s3(case):
            r = cp.run_parts(tls[case], [], str(root), sha, work, case)
            row = cp.score(tls[case], cp.to_trace(tls[case], r["traces"]))
            row["solve_failures"] = r["end_state"]["strategy"]["solve_failures"]
            print("done S3", case, flush=True)
            return case, row

        with ProcessPoolExecutor(max_workers=len(CASES)) as rp_pool:
            r_futs = {c: rp_pool.submit(r_task, tls[c]) for c in CASES}
            with ThreadPoolExecutor(max_workers=len(CASES)) as ex:
                s3_rows = dict(ex.map(s3, CASES))
            r_rows = {c: f.result() for c, f in r_futs.items()}
    cases = {c: {"R": r_rows[c], "S3": s3_rows[c]} for c in CASES}
    eur = {
        c: {n: v["adjusted_cost_eur"] for n, v in d.items()} for c, d in cases.items()
    }
    base = eur["base"]
    out = {
        "schema_version": 1,
        **cp.calibration_meta(),
        "sha": sha,
        "cv": {"house_load": CV_LOAD, "pv": CV_PV},
        "factors": {c: {"house_load": f[0], "pv": f[1]} for c, f in CASES.items()},
        "annual_eur": eur,
        "delta_vs_base_eur": {c: {n: eur[c][n] - base[n] for n in base} for c in eur},
        "range_eur": {
            n: {
                "min": min(eur[c][n] for c in eur),
                "max": max(eur[c][n] for c in eur),
            }
            for n in base
        },
        "gap_s3_minus_r_eur": {c: eur[c]["S3"] - eur[c]["R"] for c in eur},
        "detail": {c: {n: pick(v) for n, v in d.items()} for c, d in cases.items()},
        "s3_solve_failures": {c: cases[c]["S3"]["solve_failures"] for c in cases},
    }
    check_sim_output(out)
    o = Path(args.out)
    o.with_suffix(".json").write_text(json.dumps(out, indent=2) + "\n")
    o.with_suffix(".md").write_text(render_md(out))
    print(json.dumps(out["annual_eur"]))
    return 0


def render_md(out: dict) -> str:
    L = [
        "# Sensitivity of the annual figure to the modelled part (Jan 1 - Mar 12)",
        "",
        f"Calibration: `{out['calibration_file']}`, sha256 `{out['calibration_sha256']}`.",
        "",
        "R (perfect foresight, one LP) and S3 (beta.113 planner replay, one continuous",
        "run) over the whole single trace 2026-01-01 00:00 local to the last measured",
        "quarter (the 2027 rules, canonical calibration). Only the gap-model rows",
        f"(`simulated=1`) are scaled: house load by +-{out['cv']['house_load']:.1%} and",
        f"PV by -+{out['cv']['pv']:.1%} (one cross-validation error each; the CV of the",
        "model is 22.6 % for the house and 8.5 % for PV). Measured rows are unchanged.",
        "EUR = adjusted net cost (end SoC valued at the average import price).",
        "Unfavourable = load +1 CV and PV -1 CV; favourable = load -1 CV and PV +1 CV.",
        "",
        "| case | load x | PV x | R EUR | S3 EUR | R vs base | S3 vs base | S3 - R |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c, e in out["annual_eur"].items():
        d = out["delta_vs_base_eur"][c]
        f = out["factors"][c]
        L.append(
            f"| {c} | {f['house_load']:.3f} | {f['pv']:.3f} | {e['R']:.2f} | {e['S3']:.2f} "
            f"| {d['R']:+.2f} | {d['S3']:+.2f} | {out['gap_s3_minus_r_eur'][c]:.2f} |"
        )
    r = out["range_eur"]
    L += [
        "",
        "**Not the official S3 figure.** The S3 column comes from runs with a FREE end",
        "SoC (base case: end SoC 165 % of the start; per case in JSON `detail`).",
        "These runs are used only for the",
        "sensitivity spread (the change against `base`). The official S3 figure comes from",
        "the hard-end run (`end_soc_frac` 0.5, 827.42 EUR adjusted, branch",
        "`agent/benchmark-2026-c2-s3`). The base S3 value 826.32 EUR is the same",
        "free-end-SoC run as in `split_proof.md`.",
        "",
        f"Range over the cases: R {r['R']['min']:.2f} to {r['R']['max']:.2f} EUR, "
        f"S3 {r['S3']['min']:.2f} to {r['S3']['max']:.2f} EUR.",
        "",
        "Total cost (not end-SoC adjusted), kWh and end SoC per case: JSON `detail`.",
        "",
        "## Assumptions and command",
        "",
        "- Calibration, reserve by date, wear convention (the full rate per kWh",
        "  discharged DC = half the rate per DC kWh throughput)",
        "  and S3 settings as in `split_proof.md`; the planner sees the scaled series",
        "  too (the causal `profile` forecast reads the scaled measured series).",
        "- A scaled copy of the bundle is written per case outside git (`--work`);",
        "  `base` equals the continuous run of `split_proof`.",
        "- Bundle, KNMI and gap model as in `reference.md`; then:",
        "",
        "```",
        "python benchmarks/2026-under-2027/runners/run_sensitivity.py \\",
        "  --bundle /scratch/gap/model/bundle_model_15min.csv \\",
        '  --calibration "$BENCH_CALIBRATION" \\',
        "  --work /scratch/sens --out benchmarks/2026-under-2027/results/sensitivity",
        "```",
        "",
    ]
    return "\n".join(L)


if __name__ == "__main__":
    sys.exit(main())
