"""Tri-state evaluation of local grid-loss detection sources.

Pure code: no Home Assistant imports and no entity ids. A missing, unavailable
or stale source is UNKNOWN and never BAD, so a broken sensor or an internet
outage cannot be mistaken for a grid outage.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .const import (
    CONF_OUTAGE_VOLTAGE_THRESHOLD_V,
    DEFAULT_DETECTION_MAX_AGE_S,
    DEFAULT_OUTAGE_WORK_MODES,
    DEFAULTS,
)

DEFAULT_THRESHOLD_V: float = float(DEFAULTS[CONF_OUTAGE_VOLTAGE_THRESHOLD_V])


class SourceState(StrEnum):
    """Verdict of one detection source."""

    GOOD = "good"
    BAD = "bad"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class SourceReading:
    """One raw reading of a local source."""

    value: Any = None
    age_s: float | None = None
    available: bool = True


@dataclass(frozen=True)
class SourceVerdict:
    """State of a source plus the keys (e.g. phases) that are BAD."""

    state: SourceState
    bad_phases: tuple[str, ...] = field(default_factory=tuple)


def _number(reading: SourceReading | None, max_age_s: float | None) -> float | None:
    """Return a usable fresh number, else None."""
    if reading is None or not reading.available:
        return None
    if max_age_s is not None and (
        reading.age_s is None or reading.age_s < 0 or reading.age_s > max_age_s
    ):
        return None
    value = reading.value
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def evaluate_phase_voltages(
    readings: Mapping[str, SourceReading],
    threshold_v: float = DEFAULT_THRESHOLD_V,
    max_age_s: float = DEFAULT_DETECTION_MAX_AGE_S,
) -> SourceVerdict:
    """BAD when any fresh phase is below threshold, GOOD when all are above.

    Stale or unavailable phases are ignored for BAD; if no phase is fresh the
    result is UNKNOWN. A mix of good and unknown phases is UNKNOWN, since not
    every phase is confirmed.
    """
    bad: list[str] = []
    good = 0
    unknown = 0
    for phase, reading in readings.items():
        number = _number(reading, max_age_s)
        if number is None:
            unknown += 1
        elif number < threshold_v:
            bad.append(phase)
        else:
            good += 1
    if bad:
        return SourceVerdict(SourceState.BAD, tuple(bad))
    if good and not unknown:
        return SourceVerdict(SourceState.GOOD)
    return SourceVerdict(SourceState.UNKNOWN)


def evaluate_work_mode(
    reading: SourceReading | None,
    outage_values: Iterable[str] = DEFAULT_OUTAGE_WORK_MODES,
    max_age_s: float | None = DEFAULT_DETECTION_MAX_AGE_S,
) -> SourceState:
    """BAD when the work mode is a configured outage/backup value."""
    if reading is None or not reading.available:
        return SourceState.UNKNOWN
    if max_age_s is not None and (
        reading.age_s is None or reading.age_s < 0 or reading.age_s > max_age_s
    ):
        return SourceState.UNKNOWN
    value = reading.value
    if not isinstance(value, str) or not value.strip():
        return SourceState.UNKNOWN
    if value.strip().lower() in {str(v).strip().lower() for v in outage_values}:
        return SourceState.BAD
    if value.strip().lower() in ("unknown", "unavailable", "none"):
        return SourceState.UNKNOWN
    return SourceState.GOOD


def evaluate_ups_bypass(
    reading: SourceReading | None,
    threshold_v: float = DEFAULT_THRESHOLD_V,
    max_age_s: float = DEFAULT_DETECTION_MAX_AGE_S,
) -> SourceState:
    """BAD when the UPS input/bypass voltage is below threshold."""
    number = _number(reading, max_age_s)
    if number is None:
        return SourceState.UNKNOWN
    return SourceState.BAD if number < threshold_v else SourceState.GOOD
