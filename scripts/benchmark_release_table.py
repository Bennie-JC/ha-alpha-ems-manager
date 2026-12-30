#!/usr/bin/env python3
"""Benchmark release table: one short Markdown table for the release result.

Columns: core figure, previous, this, difference, threshold, status. Built from
two history rows (`previous_row` of `benchmark_trend`), the gate verdicts
(`evaluate` of `benchmark_gate`) and the three levels of the row (rendered with
`benchmark_levels`). One line per template of `FIGURE_DIRECTION`: a templated
figure shows its worst concrete figure. Synthetic and practice figures sit in
separate sections; an unobserved figure reads `not observed`, never `pass`.
Shadow mode: the table only reports.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, _HERE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


bg = _load("benchmark_gate")
bl = _load("benchmark_levels")
bt = bg.bt
bf = bg.bf
FIGURE_DIRECTION = bt.FIGURE_DIRECTION

HEADER = ("core figure", "previous", "this", "difference", "threshold", "status")
# Templates whose value comes from realised (practice) data.
PRACTICE = frozenset(
    {"levels.realised_eur_per_year", "levels.gap_simulated_realised_eur"}
)
NON_FINAL = "non-final configuration"
# Worst first: decides which concrete figure represents a template.
_SEVERITY = (
    bg.BLOCKED,
    bg.MENTIONED,
    bg.NOT_COMPARABLE,
    bg.PASS,
    bg.NOT_OBSERVED,
)


class TableError(Exception):
    """A refusal; the message is safe to print."""


def _cell(value, signed: bool = False) -> str:
    if value is None or not bt._number(value):
        return bl.NOT_OBSERVED
    return f"{value:+g}" if signed else f"{value:g}"


def figure_lines(prev: dict, cur: dict, result: dict) -> list[dict]:
    """One entry per template of FIGURE_DIRECTION, in its order."""
    by_template: dict[str, list[str]] = {t: [] for t in FIGURE_DIRECTION}
    for name in result["figures"]:
        template = bf.match_figure(name)
        if template in by_template:
            by_template[template].append(name)
    lines = []
    for template in FIGURE_DIRECTION:
        names = by_template[template]
        if not names:
            lines.append(
                {
                    "figure": template,
                    "template": template,
                    "previous": None,
                    "this": None,
                    "difference": None,
                    "threshold": None,
                    "status": bg.NOT_OBSERVED,
                }
            )
            continue
        name = min(names, key=lambda n: _SEVERITY.index(result["figures"][n]["status"]))
        entry = result["figures"][name]
        lines.append(
            {
                "figure": name,
                "template": template,
                "previous": bf.figure_value(prev, name),
                "this": bf.figure_value(cur, name),
                "difference": entry["difference"],
                "threshold": entry["threshold"],
                "status": entry["status"],
            }
        )
    return lines


def _section(title: str, lines: list[dict], suffix: str) -> list[str]:
    out = [f"### {title}", "", "| " + " | ".join(HEADER) + " |"]
    out.append("|" + "|".join("---" for _ in HEADER) + "|")
    for ln in lines:
        out.append(
            "| "
            + " | ".join(
                (
                    ln["figure"] + suffix,
                    _cell(ln["previous"]),
                    _cell(ln["this"]),
                    _cell(ln["difference"], signed=True),
                    _cell(ln["threshold"]),
                    ln["status"],
                )
            )
            + " |"
        )
    return out


def render(prev: dict, cur: dict, thresholds: dict, notes: str) -> str:
    result = bg.evaluate(prev, cur, thresholds, notes)
    lines = figure_lines(prev, cur, result)
    synthetic = [ln for ln in lines if ln["template"] not in PRACTICE]
    practice = [ln for ln in lines if ln["template"] in PRACTICE]
    suffix = f" ({NON_FINAL})" if cur.get("final_configuration") is False else ""
    levels = cur.get("levels") if isinstance(cur.get("levels"), dict) else {}
    block = {
        "levels": {k: levels.get(k, bl.NOT_OBSERVED) for k in bl.LEVEL_KEYS},
        "sources": {
            "theoretical": "synthetic",
            "simulated": "synthetic",
            "realised": "practice",
        },
    }
    out = [
        f"## Benchmark result {cur.get('version')} (previous {prev.get('version')})",
        "",
        *_section("Synthetic", synthetic, suffix),
        "",
        *_section("Practice", practice, suffix),
        "",
        "### Levels",
        "",
        "```",
        bl.render_table(block),
        "```",
        "",
        "Mode: shadow",
    ]
    return "\n".join(out) + "\n"


def _read(path: Path, what: str) -> str:
    if not path.is_file():
        raise TableError(f"{what} file not found: {path}")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise TableError(f"{what} file is not readable: {path}") from None


def build(history: Path, notes: Path, version: str, thresholds: Path) -> str:
    _read(history, "history")
    notes_text = _read(notes, "notes")
    thresholds_text = _read(thresholds, "thresholds")
    try:
        rows = bt.load_history(history)
        limits = json.loads(thresholds_text)
    except ValueError:
        raise TableError("history or thresholds file is not valid JSON") from None
    cur = next((r for r in reversed(rows) if r.get("version") == version), None)
    if cur is None:
        raise TableError(f"no history row for version {version}")
    prev = bt.previous_row(rows, version)
    if prev is None:
        raise TableError(f"no comparable previous row for version {version}")
    return render(prev, cur, limits, notes_text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--history", required=True, type=Path)
    ap.add_argument("--notes", required=True, type=Path)
    ap.add_argument("--version", required=True)
    ap.add_argument("--thresholds", type=Path, default=bg.THRESHOLDS_PATH)
    ap.add_argument("--out", type=Path, help="also write the table (outside git)")
    args = ap.parse_args(argv)
    try:
        if args.out is not None and bl.inside_git_tree(args.out):
            raise TableError("--out inside a git tree is refused")
        table = build(args.history, args.notes, args.version, args.thresholds)
        if args.out is not None:
            args.out.write_text(table, encoding="utf-8")
    except TableError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    sys.stdout.write(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
