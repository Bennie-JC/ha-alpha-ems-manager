"""Round-trip efficiency consistency: configured versus learned versus used (pure)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ...const import (
    MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_LEARNED_EFFICIENCY_CONFIDENCE,
)

SOURCE_OVERRIDE = "override"
SOURCE_LEARNED = "learned"
SOURCE_DEFAULT = "default"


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


@dataclass(frozen=True, slots=True)
class EfficiencyResolution:
    """The round-trip efficiency (percent) the LP uses and where it came from."""

    value_pct: float
    source: str
    confidence: float | None


def _clamp_pct(value: float) -> float:
    return max(
        MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
        min(MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT, value),
    )


def resolve_efficiency(
    configured_pct: float,
    override_pct: Any,
    learned: Any,
    confidence: Any,
) -> EfficiencyResolution:
    """Pick the LP round-trip efficiency: override, else learned, else configured.

    ``override_pct`` and ``configured_pct`` are percent; ``learned`` is the
    learner's fraction. The override wins; the learned value counts only at
    ``confidence >= MIN_LEARNED_EFFICIENCY_CONFIDENCE`` (a missing or non-finite
    confidence counts as none). Override and learned value are clamped to the
    accepted efficiency range; the configured value is returned as given.
    """
    conf = _pct(confidence)
    override = _pct(override_pct)
    if override is not None:
        return EfficiencyResolution(_clamp_pct(override), SOURCE_OVERRIDE, conf)
    learned_frac = _pct(learned)
    if (
        learned_frac is not None
        and conf is not None
        and conf >= MIN_LEARNED_EFFICIENCY_CONFIDENCE
    ):
        return EfficiencyResolution(
            _clamp_pct(learned_frac * 100.0), SOURCE_LEARNED, conf
        )
    return EfficiencyResolution(configured_pct, SOURCE_DEFAULT, conf)
