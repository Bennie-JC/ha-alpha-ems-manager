"""Scenario beta.113 vs beta.112: load-forecast shadows on a historical bundle.

Replays the production load-forecast shadows (``flex_shadow.shadow_day_row``)
against the beta.112 plan load over the ``shadow_days`` section, causally: day D
uses rows of the days before D only. It calls production code only and measures
day-ahead, day-level accuracy (no 24 h / 48 h split; the 48 h horizon belongs to
the LP re-plan loop).

With ``--bundle`` it also feeds every variant as the forecast-load column of the
hourly re-plan loop (``tools.simulation.replan``) and reports the LP cost on
ACTUAL load per variant against the beta.112 baseline.

``python -m tools.simulation.scenarios.beta113_vs_beta112 --shadow-days PATH
--out DIR --seed N [--bundle CSV --capacity-kwh KWH --max-hours N]``
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from custom_components.alpha_ems_manager.ems.forecast.backtest import (
    BacktestDay,
    champion_as_issued_forecast,
    legacy_forecast,
    run_backtest,
)
from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import shadow_day_row

from .. import assumptions as asm
from ..assumptions import SCHEMA_VERSION, Assumptions, AssumptionsError
from ..bundle import (
    Bundle,
    BundleError,
    ShadowDay,
    ShadowDays,
    load_bundle,
    load_shadow_days,
)
from ..privacy import PrivacyError, check_out_path, check_sim_output
from ..replan import DEFAULT_TIME_LIMIT_S, ReplanError, run_replan

#: Shadow modules replayed (names only: they are on this branch).
MODULES = ("flex_shadow", "backtest")
#: Shadow issues that are not on this branch (see the README).
OUT_OF_SCOPE = (4339, 4340, 4341, 4342, 4343, 4344, 4347, 4348)
BACKTEST_WINDOWS = (7, 28)
_QUARTER_KEYS = (
    "bias_raw_pct",
    "wape_raw_pct",
    "bias_corrected_pct",
    "wape_corrected_pct",
    "ratio2_bias_corrected_pct",
    "ratio2_wape_corrected_pct",
    "intraday_bias_corrected_pct",
    "intraday_wape_corrected_pct",
)
#: variant -> row field holding its forecast (kWh/day)
VARIANTS = {
    "baseline": "lp_kwh",
    "ratio": "ratio_shadow_kwh",
    "ratio2": "ratio2_shadow_kwh",
}


#: Fields of the cost result that are reported next to the baseline.
COST_FIELDS = ("net_eur", "soc_corrected_net_eur", "cycles", "end_soc_kwh")
_COST_DECIMALS = 6


def variant_forecast_load(
    bundle: Bundle, day_rows: list[dict], variant: str
) -> list[float]:
    """Hourly forecast-load series of ``variant`` for the re-plan loop.

    Day D of the bundle (UTC date) is the bundle's forecast-load profile times
    ``variant_kwh_D / lp_kwh_D`` from the P-2160 row of D (scale 1.0 when D has
    no row or ``lp_kwh_D <= 0``). The baseline is the bundle column unchanged.
    The scale applies to the total, so the addback share scales with the base.
    """
    field = VARIANTS[variant]
    column = [r.forecast_load_kwh for r in bundle.rows]
    if variant == "baseline":
        return column
    scale: dict[str, float] = {}
    for row in day_rows:
        lp = row["lp_kwh"]
        scale[str(row["day"])] = row[field] / lp if lp > 0 else 1.0
    return [
        v * scale.get(r.timestamp.date().isoformat(), 1.0)
        for v, r in zip(column, bundle.rows, strict=True)
    ]


def cost_comparison(
    bundle: Bundle,
    day_rows: list[dict],
    assumptions: Assumptions,
    *,
    max_hours: int | None = None,
    time_limit_s: float = DEFAULT_TIME_LIMIT_S,
) -> dict[str, Any]:
    """Run the re-plan loop per variant (same actuals, seed and assumptions)."""
    runs: dict[str, dict] = {}
    for name in VARIANTS:
        out = run_replan(
            bundle,
            assumptions,
            forecast_load=variant_forecast_load(bundle, day_rows, name),
            max_hours=max_hours,
            time_limit_s=time_limit_s,
        )["results"]
        runs[name] = {
            k: round(v, _COST_DECIMALS) if isinstance(v, float) else v
            for k, v in out.items()
        }
    base = runs["baseline"]
    delta = {
        name: {
            k: round(res[k] - base[k], _COST_DECIMALS) for k in COST_FIELDS if k in res
        }
        for name, res in runs.items()
        if name != "baseline"
    }
    return {"variants": runs, "delta_vs_baseline": delta}


def shadow_rows(days: tuple[ShadowDay, ...]) -> list[dict]:
    """Per-day production rows, in order, each with the earlier rows as prior."""
    rows: list[dict] = []
    for day in days:
        row = shadow_day_row(day.alignment_row(), evidence_rows=[], prior_rows=rows)
        if row is not None:
            rows.append(row)
    return rows


def backtest_days(days: tuple[ShadowDay, ...]) -> list[BacktestDay]:
    """Days with 96 quarters and a legacy total (others are skipped here only)."""
    return [
        BacktestDay(
            d.day,
            tuple(p[1] for p in d.base_quarters),
            None,
            tuple(d.legacy_total_quarters),
        )
        for d in days
        if d.base_quarters is not None
        and len(d.base_quarters) == 96
        and d.legacy_total_quarters is not None
    ]


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def variant_metrics(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for name, field in VARIANTS.items():
        err = [r[field] - r["target_kwh"] for r in rows]
        base_err = [abs(r["lp_kwh"] - r["target_kwh"]) for r in rows]
        out[name] = {
            "days": len(rows),
            "mae_kwh_per_day": _mean([abs(e) for e in err]),
            "bias_kwh_per_day": _mean(err),
            "improvement_kwh_per_day": _mean(
                [b - abs(e) for b, e in zip(base_err, err, strict=True)]
            ),
        }
    return out


def quarter_metrics(rows: list[dict]) -> dict[str, float | None]:
    """Mean of the rows' own quarter-level fields (no extra formula)."""
    return {
        key: _mean([r[key] for r in rows if key in r])
        for key in _QUARTER_KEYS
        if any(key in r for r in rows)
    }


