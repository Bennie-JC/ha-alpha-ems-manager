"""Tests for the outage usable energy budget."""

from __future__ import annotations

import dataclasses
import inspect

import pytest

from custom_components.alpha_ems_manager.ems.outage.budget import (
    Budget,
    compute_budget,
)


def test_worked_example():
    b = compute_budget(1.0, 20.0, 0.15, 0.94)
    assert b.total_kwh == pytest.approx(15.98)
    assert b.battery_kwh == pytest.approx(15.98)
    assert b.solar_credit_kwh == 0.0


@pytest.mark.parametrize("soc", [0.15, 0.10, 0.0])
def test_at_or_below_floor_is_zero(soc):
    assert compute_budget(soc, 20.0, 0.15, 0.94).total_kwh == 0.0


def test_below_floor_still_gets_credit():
    assert compute_budget(0.1, 20.0, 0.15, 0.94, 2.5).total_kwh == 2.5


def test_scales_with_capacity_and_efficiency():
    base = compute_budget(1.0, 10.0, 0.0, 1.0).total_kwh
    assert compute_budget(1.0, 20.0, 0.0, 1.0).total_kwh == pytest.approx(2 * base)
    assert compute_budget(1.0, 10.0, 0.0, 0.5).total_kwh == pytest.approx(base / 2)


def test_negative_credit_ignored_and_fractions_clamped():
    assert compute_budget(1.0, 10.0, 0.0, 1.0, -3.0).total_kwh == 10.0
    assert compute_budget(2.0, 10.0, -1.0, 2.0).total_kwh == 10.0


def test_floor_has_no_default():
    p = inspect.signature(compute_budget).parameters["floor_frac"]
    assert p.default is inspect.Parameter.empty


def test_budget_is_frozen():
    b = compute_budget(1.0, 20.0, 0.15, 0.94)
    assert isinstance(b, Budget)
    with pytest.raises(dataclasses.FrozenInstanceError):
        b.total_kwh = 1.0


def test_network_load_is_in_load_term_and_never_sheddable():
    from custom_components.alpha_ems_manager.ems.outage.ups import UpsTelemetry

    ups = UpsTelemetry(runtime_s=1800.0, network_power_w=60.0)
    b = compute_budget(1.0, 20.0, 0.15, 0.94, load_w=500.0, ups=ups)
    assert b.load_w == 500.0
    assert b.network_load_w == 60.0
    assert b.sheddable_load_w == 440.0
    assert b.ups_autonomy_s == 1800.0
    assert b.ups_unknown is False
    assert b.total_kwh == pytest.approx(15.98)


def test_network_load_above_total_is_not_sheddable():
    from custom_components.alpha_ems_manager.ems.outage.ups import UpsTelemetry

    b = compute_budget(
        1.0, 20.0, 0.15, 0.94, load_w=40.0, ups=UpsTelemetry(network_power_w=60.0)
    )
    assert b.sheddable_load_w == 0.0
    assert b.load_w == 60.0


@pytest.mark.parametrize("ups_arg", ["none", "empty", "nan", "runtime_only"])
def test_unknown_telemetry_leaves_budget_unchanged_and_flags(ups_arg):
    from custom_components.alpha_ems_manager.ems.outage.ups import UpsTelemetry

    ups = {
        "none": None,
        "empty": UpsTelemetry(),
        "nan": UpsTelemetry(network_power_w=float("nan")),
        "runtime_only": UpsTelemetry(runtime_s=1800.0, charge_pct=90.0),
    }[ups_arg]
    base = compute_budget(0.8, 20.0, 0.15, 0.94, 1.0, load_w=500.0)
    b = compute_budget(0.8, 20.0, 0.15, 0.94, 1.0, load_w=500.0, ups=ups)
    assert b == base
    assert b.ups_unknown is True
    assert b.network_load_w is None
    assert b.ups_autonomy_s is None
    assert b.sheddable_load_w == 500.0
    assert b.total_kwh == compute_budget(0.8, 20.0, 0.15, 0.94, 1.0).total_kwh
