"""Plausibility and staleness check for EV sensor readings (pure)."""

from __future__ import annotations

import math
from datetime import datetime

from .const import (
    DEFAULT_MAX_POWER_KW,
    DEFAULT_MAX_READING_AGE_S,
    ENERGY_DROP_TOLERANCE_KWH,
    HEALTH_IMPLAUSIBLE,
    HEALTH_OK,
    HEALTH_STALE,
    HEALTH_UNAVAILABLE,
)

KINDS = ("soc", "power", "energy", "bool")
_MISSING = {"", "unknown", "unavailable", "none"}
_BOOL_WORDS = {"on", "off", "true", "false", "1", "0", "yes", "no"}


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def assess_reading(
    value: object,
    last_changed: datetime | None,
    now: datetime,
    *,
    kind: str,
    max_age_s: float = DEFAULT_MAX_READING_AGE_S,
    max_power: float = DEFAULT_MAX_POWER_KW,
    previous: float | None = None,
) -> str:
    """Return ``ok``, ``stale``, ``implausible`` or ``unavailable``.

    ``max_age_s`` defaults to 30 minutes so slow cloud chargers are not flagged;
    pass ``0`` or less to disable the age check. ``last_changed``
    None skips the age check. ``previous`` is the last accepted energy counter
    value (same unit), used for the monotonic check. Never raises.
    """
    try:
        if value is None or (
            isinstance(value, str) and value.strip().lower() in _MISSING
        ):
            return HEALTH_UNAVAILABLE
        if kind == "bool":
            if isinstance(value, bool):
                pass
            elif not isinstance(value, str) or value.strip().lower() not in _BOOL_WORDS:
                return HEALTH_IMPLAUSIBLE
        elif kind in ("soc", "power", "energy"):
            num = _number(value)
            if num is None:
                return HEALTH_IMPLAUSIBLE
            if kind == "soc" and not 0.0 <= num <= 100.0:
                return HEALTH_IMPLAUSIBLE
            if kind == "power" and not 0.0 <= num <= max_power:
                return HEALTH_IMPLAUSIBLE
            if kind == "energy":
                if num < 0.0:
                    return HEALTH_IMPLAUSIBLE
                prev = _number(previous)
                if prev is not None and num < prev - ENERGY_DROP_TOLERANCE_KWH:
                    return HEALTH_IMPLAUSIBLE
        else:
            return HEALTH_IMPLAUSIBLE
        if (
            last_changed is not None
            and max_age_s > 0
            and (now - last_changed).total_seconds() > max_age_s
        ):
            return HEALTH_STALE
        return HEALTH_OK
    except Exception:
        return HEALTH_IMPLAUSIBLE
