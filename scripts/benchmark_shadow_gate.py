#!/usr/bin/env python3
"""Fixed benchmark gate: compare a shadow correction with and without it.

Pure and script-side. It takes two per-day net-EUR result mappings (baseline
and corrected, produced elsewhere) and builds one gate line. It never runs the
benchmark and reads no calibration or owner data. Gate lines hold aggregates
only (day labels and EUR).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_GATE_HISTORY = (
    Path(__file__).resolve().parent.parent
    / "benchmarks"
    / "fixed-2026"
    / "gate_history.jsonl"
)
CATEGORY = "battery efficiency"


class GateError(ValueError):
    """Raised for unusable gate inputs."""


def _clean(values: Any, name: str) -> dict[str, float]:
    if not isinstance(values, dict) or not values:
        raise GateError(f"{name} must be a non-empty mapping of day label to EUR")
    out: dict[str, float] = {}
    for day, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise GateError(f"{name}[{day}] is not a number")
        if value != value or value in (float("inf"), float("-inf")):
            raise GateError(f"{name}[{day}] is not finite")
        out[str(day)] = float(value)
    return out


def evaluate_gate(
    baseline: dict[str, float], corrected: dict[str, float], *, label: str
) -> dict[str, Any]:
    """Return the gate line for two ``{day_label: net_eur}`` mappings."""
    base = _clean(baseline, "baseline")
    corr = _clean(corrected, "corrected")
    if set(base) != set(corr):
        raise GateError("baseline and corrected must cover the same days")
    days = sorted(base)
    delta = {d: round(corr[d] - base[d], 6) for d in days}
    total = round(sum(delta.values()), 6)
    return {
        "label": str(label),
        "category": CATEGORY,
        "days": days,
        "net_eur_baseline": {d: base[d] for d in days},
        "net_eur_corrected": {d: corr[d] for d in days},
        "delta_eur": delta,
        "delta_total_eur": total,
        "would_change": any(v != 0 for v in delta.values()),
        "synthetic": True,
        "practice_evidence": False,
    }


def append_gate_line(line: dict[str, Any], path: Path = DEFAULT_GATE_HISTORY) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, sort_keys=True) + "\n")


def load_results(path: Path) -> dict[str, float]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GateError(f"cannot read results file {Path(path).name}: {exc}") from exc
    return _clean(data, Path(path).name)
