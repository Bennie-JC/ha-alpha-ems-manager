"""Effective boiler comfort temperature: derived default and validation.

Pure helper; no consumer reads ``boiler_comfort_c`` yet (shadow). With the
option absent the comfort value is the midpoint of the configured minimum and
maximum, a pure function of those two numbers, so an install without the
option behaves as before.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final, NamedTuple

from ...const import (
    CONF_BOILER_COMFORT_C,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    DEFAULT_BOILER_T_MAX_C,
    DEFAULT_BOILER_T_MIN_C,
)

ERR_NOT_NUMERIC: Final = "not_numeric"
ERR_MIN_ABOVE_MAX: Final = "min_above_max"
ERR_COMFORT_BELOW_MIN: Final = "comfort_below_min"
ERR_COMFORT_ABOVE_MAX: Final = "comfort_above_max"


class BoilerComfort(NamedTuple):
    """Resolved comfort value (always inside [min, max]) and an error code."""

    comfort_c: float
    min_c: float
    max_c: float
    error: str | None


def derive_comfort_c(min_c: float, max_c: float) -> float:
    """Derived default: the midpoint of the band."""
    return (min_c + max_c) / 2.0


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def resolve_boiler_comfort(options: Mapping[str, Any]) -> BoilerComfort:
    """Resolve the effective comfort value and validate min <= comfort <= max.

    A missing or None min, max or comfort falls back to the default or the
    derived value. A non-numeric value or a violated order sets ``error``;
    ``comfort_c`` is still clamped into [min, max] (min wins when min > max).
    """
    error: str | None = None
    bounds: list[float] = []
    for key, default in (
        (CONF_BOILER_T_MIN_C, DEFAULT_BOILER_T_MIN_C),
        (CONF_BOILER_T_MAX_C, DEFAULT_BOILER_T_MAX_C),
    ):
        raw = options.get(key)
        number = float(default) if raw is None else _number(raw)
        if number is None:
            error, number = ERR_NOT_NUMERIC, float(default)
        bounds.append(number)
    min_c, max_c = bounds
    if error is None and min_c > max_c:
        error = ERR_MIN_ABOVE_MAX
    hi = max(min_c, max_c)
    raw = options.get(CONF_BOILER_COMFORT_C)
    if raw is None:
        comfort = derive_comfort_c(min_c, hi)
    else:
        parsed = _number(raw)
        if parsed is None:
            error = error or ERR_NOT_NUMERIC
            comfort = derive_comfort_c(min_c, hi)
        else:
            comfort = parsed
            if error is None and comfort < min_c:
                error = ERR_COMFORT_BELOW_MIN
            elif error is None and comfort > max_c:
                error = ERR_COMFORT_ABOVE_MAX
    return BoilerComfort(min(max(comfort, min_c), hi), min_c, max_c, error)
