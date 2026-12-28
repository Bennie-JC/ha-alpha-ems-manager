"""Causal planner variants of J_causal: forecast horizon x minimum trade margin.

J_causal (``runners/run_joint.py``) is the causal rolling-horizon LP that plans the
battery and the flexible boiler together: horizon 48 h, re-plan every hour, and NO
trade margin (its LP has no hurdle term, so the margin is 0 EUR/kWh). The
variants re-run exactly that planner (``run_joint.run_causal``: same forecasts,
same ``PriceView`` causality, same hard end SoC, same reserve and floor, same
executor physics) with

* horizon 24 h or 48 h, and
* a minimum trade margin of 0, 0.02 or 0.05 EUR per AC kWh charged from the grid.

The margin is the production planner's ``hurdle_eur_kwh``
(``ems/optimizer/model.py``): a planning cost on ``grid_charge >= charge_ac -
pv_used``; PV-sourced charging carries none. It is a planning hurdle only: the
reported cost is the real cash cost (``run_joint.joint_row``), never the margin.
A variant with margin 0 runs the unmodified ``run_joint.joint_lp``, so
``h48-m000`` is J_causal itself.

Two steps (``--out`` outside git, private bundle outside git):

    python benchmarks/2026-under-2027/scripts/causal_variants.py run \\
        --bundle BUNDLE.csv \\
        --calibration "$BENCH_CALIBRATION" \\
        --out /scratch/cv/runs --variants h24-m000,h24-m002,h24-m005 --jobs 3
    python benchmarks/2026-under-2027/scripts/causal_variants.py table \\
        --runs /scratch/cv/runs --out /scratch/cv/table

``run`` writes one aggregate JSON per variant; ``table`` checks that every run
used the same inputs and writes ``causal_variants.json`` and ``causal_variants.md``
(EUR, ratios and cycle counts only), with the differences to the committed
official J_causal, S3 and J_perfect figures (``results/joint.json``,
``results/s3.json``).
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_BASE = _HERE.parent
_RESULTS = _BASE / "results"
_RUNNERS = _BASE / "runners"
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_RUNNERS))
sys.path.insert(0, str(_BASE.parent.parent))

import calibration_source as cs  # noqa: E402
import flex_loads as fl  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import run_joint as rj  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation import privacy  # noqa: E402

DT = st.DT_H
TOL = 1e-6
HORIZONS_H = (24, 48)
MARGINS_EUR_KWH = (0.0, 0.02, 0.05)
OFFICIAL = {"J_causal": "joint.json", "S3": "s3.json"}
J_PERFECT = "J_perfect_foresight_theoretical"


def variant_key(horizon_h: int, margin: float) -> str:
    """``h24-m002`` style id (margin in EUR cents per kWh, three digits)."""
    return f"h{horizon_h}-m{round(margin * 100):03d}"


VARIANTS = {variant_key(h, m): (h, m) for h in HORIZONS_H for m in MARGINS_EUR_KWH}


# ------------------------------------------------------------------ margin LP


def margin_lp(
    *,
    margin,
    pv,
    base,
    imp_p,
    exp_p,
    soc0,
    lo_soc,
    cal,
    spec,
    tank0,
    tank_end,
    tank_on,
    draw,
    weeks,
    soc_terminal,
    tank_terminal,
):
    """``run_joint.joint_lp`` plus a grid-charge column carrying ``margin``.

    Columns and rows are those of ``joint_lp`` (same order); the only additions
    are ``GC`` (one per quarter, cost ``margin``) and the row
    ``GC_t >= C_t - (pv_t - U_t)`` (the charge PV does not cover, as the
    production LP's ``grid_charge >= charge_ac - pv_used``).
    """
    import highspy
    import numpy as np

    n = len(pv)
    bo = spec.boiler
    cap = bo.capacity_kwh_th
    inf = highspy.kHighsInf
    C, D, G, E, S, U, B, L, T, K = (i * n for i in range(10))
    W = 10 * n
    GC = W + len(weeks)
    ncol = GC + n
    imp_p, exp_p = np.asarray(imp_p), np.asarray(exp_p)
    cost = np.zeros(ncol)
    cost[D : D + n] = cal.wear_eur_per_dc_kwh / cal.eff_discharge
    cost[G : G + n] = imp_p
    cost[E : E + n] = -exp_p
    tie = 1e-7 / max(n, 1) * np.arange(n)
    cost[B : B + n] = imp_p + tie
    cost[L : L + n] = imp_p + tie
    cost[K : K + n] = rj.PENALTY
    cost[W:GC] = rj.PENALTY
    cost[GC : GC + n] = margin
    if soc_terminal[0] == "slope":
        cost[S + n - 1] -= soc_terminal[1]
    lower = np.zeros(ncol)
    upper = np.full(ncol, inf)
    on = np.asarray(tank_on, dtype=bool)
    lower[S : S + n] = lo_soc
    upper[S : S + n] = cal.capacity_kwh
    upper[C : C + n] = cal.max_charge_kw * DT
    upper[D : D + n] = cal.max_discharge_kw * DT
    upper[U : U + n] = pv
    upper[G : G + n] = cal.grid_limit_kw * DT
    el = bo.element_kw * DT
    upper[B : B + n] = np.where(on, el, 0.0)
    in_week = np.zeros(n, dtype=bool)
    for pos, _, _ in weeks:
        in_week[pos] = True
    upper[L : L + n] = np.where(on & in_week, el, 0.0)
    upper[T : T + n] = cap
    upper[K : K + n] = np.where(on, inf, 0.0)
    if soc_terminal[0] == "equal":
        target = soc0 if soc_terminal[1] is None else soc_terminal[1]
        lower[S + n - 1] = upper[S + n - 1] = target
    elif soc_terminal[0] == "min":
        lower[S + n - 1] = max(lower[S + n - 1], soc_terminal[1])
    if tank_terminal == "equal":
        lower[T + n - 1] = upper[T + n - 1] = tank_end
    else:
        lower[T + n - 1] = tank_end

    rows, cols, vals, rlo, rup = [], [], [], [], []
    r = 0

    def add(entries, lo, hi):
        nonlocal r
        for c, v in entries:
            rows.append(r)
            cols.append(c)
            vals.append(v)
        rlo.append(lo)
        rup.append(hi)
        r += 1

    loss = bo.standing_loss_kw * DT
    limit = cal.inverter_ac_max_kw * DT
    for t in range(n):
        add(
            [
                (G + t, 1.0),
                (E + t, -1.0),
                (C + t, -1.0),
                (D + t, 1.0),
                (U + t, -1.0),
                (B + t, -1.0),
                (L + t, -1.0),
            ],
            base[t] - pv[t],
            base[t] - pv[t],
        )
        e = [(S + t, 1.0), (C + t, -cal.eff_charge), (D + t, 1.0 / cal.eff_discharge)]
        rhs = 0.0
        if t:
            e.append((S + t - 1, -1.0))
        else:
            rhs = soc0
        add(e, rhs, rhs)
        add(
            [(C + t, -1.0), (D + t, 1.0), (U + t, -1.0)],
            -limit - pv[t],
            limit - pv[t],
        )
        e = [(T + t, 1.0), (B + t, -bo.cop), (K + t, -1.0)]
        rhs = -draw[t] - (loss if on[t] else 0.0)
        if t:
            e.append((T + t - 1, -1.0))
        else:
            rhs += tank0
        add(e, rhs, rhs)
        add([(B + t, 1.0), (L + t, 1.0)], -inf, el)
        add(
            [(B + t, 1.0), (L + t, 1.0)],
            -inf,
            max(0.0, cal.grid_limit_kw * DT - base[t]),
        )
        # margin: GC_t - C_t - U_t >= -pv_t  (GC >= C - pv_used, pv_used = pv - U)
        add([(GC + t, 1.0), (C + t, -1.0), (U + t, -1.0)], -pv[t], inf)
    for w, (pos, need, required) in enumerate(weeks):
        e = [(L + p, 1.0) for p in pos]
        if required:
            add([*e, (W + w, 1.0)], need, need)
        else:
            add(e, -inf, need)
            upper[W + w] = 0.0
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = ncol, r
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = cost, lower, upper
    lp.row_lower_, lp.row_upper_ = np.array(rlo), np.array(rup)
    order = np.lexsort((np.asarray(rows), np.asarray(cols)))
    ci, ri, vv = (
        np.asarray(cols)[order],
        np.asarray(rows)[order],
        np.asarray(vals)[order],
    )
    starts = np.searchsorted(ci, np.arange(ncol + 1)).astype(np.int32)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_ = starts
    lp.a_matrix_.index_ = ri.astype(np.int32)
    lp.a_matrix_.value_ = vv
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", 1)
    h.passModel(lp)
    h.run()
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        raise RuntimeError(f"joint LP not optimal: {h.getModelStatus()}")
    x = np.asarray(h.getSolution().col_value)
    sl = lambda o: x[o : o + n].tolist()  # noqa: E731
    return {
        "c": sl(C),
        "d": sl(D),
        "imp": sl(G),
        "exp": sl(E),
        "soc": sl(S),
        "cur": sl(U),
        "B": sl(B),
        "L": sl(L),
        "tank": sl(T),
        "K": sl(K),
        "gc": sl(GC),
    }


def lp_for(margin: float, record: list | None = None):
    """The LP a variant plans with: ``joint_lp`` at margin 0, else ``margin_lp``.

    ``record`` (tests only) receives the import prices of every LP call.
    """
    if margin < 0:
        raise ValueError("the trade margin must be >= 0")
    solve = rj.joint_lp if margin == 0 else functools.partial(margin_lp, margin=margin)
    if record is None:
        return solve

    def spy(**kw):
        record.append(list(kw["imp_p"]))
        return solve(**kw)

    return spy


@contextlib.contextmanager
def planner_lp(margin: float, record: list | None = None):
    """Let ``run_joint.run_causal`` plan with the variant's LP, then restore it.

    ``run_causal`` reaches the LP through ``run_joint._plan`` ->
    ``run_joint.joint_lp`` (a module global); swapping that global is the only
    change, so forecasts, prices, hard end and executor stay those of J_causal.
    """
    original = rj.joint_lp
    rj.joint_lp = lp_for(margin, record)
    try:
        yield
    finally:
        rj.joint_lp = original


def run_variant_trace(env, horizon_h: int, margin: float, record=None):
    """One causal trace of ``env`` (hard end SoC = start SoC)."""
    with planner_lp(margin, record):
        tr, meta = rj.run_causal(env, horizon_h=horizon_h, hard_end=True)
    rj.check_battery(tr, env.cal, env.reserve, env.pv)  # floor, reserve, AC port
    return tr, meta


def grid_charge_cycles(tr, pv, cal) -> float:
    """How much the battery trades: equivalent full charges from the grid.

    Grid charge per quarter = ``max(0, charge - pv_used)`` (the margin's base,
    as the production LP), stored DC energy over the capacity. A count of
    cycles, never an energy amount, so it may be published.
    """
    grid = sum(
        max(0.0, c - (p - u)) for c, p, u in zip(tr.charge, pv, tr.curtail, strict=True)
    )
    return grid * cal.eff_charge / cal.capacity_kwh


# ------------------------------------------------------------------ inputs


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_timeline(bundle_path: Path, cal_path: Path, prices_path: Path, known_hour=13):
    """The one timeline as ``run_joint.main`` builds it: ``(whole, spec, bundle,
    month_jobs)``."""
    cal = st.load_calibration(cal_path)
    winter_frac, winter_months = rc.winter_rule(cal_path)
    spec = fl.load_flex_spec(cal_path)
    bundle = rb.read_bundle(bundle_path)
    p_starts, p_market = rb.read_prices(prices_path)
    month_jobs = rb.build_jobs(bundle, p_starts, p_market, cal, None, known_hour)
    whole = dict(month_jobs[0])
    whole["idx"] = [i for j in month_jobs for i in j["idx"]]
    whole["load"] = [x for j in month_jobs for x in j["load"]]
    whole["pv"] = [x for j in month_jobs for x in j["pv"]]
    whole["winter_frac"], whole["winter_months"] = winter_frac, winter_months
    assert whole["idx"] == sorted(whole["idx"])
    sub = {p_starts[i]: bundle[p_starts[i]] for i in whole["idx"]}
    return whole, spec, sub, month_jobs


def report_variant(tr, meta, env, spec, month_jobs, horizon_h, margin) -> dict:
    """EUR, ratios and counts of one trace: per month and for the whole trace."""
    months, pos, soc_in, tank_in = [], 0, tr.start_soc, tr.tank_start
    keep = ("total_cost_eur", "adjusted_cost_eur", "wear_eur", "cycles")
    for job in month_jobs:
        n_q = len(job["idx"])
        part = rj._slice(tr, pos, pos + n_q, soc_in)
        part.tank_start = tank_in
        row = rj.joint_row(part, pos, pos + n_q, env, rb.month_context(job), spec, "")
        months.append({"month": job["month"], **{k: row[k] for k in keep}})
        soc_in, tank_in = part.soc[-1], part.tank[-1]
        pos += n_q
    assert pos == env.n
    total = rj.joint_row(tr, 0, env.n, env, rb.month_context(env.job), spec, "")
    return {
        "horizon_h": horizon_h,
        "margin_eur_kwh": margin,
        "monthly": months,
        "totals": {
            **{k: total[k] for k in keep},
            "end_soc_deviation": total["end_soc_kwh"] - total["start_soc_kwh"],
            "grid_charge_cycles": grid_charge_cycles(tr, env.pv, env.cal),
            "replans": meta["replans"],
            "terminal_fallbacks": meta["fallbacks"],
        },
    }


# ------------------------------------------------------------------ output check

OUTPUT_KEYS = frozenset(
    {
        "schema_version",
        "tariff_regime",
        "status",
        "kind",
        "note",
        "calibration_file",
        "calibration_sha256",
        "inputs_sha256",
        "bundle",
        "prices",
        "calibration",
        "planner_code",
        "run_joint",
        "causal_variants",
        "official_sources",
        "official",
        "assumptions",
        "planner",
        "horizon_h",
        "margin_eur_kwh",
        "cadence_q",
        "price_known_until_hour",
        "forecast",
        "end_condition",
        "reserve",
        "margin_meaning",
        "variants",
        "monthly",
        "month",
        "totals",
        "total_cost_eur",
        "adjusted_cost_eur",
        "wear_eur",
        "cycles",
        "end_soc_deviation",
        "grid_charge_cycles",
        "replans",
        "terminal_fallbacks",
        "soc_equal_tank_equal",
        "soc_equal_tank_min",
        "soc_min_tank_min",
        "vs_J_causal_eur",
        "vs_S3_eur",
        "vs_J_perfect_eur",
        "runtime_s",
        "baseline_check",
        "J_causal",
        "S3",
        J_PERFECT,
    }
)
_ENTITY_ID = re.compile(r"(?<![\w.])[a-z][a-z0-9_]*\.[a-z0-9_]+(?![\w.])")
_VARIANT_KEY = re.compile(r"h\d{2}-m\d{3}")


def check_output(node) -> None:
    """Refuse a key outside ``OUTPUT_KEYS`` (variant ids excepted), any key with
    ``kwh`` other than the margin price, and any string shaped like an entity id
    or an absolute path."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not isinstance(key, str) or (
                key not in OUTPUT_KEYS and not _VARIANT_KEY.fullmatch(key)
            ):
                raise privacy.PrivacyError("output key outside the allow-list")
            if "kwh" in key and key != "margin_eur_kwh":
                raise privacy.PrivacyError("energy quantities are not published")
            check_output(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            check_output(item)
    elif isinstance(node, str) and (
        _ENTITY_ID.search(node) or node.startswith("/") or "/scratch" in node
    ):
        raise privacy.PrivacyError("output string looks like an entity id or path")


# ------------------------------------------------------------------ run


def _run_one(args):
    key, whole, spec, bundle, month_jobs = args
    horizon_h, margin = VARIANTS[key]
    t0 = time.time()
    env = rj.Env(whole, spec, bundle)
    tr, meta = run_variant_trace(env, horizon_h, margin)
    rj.check_flex(tr, spec, env.draw, env.tank_on, env.weeks, env.boiler_meas)
    rep = report_variant(tr, meta, env, spec, month_jobs, horizon_h, margin)
    rep["totals"]["runtime_s"] = round(time.time() - t0, 1)
    return key, rep


def cmd_run(args) -> int:
    out = Path(args.out)
    privacy.check_out_path(out)
    cal_path = cs.canonical(args.calibration)  # sha256 checked, outside git
    keys = args.variants.split(",")
    unknown = [k for k in keys if k not in VARIANTS]
    if unknown:
        raise SystemExit(f"unknown variants {unknown}; known: {sorted(VARIANTS)}")
    whole, spec, sub, month_jobs = load_timeline(
        Path(args.bundle), cal_path, Path(args.prices), args.price_known_hour
    )
    inputs = {
        "bundle": sha256(Path(args.bundle)),
        "prices": sha256(Path(args.prices)),
        "calibration": sha256(cal_path),
        "planner_code": {
            "run_joint": sha256(_RUNNERS / "run_joint.py"),
            "causal_variants": sha256(Path(__file__)),
        },
    }
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=min(args.jobs, len(keys))) as pool:
        for key, rep in pool.map(
            _run_one, [(k, whole, spec, sub, month_jobs) for k in keys]
        ):
            rep["inputs_sha256"] = inputs
            rep["price_known_until_hour"] = args.price_known_hour
            check_output(rep)
            (out / f"{key}.json").write_text(json.dumps(rep, indent=2) + "\n")
            t = rep["totals"]
            print(
                f"{key} total {t['total_cost_eur']:.2f} EUR cycles {t['cycles']:.1f}"
                f" end_dev {t['end_soc_deviation']:+.2e} {t['runtime_s']} s",
                flush=True,
            )
    return 0


