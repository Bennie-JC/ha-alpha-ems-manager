"""Decision context for the outage mode choice.

Pure code: no Home Assistant imports. Combines the typed readings of the
configured context inputs (``inputs.read_inputs``) with the clock, the solar
forecast and an announced end time into one frozen, hashable snapshot.

Missing data is conservative: unknown presence counts as present, an unknown
outdoor temperature means frost risk in November-March, and an unknown load
stays ``None`` so the caller falls back to the mode's default load.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from .detection import SourceReading

# Keys of the context readings in the entity map / readings mapping.
CONTEXT_PRESENCE: Final = "outage_context_presence"
CONTEXT_INDOOR_TEMP: Final = "outage_context_indoor_temp"
CONTEXT_OUTDOOR_TEMP: Final = "outage_context_outdoor_temp"
CONTEXT_LOAD: Final = "outage_context_load"

NIGHT_START_HOUR: Final = 22
NIGHT_END_HOUR: Final = 6
FROST_TEMP_C: Final = 2.0
FROST_SEASON_MONTHS: Final = frozenset({11, 12, 1, 2, 3})

_PRESENT_STATES: Final = frozenset({"on", "home", "true", "1", "present"})
_ABSENT_STATES: Final = frozenset({"off", "not_home", "away", "false", "0", "absent"})


@dataclass(frozen=True)
class DecisionContext:
    """Live conditions for the mode choice (scalars or None only)."""

    now: datetime
    is_night: bool
    presence: bool | None
    indoor_temp_c: float | None
    outdoor_temp_c: float | None
    frost_risk: bool
    measured_load_kw: float | None
    solar_forecast_kwh: float | None
    announced_end: datetime | None


def _number(reading: SourceReading | None) -> float | None:
    if reading is None or not reading.available:
        return None
    value = reading.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return value


def _presence(reading: SourceReading | None) -> bool:
    """Unknown presence is treated as present (the conservative side)."""
    if reading is None or not reading.available:
        return True
    value = reading.value
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _ABSENT_STATES:
            return False
        if text in _PRESENT_STATES:
            return True
    return True


def build_context(
    readings: Mapping[str, SourceReading],
    now: datetime,
    announced_end: datetime | None = None,
    solar_forecast_kwh: float | None = None,
) -> DecisionContext:
    """Build the decision context from readings, the clock and forecasts."""
    outdoor = _number(readings.get(CONTEXT_OUTDOOR_TEMP))
    if outdoor is None:
        frost_risk = now.month in FROST_SEASON_MONTHS
    else:
        frost_risk = outdoor <= FROST_TEMP_C
    load = _number(readings.get(CONTEXT_LOAD))
    if load is not None and load < 0:
        load = None
    return DecisionContext(
        now=now,
        is_night=now.hour >= NIGHT_START_HOUR or now.hour < NIGHT_END_HOUR,
        presence=_presence(readings.get(CONTEXT_PRESENCE)),
        indoor_temp_c=_number(readings.get(CONTEXT_INDOOR_TEMP)),
        outdoor_temp_c=outdoor,
        frost_risk=frost_risk,
        measured_load_kw=load,
        solar_forecast_kwh=solar_forecast_kwh,
        announced_end=announced_end,
    )
