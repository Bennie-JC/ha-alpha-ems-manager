"""Tiny synthetic fixture generator (fixed seed, no real data).

``python -m tools.simulation.fixture OUT.csv`` writes the bundle. The committed
copy lives in ``tests/fixtures/simulation/bundle.csv``.
"""

from __future__ import annotations

import math
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .bundle import COLUMNS

SEED = 20260101
DAYS = 4
START = datetime(2026, 1, 1, tzinfo=UTC)


def generate_csv(seed: int = SEED, days: int = DAYS) -> str:
    rng = random.Random(seed)
    lines = [",".join(COLUMNS)]
    for i in range(days * 24):
        ts = START + timedelta(hours=i)
        h = ts.hour
        sun = max(0.0, math.sin((h - 6) / 12 * math.pi))
        pv = 3.0 * sun * (0.6 + 0.4 * rng.random())
        load = 0.4 + (0.6 if 17 <= h <= 21 else 0.0) + 0.2 * rng.random()
        imp = 0.20 + (0.12 if 17 <= h <= 21 else 0.0) - (0.08 if 1 <= h <= 5 else 0.0)
        imp += 0.02 * rng.random()
        exp = max(0.0, imp - 0.15)
        f_load = load * (0.9 + 0.2 * rng.random())
        f_pv = pv * (0.8 + 0.4 * rng.random())
        vals = (load, pv, imp, exp, f_load, f_pv)
        lines.append(
            ts.strftime("%Y-%m-%dT%H:%M:%SZ") + "," + ",".join(f"{v:.4f}" for v in vals)
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m tools.simulation.fixture OUT.csv", file=sys.stderr)
        return 2
    Path(args[0]).write_bytes(generate_csv().encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
