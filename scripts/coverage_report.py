#!/usr/bin/env python3
"""Turn combined coverage data into a per-module / per-file markdown report.

Report only: the exit code never depends on the coverage figures. Reads the
``.coverage`` file that ``coverage combine`` wrote (default: ``.coverage``) and
prints markdown to stdout, lowest coverage first, with the missing lines
summarised as ranges.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

import coverage


def ranges(lines: list[int], limit: int = 12) -> str:
    """Collapse sorted line numbers into ``a-b`` ranges, capped at ``limit``."""
    out: list[str] = []
    start = prev = None
    for n in lines:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = n
    if start is not None:
        out.append(str(start) if start == prev else f"{start}-{prev}")
    if len(out) > limit:
        return ", ".join(out[:limit]) + f", ... (+{len(out) - limit} more)"
    return ", ".join(out)


def _norm(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def pct(stmts: int, miss: int) -> float:
    return 100.0 if stmts == 0 else 100.0 * (stmts - miss) / stmts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-file", default=".coverage")
    ap.add_argument("--xml", help="also write a Cobertura XML report here")
    args = ap.parse_args()

    cov = coverage.Coverage(data_file=args.data_file)
    cov.load()
    # Measured files, plus every source file nothing ever imported (0%): the data
    # file only lists files that ran, but "untested" is exactly what this is for.
    files = {_norm(p) for p in cov.get_data().measured_files()}
    for src in cov.config.source or []:
        files.update(_norm(str(p)) for p in Path(src).rglob("*.py"))
    prefixes = tuple(s.rstrip("/") + "/" for s in cov.config.source or [])
    rows = []
    for path in sorted(files):
        if prefixes and not path.startswith(prefixes):
            continue
        _, stmts, _, missing, _ = cov.analysis2(path)
        rows.append((path, len(stmts), len(missing), sorted(missing)))
    if args.xml:
        cov.xml_report(outfile=args.xml)

    total_s = sum(r[1] for r in rows)
    total_m = sum(r[2] for r in rows)
    print("# Coverage report (report only, no gate)\n")
    print(
        f"**Total:** {pct(total_s, total_m):.1f}% "
        f"({total_s - total_m}/{total_s} statements, {total_m} missed, "
        f"{len(rows)} files)\n"
    )

    mods: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for path, s, m, _ in rows:
        mod = path.replace("\\", "/").rsplit("/", 1)[0]
        mods[mod][0] += s
        mods[mod][1] += m
        mods[mod][2] += 1
    print("## Per module (lowest first)\n")
    print("| Module | Files | Statements | Missed | Cover |")
    print("|---|---:|---:|---:|---:|")
    for mod, (s, m, n) in sorted(mods.items(), key=lambda kv: pct(kv[1][0], kv[1][1])):
        print(f"| `{mod}` | {n} | {s} | {m} | {pct(s, m):.1f}% |")

    print("\n## Per file (lowest first)\n")
    print("| File | Statements | Missed | Cover | Missing lines |")
    print("|---|---:|---:|---:|---|")
    for path, s, m, miss in sorted(rows, key=lambda r: (pct(r[1], r[2]), -r[2], r[0])):
        print(f"| `{path}` | {s} | {m} | {pct(s, m):.1f}% | {ranges(miss)} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
