"""Seal gap policy: may a day with a few incomplete quarters still be sealed?

Pure and side-effect free, no Home Assistant imports. Every incomplete quarter
is excluded from the day's benefit and counted as estimated; nothing is filled.
The verdict carries indexes and counts only, never a replacement value.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .const import SEAL_MAX_GAP_QUARTERS

REASON_DATA_COMPLETE = "data_complete"
REASON_GAPS_WITHIN_LIMIT = "gaps_within_limit"
REASON_INTERVALS_MISSING = "intervals_missing"


@dataclass(frozen=True)
class SealGapVerdict:
    """Outcome of :func:`classify_day_gaps`."""

    sealable: bool
    gap_indexes: tuple[int, ...]
    gap_count: int
    coverage_percent: float
    reason: str


def classify_day_gaps(
    measured: Sequence[float | None],
    interval_count: int,
    *,
    max_gaps: int = SEAL_MAX_GAP_QUARTERS,
) -> SealGapVerdict:
    """Classify the incomplete quarters of a day.

    A quarter is a gap when its index is past the end of ``measured`` or its
    value is ``None`` (a partly covered quarter is stored as ``None``).
    ``interval_count`` is the day's own count (92, 96 or 100).
    """
    gaps = tuple(
        i for i in range(interval_count) if i >= len(measured) or measured[i] is None
    )
    gap_count = len(gaps)
    measured_count = interval_count - gap_count
    coverage = (
        round(100.0 * measured_count / interval_count, 1) if interval_count > 0 else 0.0
    )
    if gap_count == 0 and measured_count > 0:
        sealable, reason = True, REASON_DATA_COMPLETE
    elif 0 < gap_count <= max_gaps and measured_count > 0:
        sealable, reason = True, REASON_GAPS_WITHIN_LIMIT
    else:
        sealable, reason = False, REASON_INTERVALS_MISSING
    return SealGapVerdict(sealable, gaps, gap_count, coverage, reason)
