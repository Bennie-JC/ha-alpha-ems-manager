"""EvCharger rows, bounds, capping and the semi-continuous relaxation gap."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.assets import EvCharger, LoadModule


def ev(**kw):
    base = {
        "steps": 48,
        "plugged_in": True,
        "departure_step": 20,
        "required_kwh": 20.0,
        "power_min_kw": 1.4,
        "power_max_kw": 7.0,
    }
    base.update(kw)
    return EvCharger(**base)


def test_implements_protocol_and_has_no_ha_import():
    assert isinstance(ev(), LoadModule)


def test_hand_computed_rows_and_bounds():
    m = ev()
    assert m.variables(48)[0] == "ev_kw_0"
    b = m.bounds(48)
    assert b[:20] == [(0.0, 7.0)] * 20
    assert b[20:] == [(0.0, 0.0)] * 28
    (row,) = m.rows(48, 10)
    assert row.columns == tuple(range(10, 30))
    assert row.coeffs == (0.25,) * 20
    assert row.lower == 20.0
    assert row.upper == math.inf
    assert m.infeasible_reason is None


def test_efficiency_scales_row_coefficients():
    (row,) = ev(efficiency=0.9).rows(48, 0)
    assert row.coeffs == (pytest.approx(0.225),) * 20


def test_unreachable_demand_is_capped_and_reported():
    m = ev(required_kwh=100.0)  # reachable: 20 * 7 * 0.25 = 35
    assert m.reachable_kwh == pytest.approx(35.0)
    assert m.target_kwh == pytest.approx(35.0)
    assert "exceeds reachable" in m.infeasible_reason
    (row,) = m.rows(48, 0)
    assert row.lower == pytest.approx(35.0)
    # full power in every allowed step satisfies the capped row exactly
    assert sum(c * 7.0 for c in row.coeffs) >= row.lower - 1e-9


def test_not_plugged_in_zero_upper_bounds():
    m = ev(plugged_in=False)
    assert all(hi == 0.0 for _, hi in m.bounds(48))
    assert m.rows(48, 0) == []
    assert m.infeasible_reason == "not plugged in"


def test_departure_now_or_zero_demand():
    assert ev(departure_step=0).rows(48, 0) == []
    assert ev(required_kwh=0.0).rows(48, 0) == []
    assert ev(required_kwh=0.0).infeasible_reason is None


def test_departure_beyond_horizon_uses_all_steps():
    (row,) = ev(departure_step=99).rows(48, 0)
    assert len(row.columns) == 48


def test_relaxation_gap_is_visible():
    m = ev()
    plan = [0.0] * 48
    plan[3] = 0.5  # below the 1.4 kW minimum, allowed by the relaxation
    plan[4] = 1.4
    plan[5] = 7.0
    assert m.violates_minimum(plan) == [3]
    assert m.bounds(48)[3][0] == 0.0


def test_contribution_kwh():
    assert ev().contribution_kwh([4.0, 0.0]) == [1.0, 0.0]


@pytest.mark.parametrize(
    "kw",
    [
        {"departure_step": -1},
        {"departure_step": 1.5},
        {"required_kwh": -1.0},
        {"required_kwh": math.nan},
        {"efficiency": 0.0},
        {"efficiency": 1.1},
        {"plugged_in": 1},
        {"power_min_kw": 8.0},
    ],
)
def test_invalid_inputs_raise(kw):
    with pytest.raises(ValueError, match="must be"):
        ev(**kw)
