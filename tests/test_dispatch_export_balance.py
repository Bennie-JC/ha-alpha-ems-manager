"""Export dispatch follows the LP optimum and the AC-limited energy balance (#4496)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import (
    DISPATCH_EXPORT_CLAMP_ORDER,
    DISPATCH_LIMIT_DYNAMIC_RESERVE,
    DISPATCH_LIMIT_GRID_LIMIT,
    DISPATCH_LIMIT_INVERTER_AC,
    DISPATCH_LIMIT_NONE,
)
from custom_components.alpha_ems_manager.dispatch import (
    ChargeLimits,
    QuarterProgress,
    decide_charge,
    decide_export,
    net_grid_kw,
)

QUARTER = 900.0
HOURS = 0.25


def run(
    *,
    house: float,
    pv: float,
    battery_kwh: float,
    grid_kwh: float = 1.0,
    seconds: float = QUARTER,
    max_discharge: float | None = 10.0,
    reserve_headroom: float | None = None,
    grid_limit: float | None = None,
    ac_max: float | None = 10.0,
):
    return decide_export(
        progress=QuarterProgress(
            seconds_remaining=seconds,
            battery_remaining_kwh=battery_kwh,
            grid_remaining_kwh=grid_kwh,
        ),
        house_load_kw=house,
        pv_kw=pv,
        max_discharge_kw=max_discharge,
        reserve_headroom_kwh=reserve_headroom,
        grid_export_limit_kw=grid_limit,
        inverter_ac_max_kw=ac_max,
        last_applied_kw=None,
    )


def _balance(decision, house, pv, ac_max=10.0):
    net = net_grid_kw(
        house_load_kw=house, pv_kw=pv, battery_kw=decision.applied_kw, ac_max_kw=ac_max
    )
    assert net == pytest.approx(decision.achievable_grid_kw, abs=1e-3)
    return net


def test_clamp_order_names_the_ac_limit() -> None:
    assert DISPATCH_LIMIT_INVERTER_AC == "inverter_ac_limit"
    assert DISPATCH_LIMIT_INVERTER_AC in DISPATCH_EXPORT_CLAMP_ORDER


def test_a_optimum_export_is_followed_not_ten_kw() -> None:
    d = run(house=1.0, pv=0.0, battery_kwh=1.45, grid_kwh=1.2)
    assert d.applied_kw == pytest.approx(5.8, abs=1e-6)
    assert d.limited_by == DISPATCH_LIMIT_NONE
    assert _balance(d, 1.0, 0.0) == pytest.approx(-4.8, abs=1e-3)
    assert -_balance(d, 1.0, 0.0) * HOURS == pytest.approx(1.2, abs=1e-3)


def test_b_optimum_above_ac_limit_is_bounded_by_ac_minus_pv() -> None:
    d = run(house=1.0, pv=3.0, battery_kwh=2.5)
    assert d.applied_kw == pytest.approx(7.0)
    assert d.limited_by == DISPATCH_LIMIT_INVERTER_AC
    assert _balance(d, 1.0, 3.0) == pytest.approx(-9.0, abs=1e-3)


def test_c_house_load_two_kw() -> None:
    d = run(house=2.0, pv=0.0, battery_kwh=2.5)
    assert d.applied_kw == pytest.approx(10.0)
    assert _balance(d, 2.0, 0.0) == pytest.approx(-8.0, abs=1e-3)


def test_d_binding_grid_limit_lowers_dispatch() -> None:
    d = run(house=1.0, pv=0.5, battery_kwh=2.5, grid_limit=3.0)
    assert d.applied_kw == pytest.approx(3.0 + 1.0 - 0.5)
    assert d.limited_by == DISPATCH_LIMIT_GRID_LIMIT
    assert _balance(d, 1.0, 0.5) == pytest.approx(-3.0, abs=1e-3)


def test_f_no_export_limit_measured_value() -> None:
    d = run(house=1.3, pv=0.0, battery_kwh=2.5, grid_limit=None)
    assert d.applied_kw == pytest.approx(10.0)
    assert d.limited_by != DISPATCH_LIMIT_GRID_LIMIT
    assert _balance(d, 1.3, 0.0) == pytest.approx(-8.7, abs=1e-3)


def test_no_export_limit_is_derived_from_pv_capacity_and_feed_in() -> None:
    root = Path(__file__).resolve().parents[1] / "custom_components"
    for path in root.rglob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if re.search(r"pv_capacity_storage", line) and re.search(
                r"max_feed_to_grid", line
            ):
                pytest.fail(f"{path}: {line}")


def test_remaining_grid_energy_never_lowers_power() -> None:
    # grid_remaining (0.2 kWh) is far below what the battery path implies.
    d = run(house=1.0, pv=0.0, battery_kwh=1.45, grid_kwh=0.2)
    assert d.applied_kw == pytest.approx(5.8, abs=1e-6)


def test_finished_export_still_stops() -> None:
    d = run(house=1.0, pv=0.0, battery_kwh=1.45, grid_kwh=0.0)
    assert d.applied_kw == 0.0


def test_reserve_headroom_still_caps() -> None:
    d = run(house=1.0, pv=0.0, battery_kwh=2.5, reserve_headroom=0.5)
    assert d.applied_kw == pytest.approx(2.0)
    assert d.limited_by == DISPATCH_LIMIT_DYNAMIC_RESERVE
    d = run(house=1.0, pv=0.0, battery_kwh=2.5, reserve_headroom=0.0)
    assert d.applied_kw == 0.0


def test_unchanged_where_nothing_binds_golden() -> None:
    """Golden values recorded from the unchanged ``decide_export``."""
    cases = [
        # house, pv, grid_kwh, battery_kwh, seconds, applied, achievable
        (1.0, 0.0, 1.2, 1.45, 900, 5.800000000000001, -4.800000000000001),
        (2.0, 0.5, 0.5, 0.75, 600, 4.5, -3.0),
        (1.3, 0.0, 0.75, 0.9125, 450, 7.300000000000001, -6.000000000000001),
    ]
    for house, pv, grid, bat, secs, applied, achievable in cases:
        d = run(
            house=house,
            pv=pv,
            battery_kwh=bat,
            grid_kwh=grid,
            seconds=secs,
            reserve_headroom=20.0,
        )
        assert d.limited_by == DISPATCH_LIMIT_NONE
        assert d.applied_kw == pytest.approx(applied, abs=1e-9)
        assert d.achievable_grid_kw == pytest.approx(achievable, abs=1e-9)
        assert d.update_reason == "power_written"


def test_charge_quarter_balance() -> None:
    d = decide_charge(
        progress=QuarterProgress(
            seconds_remaining=QUARTER,
            battery_remaining_kwh=1.0,
            grid_remaining_kwh=2.0,
        ),
        house_load_kw=1.0,
        pv_kw=0.5,
        limits=ChargeLimits(),
        last_applied_kw=None,
    )
    charge = -d.applied_kw
    assert charge == pytest.approx(4.0, abs=0.11)
    # grid = battery_charge + house - PV
    assert d.achievable_grid_kw == pytest.approx(charge + 1.0 - 0.5, abs=1e-3)
