"""Resolve the LP round-trip efficiency: override, learned (with confidence), default.

Lives outside ``ems/insight`` because it reads the accepted range and the
confidence gate from ``const`` (the insight package stays import-pure).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ...const import (
    MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_LEARNED_EFFICIENCY_CONFIDENCE,
)
from ..provenance import SOURCE_DEFAULT_UNCONFIRMED, Sourced
from .battery_learn import (
    REJECTED_AC_OUT_OF_RANGE,
    REJECTED_AT_BOUND,
    ROUND_TRIP_VISIBLE_RANGE,
)

SOURCE_OVERRIDE = "override"
SOURCE_LEARNED = "learned"
SOURCE_DEFAULT = "default"


def _pct(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


@dataclass(frozen=True, slots=True)
class EfficiencyResolution:
    """The round-trip efficiency (percent) the LP uses and where it came from."""

    value_pct: float
    source: str
    confidence: float | None

    def as_sourced(self) -> Sourced:
        """The same resolution as the shared provenance type."""
        source = (
            SOURCE_DEFAULT_UNCONFIRMED if self.source == SOURCE_DEFAULT else self.source
        )
        return Sourced(self.value_pct, source, self.confidence)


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


__all__ = ["REJECTED_AC_OUT_OF_RANGE", "REJECTED_AT_BOUND", "rejected_learned"]


def rejected_estimate(estimate: Any, confidence: Any) -> tuple[float, str] | None:
    """The rejected learned value (percent) and reason of a battery estimate.

    The estimate's own ``rejected_reason`` wins: ``ac_out_of_range`` reports the
    composed round trip, ``at_bound`` the visible raw value. An estimate without
    the field (restored older data) falls back to ``rejected_learned``.
    """
    reason = getattr(estimate, "rejected_reason", None)
    if reason == REJECTED_AC_OUT_OF_RANGE:
        value = _pct(getattr(estimate, "round_trip", None))
        if value is not None:
            return round(value * 100.0, 2), reason
    return rejected_learned(getattr(estimate, "round_trip_raw", None), confidence)


def rejected_learned(raw: Any, confidence: Any) -> tuple[float, str] | None:
    """The learned round trip (percent) the learner rejected, and why.

    A raw solution at or beyond ``ROUND_TRIP_VISIBLE_RANGE`` gets confidence 0 from the
    learner (implausible, not a measurement), so the LP never uses it. Returns
    ``None`` when nothing was rejected.
    """
    value = _pct(raw)
    conf = _pct(confidence)
    if value is None or conf is None or conf >= MIN_LEARNED_EFFICIENCY_CONFIDENCE:
        return None
    if ROUND_TRIP_VISIBLE_RANGE[0] < value < ROUND_TRIP_VISIBLE_RANGE[1]:
        return None
    return round(value * 100.0, 2), REJECTED_AT_BOUND