def absence_metrics(rows: list[dict]) -> dict:
    """The absence flag is a shadow flag, not a forecast."""

    def mae(sel: list[dict]) -> float | None:
        return _mean([abs(r["lp_kwh"] - r["target_kwh"]) for r in sel])

    flagged = [r for r in rows if r["absence_flag"]]
    unflagged = [r for r in rows if not r["absence_flag"]]
    return {
        "flagged_days": len(flagged),
        "baseline_mae_kwh_flagged": mae(flagged),
        "baseline_mae_kwh_unflagged": mae(unflagged),
    }


def git_head() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def run_scenario(
    shadow: ShadowDays,
    *,
    seed: int = 0,
    commit: str | None = None,
    bundle: Bundle | None = None,
    replan_assumptions: Assumptions | None = None,
    max_hours: int | None = None,
    time_limit_s: float = DEFAULT_TIME_LIMIT_S,
) -> dict[str, Any]:
    """Pure function of the inputs (the seed only labels the shadow part).

    With ``bundle`` and ``replan_assumptions`` the cost comparison is added.
    """
    rows = shadow_rows(shadow.days)
    bt_days = backtest_days(shadow.days)
    backtest = run_backtest(
        bt_days,
        builders={
            "champion_as_issued": champion_as_issued_forecast,
            "legacy": legacy_forecast,
        },
        windows=BACKTEST_WINDOWS,
    )
    assumptions = {
        "schema_version": SCHEMA_VERSION,
        "kind": "beta113_vs_beta112",
        "seed": seed,
        "code_commit": commit if commit is not None else git_head(),
        "shadow_modules": list(MODULES),
        "evidence_rows": "empty",
        "evidence_rows_note": (
            "the BiasCorrection evidence stream is not replayed: shadow_kwh "
            "equals lp_kwh and only the ratio variants carry the evidence"
        ),
        "horizon": "day_ahead_day_level_only_no_48h_split",
        "out_of_scope_issues": list(OUT_OF_SCOPE),
        "backtest_windows": list(BACKTEST_WINDOWS),
    }
    results: dict[str, Any] = {
        "days_in": len(shadow.days),
        "days_scored": len(rows),
        "variants": variant_metrics(rows),
        "quarter_metrics": quarter_metrics(rows),
        "absence": absence_metrics(rows),
        "daily_rows": rows,
        "backtest_baseline": backtest,
    }
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "shadow_days_sha256": shadow.sha256,
        "seed": seed,
        "assumptions": assumptions,
        "results": results,
    }
    if bundle is not None and replan_assumptions is not None:
        if replan_assumptions.forecast_source != "bundle":
            raise ReplanError("the cost comparison needs forecast_source=bundle")
        assumptions["replan"] = replan_assumptions.to_dict()
        assumptions["max_hours"] = max_hours
        assumptions["addback_handling"] = "scaled_with_base"
        assumptions["forecast_sources"] = {
            "baseline": "bundle_forecast_load_column",
            **{
                name: "bundle_profile_times_daily_shadow_ratio"
                for name in VARIANTS
                if name != "baseline"
            },
        }
        assumptions["settlement"] = "actual_load_and_pv_same_for_all_variants"
        record["bundle_sha256"] = bundle.sha256
        results["cost_comparison"] = cost_comparison(
            bundle,
            rows,
            replan_assumptions,
            max_hours=max_hours,
            time_limit_s=time_limit_s,
        )
    return record


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.simulation.run beta113_vs_beta112"
    )
    p.add_argument("--shadow-days", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--bundle", type=Path, default=None)
    p.add_argument("--max-hours", type=int, default=None)
    p.add_argument("--time-limit-s", type=float, default=DEFAULT_TIME_LIMIT_S)
    asm.add_arguments(p)  # --seed and the re-plan assumptions
    p.set_defaults(horizon_h=48)
    for action in p._actions:
        if "--capacity-kwh" in action.option_strings:
            action.required = False  # only needed with --bundle
    return p


def main(argv: list[str] | None = None) -> int:
    p = parser()
    ns = p.parse_args(argv)
    if ns.bundle is not None and ns.capacity_kwh is None:
        p.error("--bundle needs --capacity-kwh")
    if ns.max_hours is not None and ns.max_hours < 1:
        p.error("--max-hours must be >= 1")
    try:
        check_out_path(ns.out)
        extra: dict[str, Any] = {}
        if ns.bundle is not None:
            extra = {
                "bundle": load_bundle(ns.bundle),
                "replan_assumptions": asm.from_args(ns),
                "max_hours": ns.max_hours,
                "time_limit_s": ns.time_limit_s,
            }
        payload = run_scenario(load_shadow_days(ns.shadow_days), seed=ns.seed, **extra)
        check_sim_output(payload)
        ns.out.mkdir(parents=True, exist_ok=True)
        assumptions = (
            json.dumps(payload["assumptions"], indent=2, sort_keys=True) + "\n"
        )
        (ns.out / "assumptions.json").write_text(assumptions, encoding="utf-8")
        payload["assumptions_sha256"] = hashlib.sha256(assumptions.encode()).hexdigest()
        check_sim_output(payload)
        (ns.out / "results.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except (AssumptionsError, BundleError, ReplanError, PrivacyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
