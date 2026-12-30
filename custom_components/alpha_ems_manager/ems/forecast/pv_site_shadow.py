"""Per-site PV forecast day parts and a roof-split verdict (pure, shadow only).

Nothing here reads or changes the live forecast series or any planning input.
Only the all-site actual exists, so no per-site ratio is learned here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from .pv import BUCKETS, bucket_of

SPLIT_MIN_DEGREES = 60.0


def _circular_diff(a: float, b: float) -> float:
    diff = abs(a - b) % 360.0
    return min(diff, 360.0 - diff)


def site_split_verdict(azimuths: Sequence[float | None]) -> str:
    """Return ``yes``, ``no`` or ``unknown`` for "the sites are separate roofs"."""
    known = [float(a) for a in azimuths if a is not None]
    if len(known) < 2:
        return "unknown"
    widest = max(_circular_diff(a, b) for a in known for b in known)
    return "yes" if widest >= SPLIT_MIN_DEGREES else "no"


def day_part_kwh(
    intervals: Sequence[float | None], starts: Sequence[datetime]
) -> dict[str, float]:
    """Sum interval kWh per day part; a missing interval adds nothing."""
    totals = dict.fromkeys(BUCKETS, 0.0)
    for value, start in zip(intervals, starts, strict=False):
        if value is not None:
            totals[bucket_of(start)] += float(value)
    return totals


def site_rows_block(
    sites: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return per-site day parts with each site's share of the day-part total.

    Each input mapping holds ``site_id``, ``azimuth``, ``tilt``, ``capacity_kw``
    and ``kwh`` (the :func:`day_part_kwh` result).
    """
    totals = {b: sum(s["kwh"][b] for s in sites) for b in BUCKETS}
    out: list[dict[str, Any]] = []
    for site in sites:
        parts = {
            b: {
                "kwh": round(site["kwh"][b], 3),
                "share": (
                    round(site["kwh"][b] / totals[b], 4) if totals[b] > 0 else None
                ),
            }
            for b in BUCKETS
        }
        out.append(
            {
                "site_id": site["site_id"],
                "azimuth": site["azimuth"],
                "tilt": site["tilt"],
                "capacity_kw": site["capacity_kw"],
                "day_parts": parts,
            }
        )
    return out
