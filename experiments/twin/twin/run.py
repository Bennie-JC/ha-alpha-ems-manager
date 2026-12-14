"""CLI of the twin backtest.

``python -m twin.run --data synthetic --year 2025 --scenario 2027 --out results/x/``
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .accounting import breakdown_markdown, build_accounting
from .calibration import NONE_LABEL, battery_params, load_calibration
from .loaders import load_data
from .pvarray import parse_pv_arrays
from .realdata import forecast_quality
from .scenarios import SCENARIOS, apply_scenario
from .simulator import simulate
from .strategies import (
    MPC,
    NoBattery,
    PerfectForesightLP,
    PriceThresholdRBC,
    SelfConsumption,
)
from .tariff import TariffParams

REPO_ROOT = Path(__file__).resolve().parents[3]
STRATEGY_NAMES = (
    "no_battery",
    "self_consumption",
    "rbc_price_threshold",
    "mpc_lp",
    "mpc_milp",
    "perfect_foresight_lp",
    "ems_lp",
)
NEAR_UPPER_BOUND = "near-upper-bound"
DEFAULT_STRATEGIES = STRATEGY_NAMES[:6]


def pf_binary(args) -> bool:
    """Band efficiencies need the band binaries.

    So ``--pf-eff-mode bands`` implies the MILP.
    """
    return bool(args.lp_binary or args.pf_eff_mode == "bands")


BOUND_GAP_MAX = 1e-9  # a MILP gap above this cannot certify a bound
BOUND_TOL = 1e-6  # EUR / kWh tolerance of the bands-vs-top comparisons (solver noise)


def bound_label(
    *,
    scenario,
    lp_window_days,
    statuses,
    mip_rel_gap,
    same_physics,
    bands_vs_top_ok=None,
    tiebreak_ok=None,
) -> tuple[str, dict]:
    """Label of the perfect-foresight entry.

    ``upper-bound`` only when every checked condition holds. ``mip_rel_gap`` is None
    for an exact LP. ``bands_vs_top_ok`` / ``tiebreak_ok`` are None when no ``top``
    comparison was made (a ``top`` run); None counts as not satisfied.
    """
    checks = {
        "scenario_not_2026": str(scenario) != "2026",
        "single_full_horizon_solve": lp_window_days == 0,
        "all_solves_optimal": set(statuses) == {"Optimal"},
        "mip_gap_at_most_1e-9": mip_rel_gap is None or mip_rel_gap <= BOUND_GAP_MAX,
        "same_physics_declared": bool(same_physics),
        "bands_not_worse_than_top": bands_vs_top_ok,
        "tiebreak_corrected_objective_not_better_than_top": tiebreak_ok,
    }
    return (
        "upper-bound" if all(v is True for v in checks.values()) else NEAR_UPPER_BOUND
    ), checks


def bands_vs_top(bands: dict, top: dict, tol: float = BOUND_TOL) -> tuple[bool, bool]:
    """(result check, objective check) of a bands run against the top run.

    Both come from the runs' summaries. Result: equal terminal SoC (within tol kWh)
    compares the total cost, else the SoC-adjusted total; bands must not be worse.
    Objective: tie-break-corrected LP objectives, bands no better than top.
    """
    key = (
        "total_cost_eur"
        if abs(bands["end_soc_kwh"] - top["end_soc_kwh"]) <= tol
        else "soc_adjusted_total_eur"
    )
    result_ok = bands[key] <= top[key] + tol
    corrected = lambda s: s["lp_objective_eur"] - s["lp_tiebreak_eur"]  # noqa: E731
    return bool(result_ok), bool(corrected(bands) >= corrected(top) - tol)


def build_strategy(name, frame, tariff, battery, args):
    if name == "no_battery":
        return NoBattery()
    if name == "self_consumption":
        return SelfConsumption()
    if name == "rbc_price_threshold":
        return PriceThresholdRBC(battery, n_quarters=args.rbc_quarters)
    if name in ("mpc_lp", "mpc_milp"):
        return MPC(
            battery, tariff, binary=name == "mpc_milp", terminal_frac=args.terminal_frac
        )
    if name == "perfect_foresight_lp":
        window = args.lp_window_days * 96 if args.lp_window_days else None
        commit = args.lp_commit_days * 96 if args.lp_commit_days else None
        bands = args.pf_eff_mode == "bands"
        return PerfectForesightLP(
            frame,
            tariff,
            battery,
            window_steps=window,
            commit_steps=commit,
            binary=pf_binary(args),
            eff_mode=args.pf_eff_mode,
            mip_gap=args.pf_bound_gap if bands else None,
            chronological_netting=getattr(args, "lp_chronological_netting", False),
        )
    if name == "ems_lp":
        from .strategies import EmsLP

        return EmsLP(battery, tariff, terminal_frac=args.terminal_frac)
    raise SystemExit(
        f"unknown strategy {name!r}; choose from {', '.join(STRATEGY_NAMES)}"
    )


def pct(v) -> str:
    return "n/a" if v is None else f"{v:.1f}"


def markdown_table(summary: dict) -> str:
    head = (
        "| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. "
        "total € | "
        "Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | "
        "Curtailed kWh | Cycles |"
    )
    rows = [head, "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, s in summary["strategies"].items():
        rows.append(
            f"| {name} | {s['net_cost_eur']:.2f} | {s['degradation_eur']:.2f} | "
            f"{s['total_cost_eur']:.2f} | "
            f"{s['end_soc_kwh']:.2f} | {s['soc_adjusted_total_eur']:.2f} | "
            f"{s['savings_vs_no_battery_eur']:.2f} | {pct(s['pf_captured_pct'])} | "
            f"{s['import_kwh']:.1f} | {s['export_kwh']:.1f} | "
            f"{s.get('curtailed_kwh', 0.0):.1f} | {s['cycles']:.1f} |"
        )
    return "\n".join(rows)


UPPER_ESTIMATE = "upper estimate"
PESSIMISTIC = "ems_lp_pessimistic"


def pessimistic_frame(frame, scale: float):
    """Copy of ``frame`` with issued PV and load forecast errors ``scale`` times larger.

    Only the existing error-scale parameters of the issue model are touched (no new
    forecast function). Returns None when the frame has no issue-based forecast model
    (static columns), where a scale has no effect and a second run would only repeat
    the first.
    """
    pv, load = frame.attrs.get("pv_forecast"), frame.attrs.get("load_forecast")
    if not pv and not load:
        return None
    out = frame.copy()
    for key in ("pv_forecast", "load_forecast"):
        if out.attrs.get(key):
            out.attrs[key] = {
                **out.attrs[key],
                "scale": out.attrs[key]["scale"] * scale,
            }
    return out


#: Solver name used as the prefix of the MPC solve-time keys in ``timings.json``.
_SOLVER = "highs"


def _savings_cell(value):
    """The savings cell: ``None`` as is, a number with two decimals."""
    return value if value is None else format(value, ".2f")


def ems_lp_forecast_markdown(summary: dict) -> str:
    """Central and pessimistic EmsLP run side by side.

    The central one is an upper estimate.
    """
    st = summary["strategies"]
    if "ems_lp" not in st:
        return ""
    rows = [
        "| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery "
        "€ | % of PF savings |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for key in ("ems_lp", PESSIMISTIC):
        if key not in st:
            continue
        s = st[key]
        rows.append(
            f"| {key} | {s['forecast_label']} | {s['total_cost_eur']:.2f} | "
            f"{s['soc_adjusted_total_eur']:.2f} | "
            f"{_savings_cell(s['savings_vs_no_battery_eur'])} | "
            f"{pct(s['pf_captured_pct'])} |"
        )
    note = (
        "\n\nThe central run keeps the synthetic default forecast errors and is an "
        "**upper estimate**; the pessimistic run "
        "multiplies the PV and load forecast errors by "
        f"{summary['forecast']['pessimistic_scale']}. The real result lies in between "
        "or below; "
        "keep both numbers.\n"
        if PESSIMISTIC in st
        else "\n\nNo pessimistic run: the frame has no issue-based forecast model "
        "(static forecast columns), so an error scale has no effect.\n"
    )
    return "\n## ems_lp forecast sensitivity\n\n" + "\n".join(rows) + note


def share_pv(frame, h0: int, h1: int) -> float:
    """Share (%) of the frame's PV energy produced between local hours h0 and h1."""
    h = frame.index.tz_localize(None).hour
    tot = float(frame["pv_kw"].sum())
    return (
        round(100 * float(frame["pv_kw"][(h >= h0) & (h < h1)].sum()) / tot, 2)
        if tot > 0
        else 0.0
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m twin.run")
    ap.add_argument(
        "--data",
        default="synthetic",
        choices=["synthetic", "nl-real", "ha-stats", "ha-history"],
    )
    ap.add_argument("--file", help="HA CSV export (ha-stats / ha-history)")
    ap.add_argument(
        "--mapping", help="YAML/JSON entity mapping (ha-stats / ha-history)"
    )
    ap.add_argument("--year", type=int, default=2025)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--kwp", type=float, default=4.0)
    ap.add_argument(
        "--pv-array",
        action="append",
        default=[],
        metavar="NAME:KWP:AZIMUTH_DEG:TILT_DEG",
        help="repeatable (nl-real only): one PV array, azimuth 90 = east, 180 = south, "
        "270 = west; "
        "replaces --kwp and the calibration's pv_arrays",
    )
    ap.add_argument(
        "--inverter-ac-kw",
        type=float,
        help="shared AC limit (kW) of the hybrid inverter for PV and battery (default: "
        "off)",
    )
    ap.add_argument(
        "--rbc-quarters",
        type=int,
        default=16,
        help="rbc_price_threshold: N cheapest quarters",
    )
    ap.add_argument(
        "--terminal-frac", type=float, default=0.8, help="MPC terminal value fraction"
    )
    ap.add_argument(
        "--calibration",
        help="private calibration JSON outside the repo (or env TWIN_CALIBRATION)",
    )
    ap.add_argument(
        "--pv-error-mode",
        default="issue",
        choices=["issue", "static"],
        help="PV forecast error: independent per issue and growing with lead, or the "
        "old fixed one",
    )
    ap.add_argument(
        "--pv-error-scale",
        type=float,
        default=1.0,
        help="multiplier on the PV forecast error (1.5 = pessimistic)",
    )
    ap.add_argument(
        "--pv-shape-mix",
        type=float,
        default=0.7,
        help="share of smoothed PV profile at >= 24 h lead (0 = keep true shape)",
    )
    ap.add_argument(
        "--load-error-mode",
        default="issue",
        choices=["issue", "static"],
        help="load forecast error per issue, or the noise-free step-2b forecast",
    )
    ap.add_argument(
        "--load-error-scale",
        type=float,
        default=1.0,
        help="multiplier on the load forecast error",
    )
    ap.add_argument("--annual-load-kwh", type=float, default=3500.0)
    ap.add_argument("--scenario", default="2027", choices=["2026", "2027"])
    ap.add_argument(
        "--price-scenario",
        choices=SCENARIOS,
        help="named spot-price transform A-E (default: none = unchanged spot series)",
    )
    ap.add_argument("--strategies", default=",".join(DEFAULT_STRATEGIES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--capacity-kwh", type=float)
    ap.add_argument("--power-kw", type=float, help="max charge and discharge power")
    ap.add_argument(
        "--degradation-eur-kwh", type=float, help="sensitivity range 0.01-0.07"
    )
    ap.add_argument(
        "--lp-window-days", type=int, default=0, help="0 = solve the whole period once"
    )
    ap.add_argument(
        "--lp-commit-days",
        type=int,
        default=0,
        help="rolling: days executed per solve (default = window)",
    )
    ap.add_argument(
        "--pessimistic-scale",
        type=float,
        default=1.5,
        help="error multiplier of the pessimistic ems_lp run reported next to the "
        "central one",
    )
    ap.add_argument(
        "--same-physics",
        action="store_true",
        help="declare that ems_lp is solved under the simulator's physics; without it "
        "the result is labelled near-upper-bound",
    )
    ap.add_argument(
        "--lp-binary",
        action="store_true",
        help="MILP: forbid simultaneous charge/discharge",
    )
    ap.add_argument(
        "--lp-chronological-netting",
        action="store_true",
        help="perfect_foresight_lp (2026): model the simulator's chronological "
        "netting room exactly (MILP, much slower); default is the yearly cap",
    )
    ap.add_argument(
        "--pf-eff-mode",
        default="top",
        choices=["top", "bands"],
        help="perfect_foresight_lp efficiency model: constant top-band efficiency, or "
        "the power bands (MILP; implies binaries)",
    )
    ap.add_argument(
        "--pf-bound-gap",
        type=float,
        default=1e-9,
        help="MILP relative gap of perfect_foresight_lp with --pf-eff-mode bands",
    )
    ap.add_argument(
        "--window",
        help="START:END dates (inclusive) to cut out of the frame, e.g. "
        "2025-01-13:2025-01-19",
    )
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    quality = None
    cal_path = args.calibration or os.environ.get("TWIN_CALIBRATION")
    cal = load_calibration(cal_path) if cal_path else None
    out = Path(args.out)
    if cal and cal.is_real and out.resolve().is_relative_to(REPO_ROOT):
        raise SystemExit(
            "refusing to write results of a real calibration inside the repository "
            "(privacy); use --out outside it"
        )
    arrays = parse_pv_arrays(args.pv_array)
    if arrays and args.data != "nl-real":
        raise SystemExit("--pv-array needs --data nl-real")
    if cal and cal.pv_arrays and args.data != "nl-real":
        raise SystemExit("the calibration's pv_arrays need --data nl-real")
    kwargs = {
        "year": args.year,
        "seed": args.seed,
        "kwp": args.kwp,
        "annual_load_kwh": args.annual_load_kwh,
    }
    if args.data == "nl-real":
        kwargs.update(
            calibration=cal,
            pv_arrays=arrays or None,
            pv_error_mode=args.pv_error_mode,
            pv_error_scale=args.pv_error_scale,
            pv_shape_mix=args.pv_shape_mix,
            load_error_mode=args.load_error_mode,
            load_error_scale=args.load_error_scale,
        )
    frame = load_data(
        args.data,
        args.file,
        args.mapping,
        **(kwargs if args.data in ("synthetic", "nl-real") else {}),
    )
    if (
        args.data == "nl-real"
    ):  # forecasts were built on the whole snapshot; simulate one year
        frame = frame.loc[str(args.year)]
        quality = forecast_quality(frame)  # frame.attrs survive the year slice
    if args.window:
        frame = frame.loc[args.window.split(":")[0] : args.window.split(":")[1]]
    if args.price_scenario:
        frame = apply_scenario(frame, args.price_scenario)
    battery = battery_params(cal)
    over = {
        k: v
        for k, v in {
            "capacity_kwh": args.capacity_kwh,
            "degradation_eur_kwh": args.degradation_eur_kwh,
        }.items()
        if v is not None
    }
    if args.power_kw is not None:
        over.update(max_charge_kw=args.power_kw, max_discharge_kw=args.power_kw)
    if args.inverter_ac_kw is not None:
        over["inverter_ac_kw"] = args.inverter_ac_kw
    battery = replace(battery, **over)
    tariff = TariffParams.scenario(args.scenario)

    results, timings, daily = {}, {}, []
    pf_raw = pf_diag = None
    runs = []  # (result key, strategy name, frame the run sees)
    for name in [s.strip() for s in args.strategies.split(",") if s.strip()]:
        runs.append((name, name, frame))
        if (
            name == "ems_lp"
            and (pess := pessimistic_frame(frame, args.pessimistic_scale)) is not None
        ):
            runs.append((PESSIMISTIC, name, pess))
    for key, name, run_frame in runs:
        strat = build_strategy(name, run_frame, tariff, battery, args)
        t0 = time.perf_counter()
        res = simulate(run_frame, tariff, battery, strat)
        timings[key] = {"total_s": round(time.perf_counter() - t0, 2)}
        if hasattr(strat, "diagnostics"):
            d = strat.diagnostics
            if "step_times" in d:
                st, ht = (
                    np.array(d["step_times"] or [0.0]),
                    np.array(d["solve_times"] or [0.0]),
                )
                timings[key].update(
                    solves=d["solves"],
                    failures=d["failures"],
                    step_mean_ms=round(st.mean() * 1e3, 2),
                    step_p95_ms=round(np.percentile(st, 95) * 1e3, 2),
                    **{
                        f"{_SOLVER}_mean_ms": round(ht.mean() * 1e3, 2),
                        f"{_SOLVER}_p95_ms": round(np.percentile(ht, 95) * 1e3, 2),
                    },
                )
                res.summary["mpc_failed_solves"] = d["failures"]
            else:
                timings[key].update(
                    solves=d["solves"], solve_time_s=round(d["solve_time_s"], 2)
                )
                if (
                    "objective_eur" in d
                ):  # LP strategies only (current_integration has none)
                    res.summary["lp_objective_eur"] = d["objective_eur"]
                res.summary["lp_simultaneous_steps"] = d["simultaneous_steps"]
        if hasattr(strat, "runtime_stats"):
            timings[key].update(strat.runtime_stats())
        results[key] = res
        if key == "perfect_foresight_lp":
            pf_raw = {
                **res.summary,
                "lp_tiebreak_eur": strat.diagnostics["tiebreak_eur"],
            }
            pf_diag = strat.diagnostics
        daily.append(res.daily())

    pf_bound = None
    if pf_raw is not None:
        bands_run = args.pf_eff_mode == "bands"
        ok_result = ok_obj = top_raw = None
        # the top-efficiency run of the same plan is the reference of the bands checks
        if bands_run:
            window = args.lp_window_days * 96 if args.lp_window_days else None
            commit = args.lp_commit_days * 96 if args.lp_commit_days else None
            top = PerfectForesightLP(
                frame,
                tariff,
                battery,
                window_steps=window,
                commit_steps=commit,
                binary=args.lp_binary,
                chronological_netting=getattr(args, "lp_chronological_netting", False),
            )
            top_res = simulate(frame, tariff, battery, top)
            top_raw = {
                **top_res.summary,
                "lp_objective_eur": top.diagnostics["objective_eur"],
                "lp_tiebreak_eur": top.diagnostics["tiebreak_eur"],
            }
            ok_result, ok_obj = bands_vs_top(pf_raw, top_raw)
        label, checks = bound_label(
            scenario=args.scenario,
            lp_window_days=args.lp_window_days,
            statuses=pf_diag["statuses"],
            mip_rel_gap=args.pf_bound_gap if bands_run else None,
            same_physics=getattr(args, "same_physics", False),
            bands_vs_top_ok=ok_result,
            tiebreak_ok=ok_obj,
        )
        pf_bound = {
            "bound_label": label,
            "bound_checks": checks,
            "pf_eff_mode": args.pf_eff_mode,
            "pf_mip_gap": args.pf_bound_gap if bands_run else None,
            "pf_statuses": sorted(pf_diag["statuses"]),
            "lp_objective_tiebreak_corrected_eur": pf_raw["lp_objective_eur"]
            - pf_raw["lp_tiebreak_eur"],
        }
        if top_raw:
            pf_bound["top_lp_objective_tiebreak_corrected_eur"] = (
                top_raw["lp_objective_eur"] - top_raw["lp_tiebreak_eur"]
            )
            pf_bound["top_soc_adjusted_total_eur"] = top_raw["soc_adjusted_total_eur"]
            pf_bound["top_end_soc_kwh"] = top_raw["end_soc_kwh"]
    base = results.get("no_battery")
    summary = {
        "calibration": cal.label
        if cal
        else NONE_LABEL,  # sha256 of the calibration file used
        "scenario": args.scenario,
        **(
            {"price_scenario": args.price_scenario} if args.price_scenario else {}
        ),  # absent = output as before
        "forecast": {
            "pv_error_mode": args.pv_error_mode,
            "pv_error_scale": args.pv_error_scale,
            "pv_shape_mix": args.pv_shape_mix,
            "load_error_mode": args.load_error_mode,
            "load_error_scale": args.load_error_scale,
            "pessimistic_scale": args.pessimistic_scale,
            **(quality or {}),
        },
        "data": args.data,
        "period": [str(frame.index[0]), str(frame.index[-1])],
        "steps": len(frame),
        "pv_arrays": [a.__dict__ for a in (arrays or (cal.pv_arrays if cal else ()))]
        or "single array from --kwp (snapshot plane)",
        "pv_year_kwh": round(float(frame["pv_kw"].sum() * 0.25), 1),
        "pv_share_before_10_pct": share_pv(frame, 0, 10),
        "pv_share_after_16_pct": share_pv(frame, 16, 24),
        "battery": {
            k: (v if v != float("inf") else "inf") for k, v in battery.__dict__.items()
        },
        "tariff": tariff.__dict__,
        "external_files_sha256": {
            f: __import__("hashlib").sha256(Path(f).read_bytes()).hexdigest()
            for f in (args.file, args.mapping)
            if f
        }
        or "none",
        "strategies": {},
    }
    for name, res in results.items():
        s = {k: round(v, 4) for k, v in res.summary.items()}
        # all comparisons use the SoC-adjusted total (strategies end at different SoC)
        s["savings_vs_no_battery_eur"] = (
            round(
                base.summary["soc_adjusted_total_eur"]
                - res.summary["soc_adjusted_total_eur"],
                4,
            )
            if base
            else None
        )
        if name in (
            "ems_lp",
            PESSIMISTIC,
        ):  # lesson e00413a1: only same-physics results may be called a bound
            s["bound_label"] = (
                "upper-bound"
                if getattr(args, "same_physics", False)
                else NEAR_UPPER_BOUND
            )
            s["forecast_label"] = (
                UPPER_ESTIMATE
                if name == "ems_lp"
                else f"pessimistic (errors x{args.pessimistic_scale})"
            )
        if name == "perfect_foresight_lp" and pf_bound:
            s.update(pf_bound)
        summary["strategies"][name] = s
    pf = summary["strategies"].get("perfect_foresight_lp")
    for s in summary["strategies"].values():
        ok = (
            pf
            and pf["savings_vs_no_battery_eur"]
            and s["savings_vs_no_battery_eur"] is not None
        )
        s["pf_captured_pct"] = (
            round(
                100 * s["savings_vs_no_battery_eur"] / pf["savings_vs_no_battery_eur"],
                2,
            )
            if ok
            else None
        )

    acc = build_accounting(results, battery)
    for name, a in acc.items():
        summary["strategies"][name]["accounting"] = json.loads(
            json.dumps(a), parse_float=lambda x: round(float(x), 4)
        )

    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n"
    )
    md = (
        f"# Backtest summary ({args.data}, scenario {args.scenario}, "
        f"{summary['period'][0][:10]} to {summary['period'][1][:10]})\n\n"
    )
    md += markdown_table(summary) if base else "(add no_battery for savings)\n"
    md += (
        "\n\nNet cost = grid cost - net-metering credit + fixed costs; Total = Net + "
        "degradation. "
        "SoC-adj. total = Total - (end SoC - start SoC) x mean import price x "
        "discharge efficiency "
        "(stored energy valued as future savings). Savings and % of PF savings use the "
        "SoC-adjusted total.\n"
    )
    if "ems_lp" in summary["strategies"]:
        md += (
            f"\n`ems_lp` ({summary['strategies']['ems_lp']['bound_label']}): "
            "shared-optimizer LP with constant efficiencies, re-simulated on the "
            "twin's physics; `lp_objective_eur` is its first plan's objective.\n"
        )
    md += ems_lp_forecast_markdown(summary)
    if args.scenario == "2026":
        md += (
            "\n2026 caveat: the LP/MPC cap netting per year and pick the most "
            "valuable exports to net, while the simulator settles chronologically "
            "per quarter against the year-to-date headroom "
            "(max(0, import - export) so far; exports consume room), so optimiser "
            "results are overestimated. `perfect_foresight_lp` models that room "
            "exactly with `--lp-chronological-netting` (MILP, much slower).\n"
        )
    (out / "summary.md").write_text(md)
    (out / "REPORT.md").write_text(md + "\n" + breakdown_markdown(acc))
    pd.concat(daily).round(6).to_csv(out / "daily.csv")
    (out / "timings.json").write_text(json.dumps(timings, indent=2) + "\n")
    print(
        markdown_table(summary) if base else json.dumps(summary["strategies"], indent=2)
    )
    print(json.dumps(timings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
