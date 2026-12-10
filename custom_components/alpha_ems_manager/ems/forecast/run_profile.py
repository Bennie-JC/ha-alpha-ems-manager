"""Pure run-profile learner for one deferrable appliance (no Home Assistant).

The input is the quarterly energy series (kWh) of one deferrable sub-meter;
``None`` means unknown. Limitation: one role may sum several appliances, in
which case the learned profile describes a mix, not a single appliance.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import floor
from statistics import median


@dataclass(frozen=True)
class RunProfile:
    """Typical run: median energy, median duration and per-quarter shape."""

    energy_kwh: float
    duration_quarters: int
    shape_kwh: tuple[float, ...]
    runs: int


def _detect_runs(
    series: Sequence[float | None], threshold: float, max_gap: int
) -> list[list[float]]:
    """Return the per-quarter energies of every run (gaps included)."""
    runs: list[list[float]] = []
    current: list[float] = []
    gap: list[float] = []
    for value in series:
        if value is None:
            if current:
                runs.append(current)
            current, gap = [], []
        elif value > threshold:
            if current:
                current.extend(gap)
            current.append(value)
            gap = []
        elif current:
            gap.append(value)
            if len(gap) > max_gap:
                runs.append(current)
                current, gap = [], []
    if current:
        runs.append(current)
    return runs


def learn_run_profile(
    series_kwh: Sequence[float | None],
    *,
    start_threshold_kwh: float,
    min_runs: int = 3,
    max_gap: int = 1,
) -> RunProfile | None:
    """Learn a typical run, or ``None`` with fewer than ``min_runs`` runs.

    A quarter is active when its value is strictly above the threshold. A run
    is a maximal block of active quarters; up to ``max_gap`` inactive known
    quarters inside are merged. ``None`` always ends a run and adds no energy.
    The duration is the median length rounded half up; the shape is the median
    per quarter index over runs at least that long, cut at the duration.
    """
    runs = _detect_runs(series_kwh, start_threshold_kwh, max_gap)
    if not runs or len(runs) < max(min_runs, 1):
        return None
    energy = float(median(sum(r) for r in runs))
    duration = max(1, floor(median(len(r) for r in runs) + 0.5))
    shape = tuple(
        float(median(r[i] for r in runs if len(r) > i)) for i in range(duration)
    )
    return RunProfile(energy, duration, shape, len(runs))
