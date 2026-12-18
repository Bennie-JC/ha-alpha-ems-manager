"""Tri-state evaluation of local grid-loss detection sources.

Pure code: no Home Assistant imports and no entity ids. A missing, unavailable
or stale source is UNKNOWN and never BAD, so a broken sensor or an internet
outage cannot be mistaken for a grid outage.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .const import (
    CONF_OUTAGE_VOLTAGE_THRESHOLD_V,
    DEFAULT_DETECTION_MAX_AGE_S,
    DEFAULT_OUTAGE_WORK_MODES,
    DEFAULTS,
    NUMERIC_UPS_CODE,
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
    reason: str | None = None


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
    """BAD when every phase is fresh and at least one is below threshold.

    GOOD when every phase is fresh and above. Any stale, unavailable or
    non-numeric phase makes the result UNKNOWN, never BAD or GOOD.
    """
    bad: list[str] = []
    zero: list[str] = []
    good = 0
    unknown = 0
    for phase, reading in readings.items():
        number = _number(reading, max_age_s)
        if number is None:
            unknown += 1
        elif number <= 0:
            zero.append(phase)
        elif number < threshold_v:
            bad.append(phase)
        else:
            good += 1
    # A zero is also what a dropped sensor or a lost link reads. It counts as
    # BAD only when every phase is fresh and below the threshold, so one zero
    # phase among others never stands alone.
    if zero and not unknown and not good:
        bad.extend(zero)
    elif zero:
        unknown += len(zero)
    # A phase without a valid fresh reading vetoes BAD: phase voltage may stand
    # alone as the only source, so it must be sure of every phase it reports.
    if bad and not unknown:
        return SourceVerdict(SourceState.BAD, tuple(bad))
    if good and not unknown:
        return SourceVerdict(SourceState.GOOD)
    return SourceVerdict(SourceState.UNKNOWN)


def _mode_key(value: Any) -> str | None:
    """Return the match key of a work-mode value, ``None`` when unusable.

    Text is matched case-insensitively with spaces and hyphens folded to ``_``
    (``UPS Mode`` -> ``ups_mode``); an int or float (not bool) is matched
    by its string form, so ``2`` and ``2.0`` both become ``"2"``.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return str(int(value)) if float(value).is_integer() else str(value)
    if isinstance(value, str) and value.strip():
        text = re.sub(r"[\s-]+", "_", value.strip().lower())
        try:
            number = float(text)
        except ValueError:
            return text
        return _mode_key(number)
    return None


def evaluate_work_mode(
    reading: SourceReading | None,
    outage_values: Iterable[Any] = DEFAULT_OUTAGE_WORK_MODES,
    max_age_s: float | None = DEFAULT_DETECTION_MAX_AGE_S,
    numeric_ups_code_enabled: bool = False,
) -> SourceState:
    """BAD when the work mode is a configured outage/backup value.

    Numeric codes match only the configured list. The numeric UPS code 2 is
    matched as BAD only when ``numeric_ups_code_enabled`` is true.
    """
    if reading is None or not reading.available:
        return SourceState.UNKNOWN
    if max_age_s is not None and (
        reading.age_s is None or reading.age_s < 0 or reading.age_s > max_age_s
    ):
        return SourceState.UNKNOWN
    key = _mode_key(reading.value)
    if key is None:
        return SourceState.UNKNOWN
    bad = {k for k in (_mode_key(v) for v in outage_values) if k is not None}
    if numeric_ups_code_enabled:
        bad.add(NUMERIC_UPS_CODE)
    if key in bad:
        return SourceState.BAD
    if key in ("unknown", "unavailable", "none"):
        return SourceState.UNKNOWN
    return SourceState.GOOD
