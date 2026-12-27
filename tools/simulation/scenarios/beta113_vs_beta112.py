"""Scenario beta.113 vs beta.112: load-forecast shadows on a historical bundle.

Replays the production load-forecast shadows (``flex_shadow.shadow_day_row``)
against the beta.112 plan load over the ``shadow_days`` section, causally: day D
uses rows of the days before D only. It calls production code only and measures
day-ahead, day-level accuracy (no 24 h / 48 h split; the 48 h horizon belongs to
the LP re-plan loop).

``python -m tools.simulation.scenarios.beta113_vs_beta112 --shadow-days PATH
--out DIR --seed N``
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

from ..assumptions import SCHEMA_VERSION
from ..bundle import BundleError, ShadowDay, ShadowDays, load_shadow_days
from ..privacy import PrivacyError, check_out_path, check_sim_output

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
    shadow: ShadowDays, *, seed: int = 0, commit: str | None = None
) -> dict[str, Any]:
    """Pure function of the shadow days (the seed only labels the run)."""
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
    return {
        "schema_version": SCHEMA_VERSION,
        "shadow_days_sha256": shadow.sha256,
        "seed": seed,
        "assumptions": assumptions,
        "results": {
            "days_in": len(shadow.days),
            "days_scored": len(rows),
            "variants": variant_metrics(rows),
            "quarter_metrics": quarter_metrics(rows),
            "absence": absence_metrics(rows),
            "daily_rows": rows,
            "backtest_baseline": backtest,
        },
    }


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.simulation.run beta113_vs_beta112"
    )
    p.add_argument("--shadow-days", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--seed", type=int, default=0)
    return p


def main(argv: list[str] | None = None) -> int:
    ns = parser().parse_args(argv)
    try:
        check_out_path(ns.out)
        payload = run_scenario(load_shadow_days(ns.shadow_days), seed=ns.seed)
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
    except (BundleError, PrivacyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
