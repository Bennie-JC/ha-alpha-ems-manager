"""The bridge and ``battery.build_limits`` split the efficiency identically.

The LP reads the configured round-trip efficiency through ``ems_bridge._battery``;
the legacy plan reads it through ``battery.build_limits`` (called by
``plan.build_plan``). Both split it with ``sqrt(percent / 100)``. This pins that
the charge and discharge legs of the two paths are bit-for-bit equal.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.battery import build_limits
from custom_components.alpha_ems_manager.plan import build_plan

NOW = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
PERCENTS = [88.82, 90.0, 85.0, 95.5, 75.0]


def _bridge_legs(percent: float) -> tuple[float, float]:
    snap = b.BridgeSnapshot(
        now=NOW,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=percent,
    )
    spec = b._battery(snap)
    assert spec is not None
    (band,) = spec.bands
    return band.eta_charge, band.eta_discharge


def _limits_legs(percent: float) -> tuple[float, float]:
    limits, reason = build_limits(
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=percent,
    )
    assert limits is not None, reason
    return limits.charge_efficiency, limits.discharge_efficiency


@pytest.mark.parametrize("percent", PERCENTS)
def test_bridge_and_build_limits_legs_are_identical(percent: float) -> None:
    bridge = _bridge_legs(percent)
    limits = _limits_legs(percent)
    assert bridge == limits  # exact equality: same rounding, no tolerance
    assert bridge[0] == bridge[1] == math.sqrt(percent / 100.0)


@pytest.mark.parametrize("percent", PERCENTS)
def test_build_plan_uses_the_same_legs_as_build_limits(percent: float) -> None:
    """``build_plan`` is the production caller of ``build_limits``."""
    plan = build_plan(
        soc_percent=50.0,
        capacity_kwh=10.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        round_trip_efficiency_percent=percent,
        configured_min_soc_percent=10.0,
        today_forecast=None,
        tomorrow_forecast=None,
        elapsed_intervals=0,
        today=NOW.date(),
    )
    assert plan.state is not None
    legs = (
        plan.state.limits.charge_efficiency,
        plan.state.limits.discharge_efficiency,
    )
    assert legs == _bridge_legs(percent)
