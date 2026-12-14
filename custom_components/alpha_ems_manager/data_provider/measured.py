"""Measured household load today, read from the day store only.

A measured value never depends on the plan: nothing here imports the plan, the
runner or the plan view. The numbers come from ``household_load_today``.
"""

from __future__ import annotations

from typing import Any

from ..sensor_provider import household_load_today
from .reasons import REASON_NO_FLOWS_YET
from .types import Kind, Reading, reading

SOURCE = "day_store"
PERIOD = "today"
UNIT = "kWh"


def _one(quantity: str, value: float | None) -> Reading:
    clamped = None if value is None else max(0.0, value)
    return reading(
        quantity,
        Kind.MEASURED,
        clamped,
        UNIT,
        period=PERIOD,
        source=SOURCE,
        reason=REASON_NO_FLOWS_YET if clamped is None else None,
    )


def measured_load_today(coordinator: Any) -> dict[str, Reading]:
    """Return the readings ``total`` (EV included), ``base`` and ``ev`` of today."""
    load = household_load_today(coordinator)
    return {
        "total": _one("household_load_total", load.total_kwh),
        "base": _one("household_load_base", load.base_kwh),
        "ev": _one("household_load_ev", load.ev_kwh),
    }
