"""Usable energy budget above an explicit floor for outage decisions.

Pure arithmetic. The floor is always supplied by the caller and is never
below the inverter cut-off. The solar credit defaults to zero because solar
production in island mode is unconfirmed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .ups import UpsTelemetry


@dataclass(frozen=True)
class Budget:
    """Usable AC energy for an outage."""

    battery_kwh: float
    solar_credit_kwh: float
    total_kwh: float
    # Load term: total household load, the essential network part of it (never
    # shed) and what remains sheddable. ``None`` when the input is unknown.
    load_w: float | None = None
    network_load_w: float | None = None
    sheddable_load_w: float | None = None
    # UPS autonomy in seconds, reported separately from the energy budget.
    ups_autonomy_s: float | None = None
    # True when UPS telemetry was not supplied or carries no usable network
    # load; autonomy is then also ``None``.
    ups_unknown: bool = True


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def _finite_nonneg(value: float | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    out = float(value)
    return out if math.isfinite(out) and out >= 0.0 else None


def compute_budget(
    soc_frac: float,
    capacity_kwh: float,
    floor_frac: float,
    discharge_efficiency: float,
    solar_credit_kwh: float = 0.0,
    load_w: float | None = None,
    ups: UpsTelemetry | None = None,
) -> Budget:
    """Return the usable AC energy above ``floor_frac`` plus a solar credit.

    ``load_w`` is the total load. The essential network load from ``ups`` is
    part of it and is subtracted to get the sheddable load, so it is never
    shed. Unknown UPS data leaves the load term unchanged and sets
    ``ups_unknown``. The energy totals never depend on ``ups``.
    """
    usable = max(0.0, _clamp01(soc_frac) - _clamp01(floor_frac))
    battery = usable * max(0.0, float(capacity_kwh)) * _clamp01(discharge_efficiency)
    credit = max(0.0, float(solar_credit_kwh))
    total = _finite_nonneg(load_w)
    network = _finite_nonneg(ups.network_power_w) if ups is not None else None
    autonomy = _finite_nonneg(ups.runtime_s) if ups is not None else None
    if network is None:
        # Partially known UPS data counts as unknown: the budget stays equal
        # to the one built without ``ups``.
        autonomy = None
    if network is not None and total is not None:
        # Never report less total load than the essential part it contains.
        total = max(total, network)
    sheddable = None if total is None else total - (network or 0.0)
    return Budget(
        battery_kwh=battery,
        solar_credit_kwh=credit,
        total_kwh=battery + credit,
        load_w=total,
        network_load_w=network,
        sheddable_load_w=sheddable,
        ups_autonomy_s=autonomy,
        ups_unknown=network is None,
    )
