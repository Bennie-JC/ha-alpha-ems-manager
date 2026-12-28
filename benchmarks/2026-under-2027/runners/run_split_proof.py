# ruff: noqa: E501
"""Split-equivalence proof for S3 (beta.113 planner replay).

One continuous whole-year run against the same run cut in time with an exact
state hand-over (SoC + plan in force + counters, through a JSON file and a fresh
process per part), plus two negative controls with a broken hand-over.

    python benchmarks/2026-under-2027/runners/run_split_proof.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --calibration "$BENCH_CALIBRATION" \
        --work /scratch/proof --out benchmarks/2026-under-2027/results/split_proof

Writes ``<out>.json`` and ``<out>.md`` (aggregates only).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import continuous_planner as cp
import planner_versions as pv

from tools.simulation.privacy import check_sim_output

REPO = cp._REPO


def pos_at(tl: dict, iso: str) -> int:
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(UTC)
    w = tl["whole"]
    p = next(i for i, k in enumerate(w["idx"]) if w["starts"][k] >= t)
    assert w["starts"][w["idx"][p]] == t, iso  # the cut is on a quarter boundary
    return p


SPLIT_UTC = "2026-03-12T17:00:00Z"
QUARTER_CUTS = (  # local calendar quarter starts, 00:00 Europe/Amsterdam, in UTC
    "2026-03-31T22:00:00Z",
    "2026-06-30T22:00:00Z",
    "2026-09-30T22:00:00Z",
)
# name -> (cut times UTC, reset_soc, drop_plan, role)
VARIANTS = {
    "continuous": ((), False, False, "reference"),
    "split_0312": ((SPLIT_UTC,), False, False, "proof"),
    "split_quarters": (QUARTER_CUTS, False, False, "proof"),
    "split_0312_and_quarters": ((SPLIT_UTC, *QUARTER_CUTS), False, False, "proof"),
    "split_17h30_full_handover": (("2026-03-12T17:30:00Z",), False, False, "proof"),
    "control_17h30_plan_dropped": (("2026-03-12T17:30:00Z",), False, True, "control"),
    "control_0312_soc_reset": ((SPLIT_UTC,), True, False, "control"),
}


def digest(xs) -> str:
    return hashlib.sha256(json.dumps(xs).encode()).hexdigest()[:16]


def runner_lines(out: dict) -> list[str]:
    c = out.get("runner_comparison")
    if not c:
        return []
    d = c["diff_vs_runner"]
    ref = out["variants"]["continuous"]
    start = ref["end_soc_kwh"] - ref["residual_kwh"]

    def pct(kwh: float) -> str:  # relative only: kWh would reveal the battery size
        return f"{100 * kwh / start:.2f} %"

    return [
        "## Continuous run equals the S3 runner",
        "",
        "The `continuous` variant (one part, wrapper) against the result file of",
        "`run_continuous_planner.py` on the same bundle:",
        "",
        "| | wrapper continuous | S3 runner | diff |",
        "|---|---|---|---|",
        f"| total cost EUR | {out['variants']['continuous']['total_cost_eur']:.4f} "
        f"| {c['runner_total_cost_eur']:.4f} | {d['total_cost_eur']:+.6f} |",
        f"| adjusted cost EUR | {out['variants']['continuous']['adjusted_cost_eur']:.4f} "
        f"| {c['runner_adjusted_cost_eur']:.4f} | {d['adjusted_cost_eur']:+.6f} |",
        f"| end SoC vs start | {pct(out['variants']['continuous']['end_soc_kwh'])} "
        f"| {pct(c['runner_end_soc_kwh'])} | {d['end_soc_kwh']:+.6f} kWh |",
        "",
        "The runner figure above is the same free-end-SoC comparison run (end SoC",
        "165 % of the start), not the official hard-end S3 figure (827.42 EUR adjusted, branch",
        "`agent/benchmark-2026-c2-s3`). The `s3.json` committed on the base branch at that",
        "time (838.00 EUR total) came from an older basis, so the proof compared against a",
        "fresh runner run on the same bundle and calibration instead.",
        "",
        f"Re-plans equal: {c['replans_equal']}; equal within rounding: "
        f"{c['equal_within_rounding']}. To repeat against another runner result",
        "(for example the final hard-end `s3.json`), one command, no re-run:",
        "",
        "```",
        "python benchmarks/2026-under-2027/runners/run_split_proof.py --compare-only \\",
        "  --bundle /scratch/gap/model/bundle_model_15min.csv \\",
        '  --calibration "$BENCH_CALIBRATION" \\',
        "  --work /scratch/proof --runner-results PATH/s3.json \\",
        "  --out benchmarks/2026-under-2027/results/split_proof",
        "```",
        "",
    ]


def render_md(out: dict, args) -> str:
    v = out["variants"]
    L = [
        "# S3 split-equivalence proof (beta.113 planner replay)",
        "",
        f"Calibration: `{out['calibration_file']}`, sha256 `{out['calibration_sha256']}`.",
        "",
        "Director rule: a time split is only allowed with an exact hand-over of the",
        "full state and must not change the result. S3 was run once over the whole",
        f"year ({out['quarters']} quarters, 2026-01-01 00:00 local to the last measured",
        "quarter, modelled January to 12 March rows then measured rows) and again cut",
        "in parts. Every part runs in a fresh process and starts only from the JSON",
        "state file the previous part wrote.",
        "",
        "| variant | parts | adjusted EUR | diff EUR | end SoC vs start | end SoC diff kWh | quarters differing | end state equal | result |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, r in v.items():
        res = (
            "bit-identical"
            if r["bit_identical"]
            else ("equal" if r["equal_within_rounding"] else "DIFFERS")
        )
        L.append(
            f"| {name} ({r['role']}) | {r['parts']} | {r['adjusted_cost_eur']:.4f} "
            f"| {r['adjusted_cost_diff_eur']:+.6f} "
            f"| {100 * r['end_soc_kwh'] / (r['end_soc_kwh'] - r['residual_kwh']):.2f} % "
            f"| {r['end_soc_diff_kwh']:+.6f} | {r['quarters_differing']} "
            f"| {all(r['end_state_equal'].values())} | {res} |"
        )
    L += [
        "",
        "**Not the official S3 figure.** The S3 numbers in this file (826.3183 EUR",
        "adjusted, 828.4283 EUR total) come from a run with a FREE end SoC (end SoC",
        "165 % of the start). This run is used only",
        "to prove that split = continuous. The official S3 figure comes from the hard-end",
        "run (`end_soc_frac` 0.5, 827.42 EUR adjusted, branch `agent/benchmark-2026-c2-s3`).",
        "",
        f"Verdict: {json.dumps(out['verdict'])}",
        "",
        *runner_lines(out),
        f"Planner: git `{out['sha']}` (release 1.0.0-beta.113), start SoC "
        "from the calibration.",
        "Total cost (not end-SoC adjusted) and flows per variant are in the JSON.",
        "",
        "## State handed over, and what the harness does not have",
        "",
        "Handed over exactly (floats round-trip through JSON without loss):",
        "",
        "- battery SoC (kWh) at the cut;",
        "- the open-loop plan in force (planned charge and discharge per quarter of the",
        "  last re-plan), the quarter it was made at, the re-plan and solve-failure",
        "  counters (planner adapter internal state).",
        "",
        "Not state in this harness (a pure function of the timeline, so nothing to",
        "hand over; each part gets the same whole-year inputs):",
        "",
        "- value of stored energy: the terminal slope is recomputed at every re-plan",
        "  from the price view (25th percentile of the horizon prices, trailing 7-day",
        "  mean); the end-SoC valuation is accounting on the whole trace;",
        "- load and PV forecasts: the runner's causal `profile` forecast (mean of the",
        "  same quarter on earlier days, from measured quarters before the decision",
        "  quarter only; no seed, no learning, no bias or capacity model);",
        "- reserve: a function of the local date, also per step over the 48 h horizon;",
        "- planner LP: no module state; a fresh model per solve.",
        "",
        "**Lost / not covered.** The replay does not contain the production",
        "forecasters' learned data (load, PV, bias, capacity learners), the boiler",
        "and EV buffer state, or the coordinator's internal state: the benchmark",
        "replays the LP only (no comfort loads, README of the benchmark). This proof",
        "therefore shows that the BENCHMARK replay of S3 splits exactly; it does not",
        "prove that the production integration can hand over its learned state. For",
        "the production code that statement is not made here.",
        "",
        "R (perfect foresight) is one LP over the whole timeline with no running",
        "state; a split of it is a different optimisation (the optimum of the whole",
        "is not the sum of optima of the parts), so no split proof applies to R.",
        "",
        "## Controls (broken hand-over must be detected)",
        "",
        "- `control_17h30_plan_dropped`: cut at a quarter that is not on the hourly",
        "  re-plan grid, SoC handed over but the plan in force dropped (the part",
        "  re-plans immediately). `split_17h30_full_handover` is the same cut with the",
        "  full state. Cuts at 17:00 UTC and the quarter boundaries fall on the hourly",
        "  re-plan grid, where a dropped plan would not show.",
        "- `control_0312_soc_reset`: the part starts from the calibration start SoC.",
        "",
        "## Assumptions and command",
        "",
        "- Canonical calibration (kept outside git; capacity, power, AC and grid",
        "  limits, efficiency, reserve by local date, floor, start SoC and wear rate",
        "  are installation data and not repeated here; runner convention wear =",
        "  rate x (DC charged + DC discharged) / 2).",
        "- Settings: the S3 runner's own (`run_continuous_planner.py`): horizon 48 h,",
        "  re-plan every 4 quarters, `profile` forecast, prices visible from 13:00",
        "  local. The parts run the runner's `SeasonalReserve` strategy through the",
        "  thin wrapper `continuous_planner.py`.",
        "- Gap model `model_gap.py` (simulated=1), KNMI sha256",
        "  `0d13fc0247dfdfc1a085fffff9f1904fb5c2d50bd6388d8625ea480d2025fb2b`.",
        "- Bundle, KNMI fetch and gap model as in `reference.md`; then:",
        "",
        "```",
        "python benchmarks/2026-under-2027/runners/run_split_proof.py \\",
        "  --bundle /scratch/gap/model/bundle_model_15min.csv \\",
        '  --calibration "$BENCH_CALIBRATION" \\',
        "  --work /scratch/proof --out benchmarks/2026-under-2027/results/split_proof",
        "```",
        "",
    ]
    return "\n".join(L)


def compare_runner(ref_row: dict, ref: dict, path: Path) -> dict:
    """The continuous run of this wrapper against the S3 runner's own result."""
    t = json.loads(path.read_text())["annual"]["totals"]["S3"]
    keys = (
        "total_cost_eur",
        "adjusted_cost_eur",
        "import_kwh",
        "export_kwh",
        "end_soc_kwh",
        "cycles",
    )
    diffs = {k: ref_row[k] - t[k] for k in keys}
    replans = ref["end_state"]["strategy"]["replans"]
    return {
        "runner_total_cost_eur": t["total_cost_eur"],
        "runner_adjusted_cost_eur": t["adjusted_cost_eur"],
        "runner_end_soc_kwh": t["end_soc_kwh"],
        "diff_vs_runner": diffs,
        "replans_equal": replans == json.loads(path.read_text())["planner"]["replans"],
        "equal_within_rounding": all(abs(v) < 0.005 for k, v in diffs.items()),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help="default $BENCH_CALIBRATION")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--s3-ref", default=cp.S3_REF)
    ap.add_argument("--jobs", type=int, default=len(VARIANTS))
    ap.add_argument(
        "--runner-results",
        help="results.json / s3.json of run_continuous_planner.py to compare with",
    )
    ap.add_argument(
        "--compare-only",
        action="store_true",
        help="reuse the runs of an earlier invocation (--work/runs.pkl); only redo "
        "the comparison with --runner-results and rewrite the outputs",
    )
    args = ap.parse_args(argv)
    work = Path(args.work)
    tl = cp.load_timeline(Path(args.bundle), args.calibration)
    n = len(tl["whole"]["idx"])
    if args.compare_only:
        saved = pickle.loads((work / "runs.pkl").read_bytes())
        runs, sha = saved["runs"], saved["sha"]
    else:
        with pv.worktree(REPO, args.s3_ref) as (root, sha):

            def go(name):
                cuts, reset, drop, _ = VARIANTS[name]
                r = cp.run_parts(
                    tl,
                    [pos_at(tl, c) for c in cuts],
                    str(root),
                    sha,
                    work,
                    name,
                    reset_soc=reset,
                    drop_plan=drop,
                )
                print("done", name, flush=True)
                return name, r

            with ThreadPoolExecutor(max_workers=args.jobs) as ex:
                runs = dict(ex.map(go, VARIANTS))
        (work / "runs.pkl").write_bytes(pickle.dumps({"runs": runs, "sha": sha}))
    ref = runs["continuous"]
    ref_tr = cp.to_trace(tl, ref["traces"])
    ref_row = cp.score(tl, ref_tr)
    rows = {}
    for name, (cuts, reset, drop, role) in VARIANTS.items():
        r = runs[name]
        tr = cp.to_trace(tl, r["traces"])
        row = cp.score(tl, tr)
        diffs = {
            f: max(
                (
                    abs(a - b)
                    for a, b in zip(r["traces"][f], ref["traces"][f], strict=True)
                ),
                default=0.0,
            )
            for f in cp.TRACE_FIELDS
        }
        differing = sum(
            1
            for i in range(n)
            if any(r["traces"][f][i] != ref["traces"][f][i] for f in cp.TRACE_FIELDS)
        )
        es, rs = r["end_state"], ref["end_state"]
        same_state = {
            "soc_kwh": es["soc_kwh"] == rs["soc_kwh"],
            "plan_in_force": es["strategy"]["plan_charge"]
            == rs["strategy"]["plan_charge"]
            and es["strategy"]["plan_discharge"] == rs["strategy"]["plan_discharge"],
            "plan_t0": es["strategy"]["plan_t0"] == rs["strategy"]["plan_t0"],
            "replans": es["strategy"]["replans"] == rs["strategy"]["replans"],
            "solve_failures": es["strategy"]["solve_failures"]
            == rs["strategy"]["solve_failures"],
        }
        rows[name] = {
            "role": role,
            "parts": len(cuts) + 1,
            "cuts_utc": list(cuts),
            "reset_soc_control": reset,
            "drop_plan_control": drop,
            "adjusted_cost_eur": row["adjusted_cost_eur"],
            "total_cost_eur": row["total_cost_eur"],
            "import_kwh": row["import_kwh"],
            "export_kwh": row["export_kwh"],
            "end_soc_kwh": row["end_soc_kwh"],
            "cycles": row["cycles"],
            "replans": es["strategy"]["replans"],
            "solve_failures": es["strategy"]["solve_failures"],
            "adjusted_cost_diff_eur": row["adjusted_cost_eur"]
            - ref_row["adjusted_cost_eur"],
            "total_cost_diff_eur": row["total_cost_eur"] - ref_row["total_cost_eur"],
            "end_soc_diff_kwh": row["end_soc_kwh"] - ref_row["end_soc_kwh"],
            "residual_kwh": row["residual_kwh"],
            "residual_diff_kwh": row["residual_kwh"] - ref_row["residual_kwh"],
            "max_abs_trace_diff_kwh": diffs,
            "quarters_differing": differing,
            "end_state_equal": same_state,
            "trace_fingerprint": digest([r["traces"][f] for f in cp.TRACE_FIELDS]),
            "equal_within_rounding": abs(
                row["adjusted_cost_eur"] - ref_row["adjusted_cost_eur"]
            )
            < 0.005
            and abs(row["end_soc_kwh"] - ref_row["end_soc_kwh"]) < 1e-6
            and all(same_state.values()),
            "bit_identical": differing == 0 and all(same_state.values()),
        }
    proof = [v for v in rows.values() if v["role"] == "proof"]
    controls = [v for v in rows.values() if v["role"] == "control"]
    out = {
        "schema_version": 1,
        **cp.calibration_meta(),
        "ref": cp.S3_REF,
        "sha": sha,
        "quarters": n,
        "verdict": {
            "proof_variants_equal": all(v["equal_within_rounding"] for v in proof),
            "proof_variants_bit_identical": all(v["bit_identical"] for v in proof),
            "controls_detect_broken_handover": all(
                not v["equal_within_rounding"] for v in controls
            ),
        },
        "variants": rows,
    }
    if args.runner_results:
        out["runner_comparison"] = compare_runner(
            ref_row, ref, Path(args.runner_results)
        )
    check_sim_output(out)
    o = Path(args.out)
    o.with_suffix(".json").write_text(json.dumps(out, indent=2) + "\n")
    o.with_suffix(".md").write_text(render_md(out, args))
    print(json.dumps(out["verdict"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
