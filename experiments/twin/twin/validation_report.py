"""Markdown validation report from the aggregated output of the shielded EmsLP route (``ems_summary.json``).

    python -m twin.validation_report --in ems_summary.json --out report.md [--realized realized.json]

The input must be a valid aggregate: ``check_output`` and the exact ``ALLOWED_KEYS`` schema of
``twin.ems_private_run`` accept it, and its ``schema_version`` is the expected one. Otherwise the run ends non-zero
and nothing is written. Messages never name a key or a value. ``--out`` must lie outside any git work tree.
The optional realized file is validated by ``twin.realized_check`` (exact schema, size cap) and refused the same way.
Only values read from the input, the derived ``delta_eur`` / ``delta_pct`` and the four input hashes are rendered.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .ems_private_run import ALLOWED_KEYS, check_schema
from .private_run import check_output, inside_git_worktree
from .realized_check import compare_monthly, pair_rows

EXPECTED_SCHEMA_VERSION = 2  # the literal ems_private_run writes; bump together with its schema
STRATEGY_ORDER = ("ems_lp", "current_dp", "self_consumption")
REFERENCES = ("current_dp", "self_consumption")
LABELS = {"ems_lp": "EMS LP", "current_dp": "Current version (DP)", "self_consumption": "Self-consumption"}
INPUT_ORDER = ("prices", "load", "pv", "config", "pv_orientations", "forecast_history")
SECTIONS = (
    "Summary",
    "Net return vs. current version and vs. self-consumption",
    "Pessimistic delta",
    "SoC-adjusted totals",
    "Monthly overview",
    "Solve times and forecast quality",
    "Twin vs. realized",
    "Caveats",
    "Sign-off",
)
assert set(ALLOWED_KEYS) == {"schema_version", "seed", "input_sha256", "strategies", "months", "forecast_error"}


def delta_eur(summary: dict, ref: str) -> float:
    s = summary["strategies"]
    return round(s["ems_lp"]["soc_adjusted_total_eur"] - s[ref]["soc_adjusted_total_eur"], 2)


def delta_pct(summary: dict, ref: str) -> float | None:
    """Relative delta in percent; None when the reference total is 0."""
    denom = abs(summary["strategies"][ref]["soc_adjusted_total_eur"])
    return round(100 * delta_eur(summary, ref) / denom, 1) if denom else None


def validate(summary) -> None:
    """Raise ValueError unless ``summary`` is a valid aggregate. Messages never carry a key, path or value."""
    if not isinstance(summary, dict):
        raise ValueError("input is not an aggregate object")
    for guard, reason in ((check_output, "input failed the output guard"), (check_schema, "input does not match the allow-list")):
        try:
            guard(summary)
        except (ValueError, KeyError, TypeError):
            raise ValueError(reason) from None
    v = summary["schema_version"]
    if isinstance(v, bool) or v != EXPECTED_SCHEMA_VERSION:
        raise ValueError("unsupported schema_version")


def _n(x, digits: int = 4) -> str:
    return f"{x + 0.0:.{digits}f}"  # +0.0 turns -0.0 into 0.0


def numbers_of(summary: dict, realized: dict | None = None) -> dict:
    """Every number the report renders, as one structure (also run through ``check_output``)."""
    s = summary["strategies"]
    out = {"net_return": {}, "strategies": {k: dict(s[k]) for k in STRATEGY_ORDER}, "months": summary["months"]}
    for ref in REFERENCES:
        entry = {"delta_eur": delta_eur(summary, ref)}
        pct = delta_pct(summary, ref)
        if pct is not None:
            entry["delta_pct"] = pct
        out["net_return"][ref] = entry
    if realized is not None:
        out["realized"] = compare_monthly(pair_rows(realized, summary["months"]["ems_lp"]))
    return out


def _realized_lines(r: dict | None) -> list:
    if r is None:
        return ["Not provided (no `--realized` input).", ""]
    L = ["Deviation = (twin - realized) / |realized|; positive means the twin is above the realized net result. "
         f"Margin per month: {_n(100 * r['margin'], 1)} % (inclusive). Months are indices, not dates; "
         "months with too few days are hidden and months without a usable realized value show n/a.", "",
         "| month_index | days | deviation % | within margin |", "|---:|---:|---:|---|"]
    for m in r["months"]:
        if "deviation_pct" in m:
            L.append(f"| {m['month_index']} | {m['days']} | {_n(m['deviation_pct'], 2)} | {'yes' if m['within_margin'] else 'no'} |")
        else:
            L.append(f"| {m['month_index']} | {m['days']} | n/a | n/a |")
    if "mape_pct" in r:
        L += ["", f"MAPE: {_n(r['mape_pct'], 2)} %. Bias: {_n(r['bias_pct'], 2)} %. Reported only, not judged."]
    else:
        L += ["", "MAPE and bias: n/a (no comparable month)."]
    L += [f"Hidden months: {r['hidden_months']}.", ""]
    return L


def render(summary: dict, realized: dict | None = None) -> str:
    validate(summary)
    nums = numbers_of(summary, realized)
    check_output(nums)
    s = summary["strategies"]
    L = [
        "# EMS validation report", "",
        f"## {SECTIONS[0]}", "",
        "Backtest of the EMS LP against the current version (DP) and against self-consumption, on private data in the "
        "shielded route. Only the aggregated route output is used. Results are compared on the SoC-adjusted total.", "",
        f"## {SECTIONS[1]}", "",
        "Sign convention: `total_eur` and `soc_adjusted_total_eur` are costs (lower is better), so a negative delta means "
        "the EMS LP is cheaper. `delta_eur` = EMS LP minus reference, `delta_pct` is relative to the absolute reference "
        "total (omitted as n/a when that total is zero).", "",
        "| Reference | SoC-adj. total reference € | SoC-adj. total EMS LP € | delta_eur | delta_pct % |",
        "|---|---:|---:|---:|---:|",
    ]
    for ref in REFERENCES:
        n = nums["net_return"][ref]
        pct = _n(n["delta_pct"], 1) if "delta_pct" in n else "n/a"
        L.append(f"| {LABELS[ref]} | {_n(s[ref]['soc_adjusted_total_eur'])} | {_n(s['ems_lp']['soc_adjusted_total_eur'])} "
                 f"| {_n(n['delta_eur'], 2)} | {pct} |")
    L += ["", f"## {SECTIONS[2]}", "", "Extra SoC-adjusted cost under the pessimistic forecast-error scale, per strategy.", "",
          "| Strategy | pessimistic_delta_eur € |", "|---|---:|"]
    L += [f"| {LABELS[k]} | {_n(s[k]['pessimistic_delta_eur'])} |" for k in STRATEGY_ORDER]
    L += ["", f"## {SECTIONS[3]}", "",
          "| Strategy | total_eur € | soc_adjusted_total_eur € | end_soc_kwh kWh |", "|---|---:|---:|---:|"]
    L += [f"| {LABELS[k]} | {_n(s[k]['total_eur'])} | {_n(s[k]['soc_adjusted_total_eur'])} | {_n(s[k]['end_soc_kwh'])} |"
          for k in STRATEGY_ORDER]
    L += ["", f"EMS LP `lp_objective_eur`: {_n(s['ems_lp']['lp_objective_eur'])} €.", "",
          f"## {SECTIONS[4]}", "", "Net cost per calendar month (grid plus degradation, not SoC-adjusted); months are indices, not dates.", "",
          "| month_index | days | " + " | ".join(f"{LABELS[k]} net_eur €" for k in STRATEGY_ORDER) + " |",
          "|---:|---:|" + "---:|" * len(STRATEGY_ORDER)]
    by_strategy = {k: {r["month_index"]: r for r in summary["months"][k]} for k in STRATEGY_ORDER}
    for m in sorted(by_strategy["ems_lp"]):
        cells = [_n(by_strategy[k][m]["net_eur"]) if m in by_strategy[k] else "n/a" for k in STRATEGY_ORDER]
        L.append(f"| {m} | {by_strategy['ems_lp'][m]['days']} | " + " | ".join(cells) + " |")
    L += ["", f"## {SECTIONS[5]}", "",
          "Not part of the backtest route output; taken from the shadow-mode diagnostics.", "",
          f"## {SECTIONS[6]}", ""]
    L += _realized_lines(nums.get("realized"))
    L += [f"## {SECTIONS[7]}", "",
          "- The totals are backtest results on modelled PV and public price snapshots, not a forecast of future savings.",
          "- Months with too few included days are hidden; monthly rows need not add up to the totals.",
          "- Monthly values are not SoC-adjusted; the end SoC differs per strategy.", "",
          f"## {SECTIONS[8]}", "",
          "| Role | Name | Decision | Signature |", "|---|---|---|---|", "| Reviewer | | | |", "| Owner | | | |", "",
          "## Input fingerprints", ""]
    L += [f"- `{k}`: `{summary['input_sha256'][k]}`" for k in INPUT_ORDER]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m twin.validation_report", description=__doc__.split("\n\n")[0])
    ap.add_argument("--in", dest="inp", required=True, help="ems_summary.json of the shielded route")
    ap.add_argument("--out", required=True, help="markdown file outside any git work tree")
    ap.add_argument("--realized", help="realized monthly results (ledger output, JSON); optional")
    args = ap.parse_args(argv)
    out = Path(args.out)
    if inside_git_worktree(out):
        raise SystemExit("refusing to write the report inside a git work tree; use --out outside the repository")
    try:
        summary = json.loads(Path(args.inp).read_text())
        realized = json.loads(Path(args.realized).read_text()) if args.realized else None
        text = render(summary, realized)
        check_output(text)
    except json.JSONDecodeError:
        raise SystemExit("refused: input is not valid JSON") from None
    except ValueError as e:
        raise SystemExit(f"refused: {e}") from None
    except OSError:
        raise SystemExit("refused: input is not readable") from None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(f"wrote report ({len(SECTIONS)} sections)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