# ------------------------------------------------------------------ table


def _official(results_dir: Path) -> tuple[dict, dict]:
    """Official whole-trace totals and monthly totals of J_causal, S3, J_perfect."""
    joint = json.loads((results_dir / OFFICIAL["J_causal"]).read_text())
    s3 = json.loads((results_dir / OFFICIAL["S3"]).read_text())
    totals = {
        "J_causal": joint["annual"]["totals"]["J_causal"]["total_cost_eur"],
        "S3": s3["annual"]["totals"]["S3"]["total_cost_eur"],
        J_PERFECT: joint["annual"]["totals"][J_PERFECT]["total_cost_eur"],
    }
    monthly = {
        "J_causal": {
            m["month"]: m["strategies"]["J_causal"]["total_cost_eur"]
            for m in joint["monthly"]
        },
        "S3": {
            m["month"]: m["strategies"]["S3"]["total_cost_eur"] for m in s3["monthly"]
        },
    }
    for src in (joint, s3):
        if src.get("calibration_sha256") != cs.CANONICAL_SHA256:
            raise SystemExit("an official source was not run on the canonical file")
    return totals, monthly


def build_table(runs: dict, results_dir: Path) -> dict:
    """Combine per-variant runs (all six, same inputs) with the official figures."""
    missing = sorted(set(VARIANTS) - set(runs))
    if missing:
        raise ValueError(f"missing variant runs: {missing}")
    inputs = {json.dumps(r["inputs_sha256"], sort_keys=True) for r in runs.values()}
    if len(inputs) != 1:
        raise ValueError("the variant runs used different inputs")
    inputs = json.loads(inputs.pop())
    if inputs["calibration"] != cs.CANONICAL_SHA256:
        raise ValueError("a variant run did not use config/calibration.2026.json")
    off, off_m = _official(results_dir)
    variants = {}
    for key in sorted(runs, key=lambda k: VARIANTS[k]):
        r = runs[key]
        t = r["totals"]
        if abs(t["end_soc_deviation"]) > 1e-4:
            raise ValueError(f"{key} does not end at the start SoC")
        tot = t["total_cost_eur"]
        variants[key] = {
            "horizon_h": r["horizon_h"],
            "margin_eur_kwh": r["margin_eur_kwh"],
            "totals": {
                **{
                    k: t[k] for k in ("total_cost_eur", "adjusted_cost_eur", "wear_eur")
                },
                "cycles": t["cycles"],
                "grid_charge_cycles": t["grid_charge_cycles"],
                "end_soc_deviation": t["end_soc_deviation"],
                "replans": t["replans"],
                "terminal_fallbacks": t["terminal_fallbacks"],
                "vs_J_causal_eur": tot - off["J_causal"],
                "vs_S3_eur": tot - off["S3"],
                "vs_J_perfect_eur": tot - off[J_PERFECT],
            },
            "monthly": [
                {
                    "month": m["month"],
                    "total_cost_eur": m["total_cost_eur"],
                    "wear_eur": m["wear_eur"],
                    "cycles": m["cycles"],
                    "vs_J_causal_eur": m["total_cost_eur"]
                    - off_m["J_causal"][m["month"]],
                    "vs_S3_eur": m["total_cost_eur"] - off_m["S3"][m["month"]],
                }
                for m in r["monthly"]
            ],
        }
    base = variants[variant_key(48, 0.0)]["totals"]["total_cost_eur"]
    result = {
        "schema_version": 1,
        "tariff_regime": "2027",
        "status": "sensitivity runs of the causal J_causal planner; not official",
        "calibration_file": cs.CANONICAL_LABEL,
        "calibration_sha256": inputs["calibration"],
        "inputs_sha256": inputs,
        "official_sources": {
            "J_causal": sha256(results_dir / OFFICIAL["J_causal"]),
            "S3": sha256(results_dir / OFFICIAL["S3"]),
        },
        "official": off,
        "baseline_check": {
            "J_causal": base - off["J_causal"],
            "note": "h48-m000 is J_causal itself; must be 0.00",
        },
        "assumptions": {
            "planner": "run_causal of the joint runner runners/run_joint"
            " (battery + boiler, rolling LP)",
            "cadence_q": 4,
            "price_known_until_hour": next(iter(runs.values()))[
                "price_known_until_hour"
            ],
            "forecast": "profile: PV mean of 3, base load and heat draw of 7 earlier"
            " days, measured before the decision quarter",
            "end_condition": "hard: SoC at the trace end = start SoC",
            "reserve": "by date (winter and summer value) and floor, both read from"
            " the calibration file (values not published); checked by"
            " check_battery of the joint runner",
            "margin_meaning": "EUR per AC kWh charged from the grid (production"
            " hurdle_eur_kwh, grid_charge >= charge - pv_used); planning only",
        },
        "variants": variants,
    }
    check_output(result)
    return result


