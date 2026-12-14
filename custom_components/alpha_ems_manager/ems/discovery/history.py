"""Read-only history evidence: aligned series with coverage and variation.

Pure and stdlib only. Turns recorder samples of candidate entities into
series on one fixed grid, with a limited forward-fill. A series with too
little coverage, or one that is (nearly) constant, gives no evidence.
This module never reads the recorder and never writes anything; the caller
supplies the samples (see ``option_suggestions.async_read_history``).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .own import OwnContext, is_own_entity

# --- Tunables (one block) ---------------------------------------------------
#: Grid step in seconds.
HISTORY_GRID_STEP_S = 300.0
#: A sample is carried forward over at most this many grid steps.
HISTORY_MAX_FFILL_STEPS = 6
#: Minimum share of grid points that hold a value.
HISTORY_MIN_COVERAGE = 0.5
#: Minimum spread (max - min) of the aligned values.
HISTORY_MIN_VARIATION = 1e-6

Sample = tuple[float, float]
SECONDS_PER_DAY = 86400.0


@dataclass(frozen=True)
class HistoryEvidence:
    """An aligned series of one candidate; ``None`` marks a gap."""

    entity_id: str
    start: float
    step: float
    values: tuple[float | None, ...]
    coverage: float
    variation: float
    days: int


def align_series(
    samples: Iterable[Sample], start: float, end: float, step: float
) -> tuple[float | None, ...]:
    """Place samples on the grid ``start, start+step, ... < end``.

    Each grid point takes the last sample at or before it, but only when that
    sample is at most ``HISTORY_MAX_FFILL_STEPS`` steps old. Non-finite values
    are dropped. Deterministic: the input is sorted first.
    """
    if step <= 0 or end <= start:
        return ()
    ordered = sorted((t, v) for t, v in samples if math.isfinite(t + v))
    n = math.ceil((end - start) / step)
    max_age = HISTORY_MAX_FFILL_STEPS * step
    out: list[float | None] = []
    i = 0
    last: Sample | None = None
    for k in range(n):
        t = start + k * step
        while i < len(ordered) and ordered[i][0] <= t:
            last = ordered[i]
            i += 1
        out.append(last[1] if last is not None and t - last[0] <= max_age else None)
    return tuple(out)


def series_evidence(
    entity_id: str,
    samples: Iterable[Sample],
    start: float,
    end: float,
    step: float = HISTORY_GRID_STEP_S,
) -> HistoryEvidence | None:
    """Return the evidence of one series, or ``None`` when it proves nothing."""
    values = align_series(samples, start, end, step)
    present = [v for v in values if v is not None]
    if not values or not present:
        return None
    coverage = len(present) / len(values)
    variation = max(present) - min(present)
    if coverage < HISTORY_MIN_COVERAGE or variation < HISTORY_MIN_VARIATION:
        return None
    first = next(k for k, v in enumerate(values) if v is not None)
    last = max(k for k, v in enumerate(values) if v is not None)
    span = (last - first + 1) * step
    return HistoryEvidence(
        entity_id=entity_id,
        start=start,
        step=step,
        values=values,
        coverage=coverage,
        variation=variation,
        days=max(1, math.ceil(span / SECONDS_PER_DAY)),
    )


class _Ref:
    """Minimal entity-like object so the own-entity layer can judge an id."""

    def __init__(self, entity_id: str) -> None:
        self.entity_id = entity_id


def build_history_evidence(
    history: Mapping[str, tuple[str | None, Sequence[Sample]]],
    candidates: Iterable[str],
    start: float,
    end: float,
    own_context: OwnContext | None = None,
    step: float = HISTORY_GRID_STEP_S,
) -> dict[str, HistoryEvidence]:
    """Evidence per candidate id; own, missing and weak series are left out."""
    found: dict[str, HistoryEvidence] = {}
    for entity_id in sorted(set(candidates)):
        if is_own_entity(_Ref(entity_id), own_context):
            continue
        entry: Any = history.get(entity_id)
        if not entry:
            continue
        evidence = series_evidence(entity_id, entry[1], start, end, step)
        if evidence is not None:
            found[entity_id] = evidence
    return found
