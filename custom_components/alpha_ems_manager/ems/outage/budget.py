"""Usable energy budget above an explicit floor for outage decisions.

Pure arithmetic. The floor is always supplied by the caller and is never
below the inverter cut-off. The solar credit defaults to zero because solar
production in island mode is unconfirmed.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Budget:
    """Usable AC energy for an outage."""

    battery_kwh: float
    solar_credit_kwh: float
    total_kwh: float


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def compute_budget(
    soc_frac: float,
    capacity_kwh: float,
    floor_frac: float,
    discharge_efficiency: float,
    solar_credit_kwh: float = 0.0,
) -> Budget:
    """Return the usable AC energy above ``floor_frac`` plus a solar credit."""
    usable = max(0.0, _clamp01(soc_frac) - _clamp01(floor_frac))
    battery = usable * max(0.0, float(capacity_kwh)) * _clamp01(discharge_efficiency)
    credit = max(0.0, float(solar_credit_kwh))
    return Budget(
        battery_kwh=battery, solar_credit_kwh=credit, total_kwh=battery + credit
    )
