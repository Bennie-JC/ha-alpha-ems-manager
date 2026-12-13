"""Pure measurement-source selector for duplicate sensors of one flow.

No Home Assistant imports. Ranks candidate series by completeness, resolution
and agreement with the energy balance, with hysteresis towards the configured
source so the choice does not flap.
"""

from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

WEIGHT_COMPLETENESS = 0.4
WEIGHT_RESOLUTION = 0.3
WEIGHT_RESIDUAL = 0.3
#: Interval (seconds) at or below which resolution scores 1.
FINE_INTERVAL_S = 60.0
#: Interval (seconds) at or above which resolution scores 0.
COARSE_INTERVAL_S = 3600.0
#: Mean absolute balance residual (W) at which agreement scores 0.
RESIDUAL_SCALE_W = 500.0
#: Samples (valid) a candidate needs before it is judged.
MIN_SAMPLES = 10
#: A rival must beat the configured source by this much to replace it.
HYSTERESIS_MARGIN = 0.05


@dataclass(frozen=True)
class Candidate:
    """One candidate sensor: timestamps in seconds, values (``None``/NaN = gap).

    ``residuals_w`` are the energy-balance residuals (``BalanceSample.residual_w``)
    obtained when this candidate is used as the flow; empty means unknown.
    """

    source: str
    timestamps: Sequence[float]
    values: Sequence[float | None]
    residuals_w: Sequence[float | None] = ()


@dataclass(frozen=True)
class SourceChoice:
    chosen: str
    scores: Mapping[str, float] = field(default_factory=dict)
    confidence: float = 0.0
    reasons: tuple[str, ...] = ()


def _ok(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def _score(c: Candidate) -> tuple[float, float, float] | None:
    n = len(c.values)
    stamps = [
        t for t, v in zip(c.timestamps, c.values, strict=False) if _ok(v) and _ok(t)
    ]
    if n == 0 or len(stamps) < MIN_SAMPLES:
        return None
    completeness = len(stamps) / n
    stamps.sort()
    gaps = [b - a for a, b in itertools.pairwise(stamps) if b > a]
    interval = statistics.median(gaps) if gaps else COARSE_INTERVAL_S
    span = COARSE_INTERVAL_S - FINE_INTERVAL_S
    resolution = min(1.0, max(0.0, (COARSE_INTERVAL_S - interval) / span))
    res = [abs(r) for r in c.residuals_w if _ok(r)]
    agreement = max(0.0, 1.0 - statistics.fmean(res) / RESIDUAL_SCALE_W) if res else 0.5
    return completeness, resolution, agreement


def select_source(candidates: Sequence[Candidate], configured: str) -> SourceChoice:
    """Pick the best candidate; keep ``configured`` unless clearly beaten.

    Fewer than two judgeable candidates returns ``configured`` with confidence 0.
    """
    scored: dict[str, tuple[float, float, float]] = {}
    for c in candidates:
        parts = _score(c)
        if parts is not None:
            scored[c.source] = parts
    if len(scored) < 2:
        return SourceChoice(configured, {}, 0.0, ("insufficient candidates or data",))
    scores = {
        s: round(
            WEIGHT_COMPLETENESS * p[0]
            + WEIGHT_RESOLUTION * p[1]
            + WEIGHT_RESIDUAL * p[2],
            4,
        )
        for s, p in scored.items()
    }
    best = max(scores, key=lambda s: (scores[s], s == configured))
    chosen = best
    reasons: list[str] = []
    if configured in scores and scores[best] - scores[configured] <= HYSTERESIS_MARGIN:
        chosen = configured
        if best != configured:
            reasons.append("within hysteresis margin: configured source kept")
    names = ("completeness", "resolution", "balance agreement")
    others = [s for s in scores if s != chosen]
    for name, idx in zip(names, range(3), strict=True):
        runner = max((scored[s][idx] for s in others), default=0.0)
        if scored[chosen][idx] > runner:
            reasons.append(f"best {name}")
    margin = scores[chosen] - max(scores[s] for s in others)
    confidence = round(min(1.0, max(0.0, margin / 0.5)), 4)
    return SourceChoice(chosen, scores, confidence, tuple(reasons))
