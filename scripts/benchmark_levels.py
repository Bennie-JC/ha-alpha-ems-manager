#!/usr/bin/env python3
"""Benchmark levels: theoretical, simulated and realised, side by side.

All three levels use one definition: the net energy cost including wear, in
EUR per year (lower is better; see docs/ems-ng/BENCHMARK.md and #5207).

- theoretical: perfect-foresight run of the harness result (aggregate).
- simulated: from the execution model only (benchmarks/execution-model), never
  from `insight/return_levels.py` (its planned/achievable figure is no level).
- realised: an aggregate read from `--realised <path>`, a file outside git (a
  private finance ledger aggregate). A missing figure is `not observed`.

Gaps are costs: gap_theoretical_simulated_eur = simulated - theoretical and
gap_simulated_realised_eur = realised - simulated; positive means a loss. A
gap with a missing side is `not observed`. Only aggregates are read and
written; a daily series in an input is refused, and `--out` refuses any path
inside a git tree. Mode: shadow (no planner, optimizer or execution change).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

NOT_OBSERVED = "not observed"
SOURCES = ("synthetic", "practice")
LEVEL_KEYS = (
    "theoretical_eur_per_year",
    "simulated_eur_per_year",
    "realised_eur_per_year",
    "gap_theoretical_simulated_eur",
    "gap_simulated_realised_eur",
)
_VALUE_KEY = "eur_per_year"


class LevelsError(Exception):
    """A refusal; the message is safe to print (never echoes file contents)."""


def _number(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LevelsError(f"{what} must be a number")
    if not math.isfinite(value):
        raise LevelsError(f"{what} must be finite")
    return float(value)


def _optional(value, what: str):
    return None if value is None else _number(value, what)


def _gap(a, b):
    """b - a, or `not observed` when a side is missing."""
    if a is None or b is None:
        return NOT_OBSERVED
    return round(b - a, 2)


def _source(value: str, what: str) -> str:
    if value not in SOURCES:
        raise LevelsError(f"{what} source must be one of: {', '.join(SOURCES)}")
    return value


def build_levels(
    *,
    theoretical: float | None,
    simulated: float | None,
    realised: float | None,
    theoretical_source: str = "synthetic",
    simulated_source: str = "synthetic",
    realised_source: str = "practice",
) -> dict:
    """Return {"levels": flat block for a row, "sources": per level label}."""
    t = _optional(theoretical, "theoretical")
    s = _optional(simulated, "simulated")
    r = _optional(realised, "realised")

    def fig(v):
        return NOT_OBSERVED if v is None else round(v, 2)

    levels = {
        "theoretical_eur_per_year": fig(t),
        "simulated_eur_per_year": fig(s),
        "realised_eur_per_year": fig(r),
        "gap_theoretical_simulated_eur": _gap(t, s),
        "gap_simulated_realised_eur": _gap(s, r),
    }
    sources = {
        "theoretical": _source(theoretical_source, "theoretical"),
        "simulated": _source(simulated_source, "simulated"),
        "realised": _source(realised_source, "realised"),
    }
    return {"levels": levels, "sources": sources}


def read_aggregate(path: Path | None, what: str):
    """Read `{"eur_per_year": <number>}`; no file or no key gives None."""
    if path is None:
        return None
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise LevelsError(f"{what} input is not readable JSON") from None
    if not isinstance(data, dict):
        raise LevelsError(f"{what} input must be an object of aggregates")
    value = data.get(_VALUE_KEY)
    if isinstance(value, (list, dict)):
        raise LevelsError(f"{what} input must be an aggregate, not a series")
    return _optional(value, what)


def render_table(result: dict) -> str:
    levels, sources = result["levels"], result["sources"]
    head = ["level", "source", "EUR per year", "gap to next level (EUR)"]
    rows = [
        (
            "theoretical",
            sources["theoretical"],
            levels["theoretical_eur_per_year"],
            levels["gap_theoretical_simulated_eur"],
        ),
        (
            "simulated",
            sources["simulated"],
            levels["simulated_eur_per_year"],
            levels["gap_simulated_realised_eur"],
        ),
        ("realised", sources["realised"], levels["realised_eur_per_year"], "-"),
    ]
    table = [head, *[[str(c) for c in row] for row in rows]]
    widths = [max(len(r[i]) for r in table) for i in range(4)]
    lines = [
        "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)) for r in table
    ]
    note = (
        "Net energy cost including wear, EUR per year; gap = next level minus "
        "this level (positive = loss)."
    )
    return "\n".join([*lines, note])


def inside_git_tree(path: Path) -> bool:
    """True when the path or any parent holds a `.git` entry."""
    p = Path(path).resolve()
    return any((d / ".git").exists() for d in (p, *p.parents))


def write_out(result: dict, out: Path) -> None:
    if inside_git_tree(out):
        raise LevelsError("--out inside a git tree is refused")
    payload = {"levels": result["levels"], "sources": result["sources"]}
    Path(out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--theoretical", type=Path, help="aggregate JSON (harness)")
    ap.add_argument("--simulated", type=Path, help="aggregate JSON (exec. model)")
    ap.add_argument("--realised", type=Path, help="aggregate JSON outside git")
    ap.add_argument("--theoretical-source", default="synthetic", choices=SOURCES)
    ap.add_argument("--simulated-source", default="synthetic", choices=SOURCES)
    ap.add_argument("--realised-source", default="practice", choices=SOURCES)
    ap.add_argument("--out", type=Path, help="write the levels JSON (outside git)")
    args = ap.parse_args(argv)
    try:
        if args.out is not None and inside_git_tree(args.out):
            raise LevelsError("--out inside a git tree is refused")
        result = build_levels(
            theoretical=read_aggregate(args.theoretical, "theoretical"),
            simulated=read_aggregate(args.simulated, "simulated"),
            realised=read_aggregate(args.realised, "realised"),
            theoretical_source=args.theoretical_source,
            simulated_source=args.simulated_source,
            realised_source=args.realised_source,
        )
        if args.out is not None:
            write_out(result, args.out)
    except LevelsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print(render_table(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
