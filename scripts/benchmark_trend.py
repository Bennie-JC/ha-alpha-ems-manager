#!/usr/bin/env python3
"""Benchmark trend: pure comparison with the previous version and a trend series.

Works on history rows (dicts) only. The one I/O is reading the history file in
`main`. Only rows with an equal `manifest_hash` are compared (the comparability
rule of docs/ems-ng/BENCHMARK.md). Figures are read with `figure_value` of
`benchmark_fixed`; this module owns `FIGURE_DIRECTION`, which other tooling
imports instead of copying it.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "benchmark_fixed", Path(__file__).resolve().with_name("benchmark_fixed.py")
)
assert _spec is not None and _spec.loader is not None
bf = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("benchmark_fixed", bf)
_spec.loader.exec_module(bf)

LOWER = "lower"
HIGHER = "higher"

# Figure template (as written in FIGURE_NAMES) -> which direction is better.
# Costs, wear, missed EUR, forecast errors, gaps and runtime: lower is better.
# `eur_per_year` is a net energy cost including wear (see BENCHMARK.md), so
# lower is better, also for the levels. A learning effect is a gain: higher.
FIGURE_DIRECTION = {
    "eur_per_year": LOWER,
    "cycles": LOWER,
    "wear_eur": LOWER,
    "net_before_wear_eur_per_year": LOWER,
    "dc_kwh_charged": LOWER,
    "dc_kwh_discharged": LOWER,
    "runtime_s": LOWER,
    "missed_eur_by_cause.<cause>": LOWER,
    "forecast_mae_by_horizon.<forecast>_<lead_bucket>_mae": LOWER,
    "learning.<item>_effect_eur": HIGHER,
    "learning.<item>_degradation": LOWER,
    "levels.theoretical_eur_per_year": LOWER,
    "levels.simulated_eur_per_year": LOWER,
    "levels.realised_eur_per_year": LOWER,
    "levels.gap_theoretical_simulated_eur": LOWER,
    "levels.gap_simulated_realised_eur": LOWER,
}

NOT_COMPARABLE = "not comparable"
NOT_AVAILABLE = "n/a"
NO_PREVIOUS = "no previous version"
IMPROVED = "improved"
DETERIORATED = "deteriorated"
EQUAL = "equal"


def direction(figure: str) -> str | None:
    template = bf.match_figure(figure)
    return FIGURE_DIRECTION.get(template) if template else None


def previous_row(rows: list[dict], version: str) -> dict | None:
    """Row before the (last) row of `version`, same manifest hash, other version.

    The order of `rows` is the order of the history. None when `version` is
    absent or no earlier row shares its manifest hash."""
    index = None
    for i, row in enumerate(rows):
        if row.get("version") == version:
            index = i
    if index is None:
        return None
    current = rows[index]
    for row in reversed(rows[:index]):
        if (
            row.get("manifest_hash") == current.get("manifest_hash")
            and row.get("version") != version
        ):
            return row
    return None


def compare_figures(prev: dict | None, cur: dict, figures=None) -> dict:
    """Per figure: previous, current, difference (cur - prev) and verdict.

    Without `prev`: status NO_PREVIOUS. A differing manifest hash gives
    NOT_COMPARABLE and no difference. A null figure in either row gives
    NOT_AVAILABLE, never a difference of 0."""
    names = list(figures) if figures is not None else _figure_names(prev, cur)
    out = {}
    for name in names:
        entry: dict = {"previous": None, "current": None, "difference": None}
        if prev is None:
            entry["status"] = NO_PREVIOUS
        elif prev.get("manifest_hash") != cur.get("manifest_hash"):
            entry["status"] = NOT_COMPARABLE
        else:
            a, b = bf.figure_value(prev, name), bf.figure_value(cur, name)
            entry["previous"], entry["current"] = a, b
            if not _number(a) or not _number(b):
                entry["status"] = NOT_AVAILABLE
            else:
                diff = b - a
                entry["difference"] = diff
                entry["status"] = _verdict(name, diff)
        out[name] = entry
    return out


def trend(
    rows: list[dict], figure: str, manifest_hash: str | None = None
) -> list[dict]:
    """Every version in history order for one figure, same manifest hash.

    `manifest_hash` defaults to that of the last row. Each entry holds the
    version and the value (None when the figure is null)."""
    if not rows:
        return []
    wanted = (
        manifest_hash if manifest_hash is not None else rows[-1].get("manifest_hash")
    )
    series = []
    for row in rows:
        if row.get("manifest_hash") != wanted:
            continue
        value = bf.figure_value(row, figure)
        series.append(
            {
                "version": row.get("version"),
                "value": value if _number(value) else None,
            }
        )
    return series


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _verdict(name: str, diff: float) -> str:
    if diff == 0:
        return EQUAL
    better = direction(name)
    if better is None:
        return NOT_AVAILABLE
    return IMPROVED if (diff < 0) == (better == LOWER) else DETERIORATED


def _figure_names(prev: dict | None, cur: dict) -> list[str]:
    """Concrete figure names present in the rows, in FIGURE_DIRECTION order."""
    names = []
    for template in FIGURE_DIRECTION:
        if "<" not in template:
            names.append(template)
            continue
        block = template.partition(".")[0]
        for row in (prev, cur):
            values = (row or {}).get(block)
            if isinstance(values, dict):
                for k in values:
                    name = f"{block}.{k}"
                    if bf.match_figure(name) == template and name not in names:
                        names.append(name)
    return names


def load_history(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", required=True, type=Path)
    parser.add_argument("--version", help="compare this version with the previous one")
    parser.add_argument("--figure", help="print the trend of this figure")
    args = parser.parse_args(argv)
    rows = load_history(args.history)
    if args.figure:
        for item in trend(rows, args.figure):
            value = NOT_AVAILABLE if item["value"] is None else item["value"]
            print(f"{item['version']}: {value}")
        return 0
    version = args.version or (rows[-1]["version"] if rows else "")
    cur = next((r for r in reversed(rows) if r.get("version") == version), None)
    if cur is None:
        print(f"no history row for version {version}", file=sys.stderr)
        return 1
    for name, e in compare_figures(previous_row(rows, version), cur).items():
        diff = "" if e["difference"] is None else f" diff {e['difference']:+g}"
        print(f"{name}: {e['status']}{diff}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
