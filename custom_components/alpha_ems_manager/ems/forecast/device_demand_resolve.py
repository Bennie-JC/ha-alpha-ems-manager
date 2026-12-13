"""Resolve a device's daily energy: override, learned (with confidence), default."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ...const import (
    DEFAULT_DEVICE_DEMAND_KWH_DAY,
    MAX_DEVICE_DEMAND_KWH_DAY,
    MIN_LEARNED_DEMAND_CONFIDENCE,
)

SOURCE_OVERRIDE = "override"
SOURCE_LEARNED = "learned"
SOURCE_DEFAULT = "default"


@dataclass(frozen=True, slots=True)
class DemandResolution:
    """kWh/day the planner may use, where it came from and the learner's confidence."""

    value: float
    source: str
    confidence: float | None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def resolve_device_demand(
    role: str, override: Any, learned: Any, confidence: Any
) -> DemandResolution:
    """Override wins; else the learned value at enough confidence; else default.

    Override and learned value are clamped to ``0..MAX_DEVICE_DEMAND_KWH_DAY``.
    A missing or non-finite confidence counts as none.
    """
    cap = MAX_DEVICE_DEMAND_KWH_DAY[role]
    conf = _num(confidence)
    set_by_user = _num(override)
    if set_by_user is not None:
        return DemandResolution(max(0.0, min(cap, set_by_user)), SOURCE_OVERRIDE, conf)
    value = _num(learned)
    if value is not None and conf is not None and conf >= MIN_LEARNED_DEMAND_CONFIDENCE:
        return DemandResolution(max(0.0, min(cap, value)), SOURCE_LEARNED, conf)
    return DemandResolution(DEFAULT_DEVICE_DEMAND_KWH_DAY[role], SOURCE_DEFAULT, conf)
