#!/usr/bin/env python3
"""Benchmark gate: pure regression check of two history rows per core figure.

Verdict per figure: pass, mentioned, blocked, not observed or not comparable.
The figure list and directions come from `FIGURE_DIRECTION` of
`benchmark_trend`; thresholds from benchmarks/fixed-2026/thresholds.json
(one entry per figure template, values marked `proposed`). Shadow mode: the
caller decides what to do with `blocked`; this module only reports.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "benchmark_trend", Path(__file__).resolve().with_name("benchmark_trend.py")
)
assert _spec is not None and _spec.loader is not None
bt = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("benchmark_trend", bt)
_spec.loader.exec_module(bt)
bf = bt.bf
FIGURE_DIRECTION = bt.FIGURE_DIRECTION

THRESHOLDS_PATH = (
    Path(__file__).resolve().parent.parent / "benchmarks/fixed-2026/thresholds.json"
)
PASS = "pass"
MENTIONED = "mentioned"
BLOCKED = "blocked"
NOT_OBSERVED = "not observed"
NOT_COMPARABLE = "not comparable"


def load_thresholds(path: Path = THRESHOLDS_PATH) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _limit(thresholds: dict, template: str):
    entry = (thresholds.get("thresholds") or {}).get(template)
    value = entry.get("max_deterioration") if isinstance(entry, dict) else None
    return value if bt._number(value) else None


def is_mentioned(notes_text: str | None, figure: str) -> bool:
    """True when a line reads `Benchmark: <figure> accepted <reason>`."""
    pattern = rf"^\s*Benchmark:\s+{re.escape(figure)}\s+accepted\s+\S"
    return re.search(pattern, notes_text or "", re.MULTILINE) is not None


def evaluate(
    prev_row: dict, cur_row: dict, thresholds: dict, notes_text: str = "", changed=None
) -> dict:
    """Verdict per figure plus report lines.

    A deterioration at or below the threshold passes; above it the figure is
    `mentioned` with a mention line in `notes_text`, else `blocked`. A null
    figure in either row, or a figure without threshold, is `not observed`.
    Rows with another manifest hash give `not comparable`. `changed` is an
    optional list of changed planner files: those not exercised by the
    benchmark are listed in `report`, never a block."""
    same = prev_row.get("manifest_hash") == cur_row.get("manifest_hash")
    figures: dict = {}
    for name in bt._figure_names(prev_row, cur_row):
        template = bf.match_figure(name)
        entry = {"status": NOT_OBSERVED, "difference": None, "threshold": None}
        figures[name] = entry
        if template is None or template not in FIGURE_DIRECTION:
            continue
        entry["threshold"] = _limit(thresholds, template)
        if not same:
            entry["status"] = NOT_COMPARABLE
            continue
        a, b = bf.figure_value(prev_row, name), bf.figure_value(cur_row, name)
        if not bt._number(a) or not bt._number(b) or entry["threshold"] is None:
            continue
        diff = b - a
        entry["difference"] = diff
        worse = diff if FIGURE_DIRECTION[template] == bt.LOWER else -diff
        if worse <= entry["threshold"]:
            entry["status"] = PASS
        elif is_mentioned(notes_text, name):
            entry["status"] = MENTIONED
        else:
            entry["status"] = BLOCKED
    report = [
        f"{n}: {e['status']}"
        + ("" if e["difference"] is None else f" diff {e['difference']:+g}")
        for n, e in figures.items()
    ]
    if changed is not None:
        unexercised = [f for f, ex in bf.classify(changed) if not ex]
        report.append(
            "Changed planner files not exercised by the benchmark: "
            + (", ".join(unexercised) if unexercised else "none")
        )
    return {
        "figures": figures,
        "blocked": [n for n, e in figures.items() if e["status"] == BLOCKED],
        "not_exercised": [f for f, ex in bf.classify(changed or []) if not ex],
        "report": report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--thresholds", type=Path, default=THRESHOLDS_PATH)
    args = parser.parse_args(argv)
    rows = bt.load_history(args.history)
    cur = next((r for r in reversed(rows) if r.get("version") == args.version), None)
    prev = bt.previous_row(rows, args.version)
    if cur is None or prev is None:
        print("no comparable previous version", file=sys.stderr)
        return 1
    notes = args.notes.read_text(encoding="utf-8") if args.notes else ""
    result = evaluate(prev, cur, load_thresholds(args.thresholds), notes)
    print("\n".join(result["report"]))
    return 2 if result["blocked"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
