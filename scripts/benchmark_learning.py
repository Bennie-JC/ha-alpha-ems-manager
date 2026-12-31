#!/usr/bin/env python3
"""Benchmark learning: the EUR effect per learned item.

One result set with all learning is compared with N control result sets, each
with ONE learned item switched off. Effect per item = cost without that item
minus cost with all learning (EUR per year; positive means learning saves
money). The script does not run the benchmark; see
docs/ems-ng/BENCHMARK_LEARNING.md for the run procedure and assumptions.

Reads only `calibration_sha256` and `annual.totals.<strategy>.total_cost_eur`
of each results.json. Output is the flat `learning` block of a history row:
`<item>_effect_eur` and `<item>_degradation`. `--out` refuses any path inside
a git tree. Mode: shadow (no planner, optimizer or execution change).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

DEFAULT_STRATEGY = "S3"  # PLANNER_NAME in benchmark_fixed.py
ITEM_RE = re.compile(r"[a-z][a-z0-9_]*\Z")


class LearningError(Exception):
    """A refused input, reported as one clear line."""


def read_result_set(path: Path, strategy: str) -> tuple[str, float]:
    """Return (calibration_sha256, total_cost_eur) of one results.json."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LearningError(f"cannot read {path}: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise LearningError(f"{path}: results must be a JSON object")
    sha = data.get("calibration_sha256")
    if not isinstance(sha, str) or not sha:
        raise LearningError(f"{path}: missing key calibration_sha256")
    annual = data.get("annual")
    totals = annual.get("totals") if isinstance(annual, dict) else None
    entry = totals.get(strategy) if isinstance(totals, dict) else None
    if not isinstance(entry, dict):
        raise LearningError(f"{path}: missing key annual.totals.{strategy}")
    cost = entry.get("total_cost_eur")
    if (
        isinstance(cost, bool)
        or not isinstance(cost, (int, float))
        or not math.isfinite(cost)
    ):
        raise LearningError(
            f"{path}: missing key annual.totals.{strategy}.total_cost_eur"
        )
    return sha, float(cost)


def parse_without(specs: list[str]) -> list[tuple[str, Path]]:
    """Parse `<item>=<path>` arguments; refuse bad slugs and repeats."""
    out: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for spec in specs:
        item, sep, path = spec.partition("=")
        if not sep or not path:
            raise LearningError(f"--without {spec!r}: expected <item>=<path>")
        if not ITEM_RE.match(item):
            raise LearningError(
                f"--without: item {item!r} is not a slug [a-z][a-z0-9_]*"
            )
        if item in seen:
            raise LearningError(f"--without: item {item!r} is given more than once")
        seen.add(item)
        out.append((item, Path(path)))
    if not out:
        raise LearningError("at least one --without <item>=<path> is required")
    return out


def build_learning(
    with_path: Path, without: list[tuple[str, Path]], strategy: str
) -> dict:
    """Return the flat `learning` block."""
    sha, with_cost = read_result_set(with_path, strategy)
    block: dict = {}
    for item, path in without:
        other_sha, cost = read_result_set(path, strategy)
        if other_sha != sha:
            raise LearningError(
                f"calibration_sha256 of {path} differs from {with_path}"
            )
        effect = round(cost - with_cost, 2)
        block[f"{item}_effect_eur"] = effect
        block[f"{item}_degradation"] = effect < 0
    return block


def render(block: dict) -> str:
    lines = [json.dumps(block, indent=2, sort_keys=True)]
    for key, value in block.items():
        if key.endswith("_degradation") and value:
            item = key[: -len("_degradation")]
            lines.append(f"degradation: {item} (learning costs money)")
    return "\n".join(lines)


def inside_git_tree(path: Path) -> bool:
    """True when the path or any parent holds a `.git` entry."""
    p = Path(path).resolve()
    return any((d / ".git").exists() for d in (p, *p.parents))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--with", dest="with_path", type=Path, required=True)
    ap.add_argument("--without", action="append", default=[], metavar="ITEM=PATH")
    ap.add_argument("--strategy", default=DEFAULT_STRATEGY)
    ap.add_argument("--out", type=Path, help="write the block JSON (outside git)")
    args = ap.parse_args(argv)
    try:
        if args.out is not None and inside_git_tree(args.out):
            raise LearningError("--out inside a git tree is refused")
        block = build_learning(
            args.with_path, parse_without(args.without), args.strategy
        )
        if args.out is not None:
            Path(args.out).write_text(
                json.dumps(block, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
    except LearningError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    print(render(block))
    return 0


if __name__ == "__main__":
    sys.exit(main())
