"""Suggest an emergency reserve from the outage profile (pure, advisory).

The suggestion feeds the existing ``size_reserve``; it adds no write site and
no safety bypass. The result always lies between the physical floor and the
user cap (the floor wins when the cap is below it).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from math import ceil

from .sizing import size_reserve
from .types import ReserveTargets, RiskAssessment, RiskLevel

MIN_SAMPLES = 3
FULL_CONFIDENCE_SAMPLES = 10
_T0 = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class OutageProfile:
    """Observed outage durations: expected (e.g. P90) hours and sample count."""

    expected_hours: float
    sample_count: int


@dataclass(frozen=True)
class ReserveSuggestion:
    """Suggested reserve, where it came from and how much to trust it."""

    frac: float
    kwh: float
    source: str  # "learned" or "default"
    confidence: float  # 0..1


def suggest_reserve(
    profile: OutageProfile | None,
    vital_load_kw: float,
    targets: ReserveTargets,
    user_cap_frac: float,
    physical_floor_frac: float,
    *,
    capacity_kwh: float,
    discharge_efficiency: float = 1.0,
    min_samples: int = MIN_SAMPLES,
    full_samples: int = FULL_CONFIDENCE_SAMPLES,
) -> ReserveSuggestion:
    """Return the learned reserve, or the configured default on little data."""

    def clamp(value: float) -> float:
        return max(physical_floor_frac, min(value, user_cap_frac))

    def result(frac: float, source: str, confidence: float) -> ReserveSuggestion:
        frac = clamp(frac)
        return ReserveSuggestion(
            frac, frac * max(capacity_kwh, 0.0), source, confidence
        )

    usable = (
        profile is not None
        and profile.sample_count >= max(1, min_samples)
        and profile.expected_hours > 0
        and vital_load_kw > 0
        and capacity_kwh > 0
    )
    if not usable:
        return result(targets.normal, "default", 0.0)

    hours = profile.expected_hours
    steps = ceil(hours) + 1
    starts = [_T0 + timedelta(hours=i) for i in range(steps)]
    assessment = RiskAssessment(
        RiskLevel.ANNOUNCED,
        "learned",
        "learned outage profile",
        _T0,
        _T0 + timedelta(hours=hours),
        None,
        _T0,
    )
    # The suggestion is the load need of the learned outage alone: the level
    # target is a floor of the real reserve (sizing), not of this estimate.
    sized = size_reserve(
        assessment,
        replace(targets, announced=0.0),
        step_starts=starts,
        load_kwh_per_step=[vital_load_kw] * steps,
        capacity_kwh=capacity_kwh,
        physical_floor_frac=physical_floor_frac,
        max_soc_frac=max(user_cap_frac, physical_floor_frac),
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=discharge_efficiency,
    )
    confidence = min(1.0, profile.sample_count / max(1, full_samples))
    return result(sized[0], "learned", confidence)
