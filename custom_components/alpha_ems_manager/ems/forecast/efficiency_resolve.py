"""Resolve the LP round-trip efficiency: override, learned (with confidence), default.

Lives outside ``ems/insight`` because it reads the accepted range and the
confidence gate from ``const`` (the insight package stays import-pure).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from ...const import (
    LAST_TRUSTED_MAX_AGE_DAYS,
    MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    MIN_LEARNED_EFFICIENCY_CONFIDENCE,
    MIN_TRUSTED_WINDOWS,
)
from ..provenance import SOURCE_DEFAULT_UNCONFIRMED, Sourced
from .battery_learn import (
    REJECTED_AC_OUT_OF_RANGE,
    REJECTED_AT_BOUND,
    ROUND_TRIP_AC_RANGE,
    ROUND_TRIP_VISIBLE_RANGE,
)

SOURCE_OVERRIDE = "override"
SOURCE_LEARNED = "learned"
SOURCE_LAST_TRUSTED = "last_trusted"
SOURCE_DEFAULT = "default"

NOT_USED_NO_LEARNED = "no_learned_value"
NOT_USED_LOW_CONFIDENCE = "low_confidence"
NOT_USED_INSUFFICIENT_EVIDENCE = "insufficient_evidence"
NOT_USED_OUT_OF_RANGE = "out_of_range"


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
    #: Days since a ``last_trusted`` value was proven (only with that source).
    age_days: int | None = None
    #: Why the learned value was not applied (``None`` when it was or an override won).
    not_used_reason: str | None = None

    def as_sourced(self) -> Sourced:
        """The same resolution as the shared provenance type."""
        # A last-trusted value was learned and proven once: provenance "learned".
        source = {
            SOURCE_DEFAULT: SOURCE_DEFAULT_UNCONFIRMED,
            SOURCE_LAST_TRUSTED: SOURCE_LEARNED,
        }.get(self.source, self.source)
        return Sourced(self.value_pct, source, self.confidence)


def _clamp_pct(value: float) -> float:
    return max(
        MIN_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
        min(MAX_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT, value),
    )


@dataclass(frozen=True, slots=True)
class LastTrusted:
    """A proven round-trip efficiency (percent), its confidence and the day."""

    value_pct: float
    confidence: float | None
    day: date


def _last_trusted_usable(
    last_trusted: LastTrusted | None, today: date | None
) -> tuple[LastTrusted, int] | None:
    """The last-trusted value with its age, when in range and not expired."""
    if last_trusted is None or today is None:
        return None
    value = _pct(last_trusted.value_pct)
    if value is None:
        return None
    lo, hi = ROUND_TRIP_AC_RANGE
    if not lo * 100.0 < value < hi * 100.0:
        return None
    age = (today - last_trusted.day).days
    if age < 0 or age > LAST_TRUSTED_MAX_AGE_DAYS:
        return None
    return last_trusted, age


def last_trusted_from_mapping(raw: Any) -> LastTrusted | None:
    """Parse a stored ``last_trusted`` dict; ``None`` when absent or malformed."""
    if not isinstance(raw, Mapping):
        return None
    value = _pct(raw.get("value_pct"))
    try:
        day = date.fromisoformat(str(raw.get("day")))
    except ValueError:
        return None
    if value is None:
        return None
    return LastTrusted(value, _pct(raw.get("confidence")), day)


def next_last_trusted(
    estimate: Any, previous: Any, today: date
) -> dict[str, Any] | None:
    """The ``last_trusted`` dict to store with a new battery estimate.

    A result is trusted with ``confidence >= MIN_LEARNED_EFFICIENCY_CONFIDENCE``,
    inside ``ROUND_TRIP_AC_RANGE`` and (for a windowed result) at least
    ``MIN_TRUSTED_WINDOWS`` valid windows: it replaces the stored value. Any other
    result keeps ``previous`` untouched (a rejected run never clears it).
    """
    value = _pct(getattr(estimate, "round_trip", None))
    conf_map = getattr(estimate, "confidence", None)
    conf = _pct(conf_map.get("round_trip")) if isinstance(conf_map, Mapping) else None
    windows = getattr(
        estimate, "windows_valid", getattr(estimate, "windows_used", None)
    )
    if (
        value is not None
        and conf is not None
        and conf >= MIN_LEARNED_EFFICIENCY_CONFIDENCE
        and ROUND_TRIP_AC_RANGE[0] < value < ROUND_TRIP_AC_RANGE[1]
        and (windows is None or windows >= MIN_TRUSTED_WINDOWS)
    ):
        return {
            "value_pct": round(value * 100.0, 4),
            "confidence": conf,
            "day": today.isoformat(),
        }
    return dict(previous) if isinstance(previous, Mapping) else None


def resolve_efficiency(
    configured_pct: float,
    override_pct: Any,
    learned: Any,
    confidence: Any,
    *,
    windows_valid: int | None = None,
    last_trusted: LastTrusted | None = None,
    today: date | None = None,
) -> EfficiencyResolution:
    """Pick the LP round-trip efficiency: override, learned, last trusted, configured.

    The configured value is the anchor. A learned value replaces it only when it
    is proven: ``confidence >= MIN_LEARNED_EFFICIENCY_CONFIDENCE``, at least
    ``MIN_TRUSTED_WINDOWS`` valid windows (``windows_valid``; ``None`` counts as
    none) and inside ``ROUND_TRIP_AC_RANGE``. Otherwise a ``last_trusted`` value
    that is inside the range and at most ``LAST_TRUSTED_MAX_AGE_DAYS`` old (needs
    ``today``) applies, and only after that the configured value.
    ``not_used_reason`` names why the learned value was not applied.

    ``override_pct`` and ``configured_pct`` are percent; ``learned`` is the
    learner's fraction. The override wins and is clamped to the accepted
    efficiency range; the configured value is returned as given.
    """
    conf = _pct(confidence)
    override = _pct(override_pct)
    if override is not None:
        return EfficiencyResolution(_clamp_pct(override), SOURCE_OVERRIDE, conf)
    learned_frac = _pct(learned)
    reason: str | None
    if learned_frac is None:
        reason = NOT_USED_NO_LEARNED
    elif conf is None or conf < MIN_LEARNED_EFFICIENCY_CONFIDENCE:
        reason = NOT_USED_LOW_CONFIDENCE
    elif windows_valid is None or windows_valid < MIN_TRUSTED_WINDOWS:
        reason = NOT_USED_INSUFFICIENT_EVIDENCE
    elif not ROUND_TRIP_AC_RANGE[0] < learned_frac < ROUND_TRIP_AC_RANGE[1]:
        reason = NOT_USED_OUT_OF_RANGE
    else:
        return EfficiencyResolution(learned_frac * 100.0, SOURCE_LEARNED, conf)
    usable = _last_trusted_usable(last_trusted, today)
    if usable is not None:
        trusted, age = usable
        return EfficiencyResolution(
            float(trusted.value_pct),
            SOURCE_LAST_TRUSTED,
            _pct(trusted.confidence),
            age,
            reason,
        )
    return EfficiencyResolution(configured_pct, SOURCE_DEFAULT, conf, None, reason)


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