def _eur(x: float) -> str:
    return f"{x:.2f}"


def _signed(x: float) -> str:
    return f"{x:+.2f}"


def render_md(res: dict) -> str:
    off = res["official"]
    v = res["variants"]
    lines = [
        "# Causal planner variants (horizon x trade margin), 2026 under the 2027 rules",
        "",
        "**Not official figures: a sensitivity of the causal J_causal planner.** The",
        "official figures stay those of `combined.md` (J_causal "
        f"{_eur(off['J_causal'])}, S3 {_eur(off['S3'])}, J_perfect "
        f"{_eur(off[J_PERFECT])} EUR).",
        "",
        "J_causal today plans with a 48 h horizon, re-plans every hour and has no",
        "trade margin (0 EUR/kWh: its LP has no hurdle term). `h48-m000` is",
        "J_causal itself; baseline check (h48-m000 minus the official J_causal): "
        f"{_signed(res['baseline_check']['J_causal'])} EUR.",
        "",
        "Net cost in EUR over the whole single trace (2026-01-01 to the last",
        "official quarter on 27 Dec, hard end SoC = start SoC), wear included.",
        "Cycles = DC throughput / (2 x capacity). Grid-charge cycles = equivalent",
        "full charges from the grid (charge minus the PV used, the base of the",
        "margin): how much the planner trades, as a count, not an energy amount.",
        "",
        "| Variant | Horizon | Margin EUR/kWh | Total | vs J_causal | vs S3 |"
        " vs J_perfect | Wear EUR | Cycles | Grid-charge cycles |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, r in v.items():
        t = r["totals"]
        lines.append(
            f"| {key} | {r['horizon_h']} h | {r['margin_eur_kwh']:.2f} |"
            f" {_eur(t['total_cost_eur'])} | {_signed(t['vs_J_causal_eur'])} |"
            f" {_signed(t['vs_S3_eur'])} | {_signed(t['vs_J_perfect_eur'])} |"
            f" {_eur(t['wear_eur'])} | {t['cycles']:.1f} |"
            f" {t['grid_charge_cycles']:.1f} |"
        )
    months = [m["month"] for m in next(iter(v.values()))["monthly"]]
    lines += [
        "",
        "## Monthly net cost (EUR)",
        "",
        "December is partial (to 27 Dec). Months are a reporting split of the one",
        "trace (no reset at month borders).",
        "",
        "| Month | " + " | ".join(v) + " |",
        "|---|" + "---:|" * len(v),
    ]
    for i, month in enumerate(months):
        cells = [_eur(r["monthly"][i]["total_cost_eur"]) for r in v.values()]
        lines.append(f"| {month} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Monthly difference to the official J_causal (EUR)",
        "",
        "| Month | " + " | ".join(v) + " |",
        "|---|" + "---:|" * len(v),
    ]
    for i, month in enumerate(months):
        cells = [_signed(r["monthly"][i]["vs_J_causal_eur"]) for r in v.values()]
        lines.append(f"| {month} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Checks per variant",
        "",
        "| Variant | End SoC - start SoC | Re-plans | Hard-end fallbacks"
        " (equal/equal, equal/tank min, SoC min) |",
        "|---|---:|---:|---|",
    ]
    for key, r in v.items():
        t = r["totals"]
        f = t["terminal_fallbacks"]
        lines.append(
            f"| {key} | {t['end_soc_deviation']:+.1e} | {t['replans']} |"
            f" {f['soc_equal_tank_equal']} / {f['soc_equal_tank_min']} /"
            f" {f['soc_min_tank_min']} |"
        )
    inp = res["inputs_sha256"]
    lines += [
        "",
        "Floor, the by-date reserve (both read from the calibration file) and the",
        "AC port are asserted on every executed quarter",
        "(`run_joint.check_battery`); the boiler tank,",
        "element power and legionella cycles by `run_joint.check_flex`. A variant",
        "that broke one would have aborted the run.",
        "",
        "## Assumptions",
        "",
        "- Planner: `runners/run_joint.py` `run_causal`, unchanged (forecasts,",
        "  `PriceView` causality, terminal value, hard end, executor physics). Only",
        "  the horizon argument and, for a margin above 0, the LP differ.",
        "- Prices: only through `PriceView`: day-ahead visible from 13:00 local, a",
        "  quarter not yet published gets the persistence price (same quarter on the",
        "  latest published day); the real price never enters a plan. A 48 h",
        "  horizon therefore sees at most the published day-ahead plus persistence.",
        "- Margin: production `hurdle_eur_kwh` semantics, a planning cost on",
        "  `grid_charge >= charge - pv_used`; never part of the reported cost.",
        "- Tariffs, VAT, the tax reduction (x (1 + VAT), as",
        "  `ems/comparison/simulator.py`) and wear (full rate per DC kWh",
        "  discharged) as `run_joint.joint_row` and `run_benchmark`.",
        "- EV not modelled (no energy sensor); airco in the base load.",
        "- Period: the current private statistics snapshot runs a few hours past",
        "  the official trace end. The merged gap-model bundle is cut (outside",
        "  git) at the last official quarter, 2026-12-27T15:45Z, so every variant",
        "  runs on the same trace as the official figures (S3 reproduces 827.42",
        "  and h48-m000 J_causal 822.68 EUR on it).",
        "",
        "## Inputs (sha256)",
        "",
        f"- calibration `config/calibration.2026.json`: `{inp['calibration']}`",
        f"- prices `prices/prices_nl_2026_q.csv`: `{inp['prices']}`",
        f"- bundle (private, outside git; merged gap-model bundle cut at the"
        f" official trace end): `{inp['bundle']}`",
        f"- `run_joint.py` at run time: `{inp['planner_code']['run_joint']}`",
        f"- `scripts/causal_variants.py` at run time:"
        f" `{inp['planner_code']['causal_variants']}`",
        f"- official `results/joint.json`: `{res['official_sources']['J_causal']}`",
        f"- official `results/s3.json`: `{res['official_sources']['S3']}`",
        "",
    ]
    return "\n".join(lines)


def cmd_table(args) -> int:
    out = Path(args.out)
    privacy.check_out_path(out)
    runs = {
        p.stem: json.loads(p.read_text())
        for p in sorted(Path(args.runs).glob("h*-m*.json"))
    }
    res = build_table(runs, Path(args.results_dir))
    out.mkdir(parents=True, exist_ok=True)
    (out / "causal_variants.json").write_text(json.dumps(res, indent=2) + "\n")
    (out / "causal_variants.md").write_text(render_md(res))
    for key, r in res["variants"].items():
        t = r["totals"]
        print(f"{key} {t['total_cost_eur']:.2f} ({t['vs_J_causal_eur']:+.2f})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--bundle", required=True)
    r.add_argument("--calibration", default=None, help="default $BENCH_CALIBRATION")
    r.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    r.add_argument("--out", required=True)
    r.add_argument("--variants", default=",".join(VARIANTS))
    r.add_argument("--jobs", type=int, default=3)
    r.add_argument("--price-known-hour", type=int, default=13)
    t = sub.add_parser("table")
    t.add_argument("--runs", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--results-dir", default=str(_RESULTS))
    args = ap.parse_args(argv)
    return cmd_run(args) if args.cmd == "run" else cmd_table(args)


if __name__ == "__main__":
    sys.exit(main())
