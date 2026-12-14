"""Audit step 5: the daily report (``report.json`` and ``report.md``).

The report holds per-quarter values BY DESIGN (the costly quarters with their
class and forecast errors), so it is PRIVATE data and ``private_run.check_output``
is deliberately NOT used on it: that guard refuses exactly such lists. The only
protection is the destination: ``write_report`` calls
``ems_private_run.refuse_out`` (outside any git work tree, symlinks resolved,
outside the data directory) BEFORE anything is created, and a refusal writes
nothing. Both files are written only after both texts were rendered.

Per day: the actual cost, the hindsight optimum and the self-consumption
baseline, the result against each (``regret_vs_hindsight_eur`` and
``gain_vs_selfcons_eur``) and the quarter count. A day's figures are the sum of
its quarters (``audit_hindsight.daily_table``); a day that could not be valued is
``not_checked`` with no figures. Prices follow the price step: the 2026 annual
netting cap, per-quarter post-netting terms from the rules date on.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from .audit_classify import CLASSES, ERROR_COLUMNS, class_totals, uncertainty_by_track
from .audit_hindsight import COST_COLUMNS
from .audit_totals import STRATEGIES, strategy_totals
from .ems_private_run import refuse_out

JSON_NAME = "report.json"
MD_NAME = "report.md"
SCHEMA_VERSION = 1


def _num(v, nd: int = 6):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return round(float(v), nd)


def build_report(
    quarters: pd.DataFrame,
    days: pd.DataFrame,
    classified: pd.DataFrame,
    soc: pd.DataFrame | None = None,
    soc_value_eur_kwh: float = 0.0,
) -> dict:
    """Report dict: ``days``, the costly ``quarters``, the totals per class and
    the totals per strategy (day, month, year; ``audit_totals``).

    ``soc`` optionally holds the ``<strategy>_end_soc_kwh`` columns on the
    quarters' index; they switch on the end SoC and the stored-energy correction.
    """
    day_rows = []
    for day, r in days.iterrows():
        row = {"day": str(day), "status": r["status"], "quarters": int(r["quarters"])}
        row.update({c: _num(r[c]) for c in COST_COLUMNS})
        day_rows.append(row)
    costly = classified[classified["class"].isin(CLASSES)]
    q_rows = []
    for ts, r in costly.iterrows():
        row = {
            "quarter_start": ts.isoformat(),
            "class": r["class"],
            "regret_vs_hindsight_eur": _num(
                quarters.loc[ts, "regret_vs_hindsight_eur"]
            ),
        }
        row.update({c: _num(r[c]) for c in ERROR_COLUMNS.values()})
        q_rows.append(row)
    ok = days[days["status"] == "checked"]
    return {
        "schema_version": SCHEMA_VERSION,
        "days": day_rows,
        "costly_quarters": q_rows,
        "strategy_totals": strategy_totals(
            quarters if soc is None else quarters.join(soc), soc_value_eur_kwh
        ),
        "totals_per_class": class_totals(classified, quarters),
        "uncertainty_by_track": uncertainty_by_track(classified, quarters),
        "totals": {
            "days_checked": len(ok),
            "days_not_checked": int(len(days) - len(ok)),
            **{c: _num(ok[c].sum()) for c in COST_COLUMNS},
        },
    }


def _totals_markdown(totals: dict, f) -> list[str]:
    lines: list[str] = []
    for period in ("month", "year"):
        rows = totals.get(period)
        if not rows:
            continue
        lines += ["", f"## Totals per strategy ({period})", ""]
        lines += [
            "| period | strategy | cost | end SoC kWh | corrected cost |",
            "|---|---|---|---|---|",
        ]
        for label, entry in rows.items():
            for name in STRATEGIES:
                t = entry[name]
                lines.append(
                    f"| {label} | {name} | {f(t['cost_eur'])} | "
                    f"{f(t.get('end_soc_kwh'))} | {f(t.get('corrected_cost_eur'))} |"
                )
    return lines


def render_markdown(report: dict) -> str:
    """Markdown view of ``report`` (same numbers as the JSON)."""

    def f(v):
        return "n/a" if v is None else f"{v:.4f}"

    lines = ["# EMS audit report", "", "## Days", ""]
    lines.append(
        "| day | status | quarters | actual | hindsight | self-cons | regret | gain |"
    )
    lines.append("|---|---|---|---|---|---|---|---|")
    for d in report["days"]:
        lines.append(
            f"| {d['day']} | {d['status']} | {d['quarters']} | "
            f"{f(d['actual_cost_eur'])} | {f(d['hindsight_cost_eur'])} | "
            f"{f(d['selfcons_cost_eur'])} | {f(d['regret_vs_hindsight_eur'])} | "
            f"{f(d['gain_vs_selfcons_eur'])} |"
        )
    lines += [
        "",
        "Regret is the cost above the hindsight optimum (EUR); gain is the",
        "saving against self-consumption (EUR).",
        "",
    ]
    lines += [
        "## Costly quarters per class",
        "",
        "| class | quarters | regret |",
        "|---|---|---|",
    ]
    for name, t in report["totals_per_class"].items():
        lines.append(f"| {name} | {t['quarters']} | {f(t['regret_eur'])} |")
    lines += ["", "## Forecast uncertainty per track", ""]
    lines += ["| track | quarters | bias | mean abs error |", "|---|---|---|---|"]
    for track, t in report["uncertainty_by_track"].items():
        lines.append(
            f"| {track} | {t['quarters']} | {f(t['bias'])} | {f(t['mean_abs_error'])} |"
        )
    lines += ["", "## Costly quarters", ""]
    lines += ["| quarter start | class | regret |", "|---|---|---|"]
    for q in report["costly_quarters"]:
        lines.append(
            f"| {q['quarter_start']} | {q['class']} | "
            f"{f(q['regret_vs_hindsight_eur'])} |"
        )
    lines += _totals_markdown(report.get("strategy_totals", {}), f)
    return "\n".join(lines) + "\n"


def write_report(report: dict, out: Path, data: Path) -> list[Path]:
    """Refuse ``out`` like the other private runs, then write both files."""
    reason = refuse_out(Path(out), Path(data))
    if reason:
        raise ValueError(reason)
    json_text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    md_text = render_markdown(report)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / JSON_NAME, out / MD_NAME]
    paths[0].write_text(json_text)
    paths[1].write_text(md_text)
    return paths
