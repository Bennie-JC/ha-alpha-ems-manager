"""Pure detection of a frozen car SoC and an estimate from session energy.

No Home Assistant imports, no services, nothing raises. SoC is in percent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from . import const as c
from .learn import model_kwh_per_pct


@dataclass(frozen=True)
class SocEstimate:
    """SoC (percent) with where it came from and why."""

    soc_pct: float | None
    source: str
    reason: str


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def estimate_frozen_soc(
    *,
    soc_pct: Any,
    soc_changed_at: datetime | None,
    running_since: datetime | None,
    now: datetime | None,
    session_kwh: Any,
    battery_kwh: Any,
    efficiency: Any,
    kwh_per_pct: Any = None,
) -> SocEstimate:
    """Return the measured SoC, or an estimate when the car SoC is frozen."""
    soc = _num(soc_pct)
    if soc is None:
        return SocEstimate(None, c.SOC_SOURCE_MEASURED, c.SOC_ESTIMATE_NOT_FROZEN)

    def measured(reason: str) -> SocEstimate:
        return SocEstimate(soc, c.SOC_SOURCE_MEASURED, reason)

    if running_since is None:
        return measured(c.SOC_ESTIMATE_NO_SESSION)
    try:
        if soc_changed_at is None or soc_changed_at >= running_since:
            # Unknown change time cannot prove a frozen value.
            return measured(
                c.SOC_ESTIMATE_CHANGED_IN_SESSION
                if soc_changed_at is not None
                else c.SOC_ESTIMATE_NOT_FROZEN
            )
        minutes = (now - running_since).total_seconds() / 60.0
    except (TypeError, ValueError, OverflowError):
        return measured(c.SOC_ESTIMATE_NOT_FROZEN)
    if not minutes >= c.FROZEN_MIN_AFTER_START_MIN:
        return measured(c.SOC_ESTIMATE_NOT_FROZEN)
    kwh = _num(session_kwh)
    if kwh is None or kwh < c.MIN_SESSION_KWH:
        return measured(c.SOC_ESTIMATE_NO_ENERGY)
    per_pct = _num(kwh_per_pct)
    if per_pct is None or per_pct <= 0.0:
        per_pct = model_kwh_per_pct(battery_kwh, efficiency)
    if per_pct is None or per_pct <= 0.0:
        return SocEstimate(None, c.SOC_SOURCE_MEASURED, c.SOC_ESTIMATE_NO_BATTERY)
    estimate = min(100.0, max(soc, soc + kwh / per_pct))
    return SocEstimate(estimate, c.SOC_SOURCE_ESTIMATED, c.SOC_ESTIMATE_OK)
