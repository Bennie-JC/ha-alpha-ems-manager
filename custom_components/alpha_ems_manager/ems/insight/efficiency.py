"""Round-trip efficiency consistency: configured versus learned versus used (pure)."""

from __future__ import annotations

import math
from typing import Any


def _pct(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def efficiency_consistency(
    configured_pct: Any, learned: Any, effective_pct: Any
) -> dict[str, float | None]:
    """Percentages of the configured, learned (fraction in) and effective value.

    ``gap_pct`` is learned minus configured, None while nothing is learned.
    """
    configured = _pct(configured_pct)
    learned_frac = _pct(learned)
    learned_pct = None if learned_frac is None else round(learned_frac * 100.0, 2)
    gap = (
        None
        if learned_pct is None or configured is None
        else round(learned_pct - configured, 2)
    )
    effective = _pct(effective_pct)
    return {
        "configured_pct": configured,
        "learned_pct": learned_pct,
        "effective_pct": None if effective is None else round(effective, 2),
        "gap_pct": gap,
    }
