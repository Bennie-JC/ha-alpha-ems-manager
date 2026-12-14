"""EV soft target: hard minimum plus a priced shortfall column in the LP."""

from __future__ import annotations

import math

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets import EvCharger
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

N = 8
DT = 0.25
INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)


def ev(**kw) -> EvCharger:
    base = {
        "steps": N,
        "plugged_in": True,
        "departure_step": N,
        "required_kwh": 0.0,
        "power_min_kw": 0.0,
        "power_max_kw": 4.0,  # 1 kWh per step, 8 kWh reachable
        "soft_target_kwh": 4.0,
        "shortfall_cost_eur_per_kwh": 0.30,
    }
    base.update(kw)
    return EvCharger(**base)


def solve(load, imp, soc0=0.0001, frozen=True, **kw):
    problem = Problem(
        steps=N,
        step_h=DT,
        import_price=list(imp),
        export_price=[min(p, 0.0) for p in imp],
        load_kwh=[0.0] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(capacity_kwh=0.001)
        if frozen
        else BatterySpec(
            capacity_kwh=10.0,
        ),
        inverter=INV,
        soc0_kwh=soc0,
        loads=[load],
        **kw,
    )
    return build_and_solve(problem)


def delivered(raw, m) -> float:
    return float(raw.load_kw[m.name].sum() * DT * m.efficiency)


def test_legacy_columns_unchanged():
    m = ev(soft_target_kwh=None, shortfall_cost_eur_per_kwh=0.0, required_kwh=3.0)
    assert m.variables(N) == [f"ev_kw_{t}" for t in range(N)]
    assert len(m.bounds(N)) == N
    (row,) = m.rows(N, 5)
    assert (row.columns, row.lower) == (tuple(range(5, 5 + N)), 3.0)
    assert m.costs(N) == [0.0] * N


def test_soft_structure_and_contribution_length():
    m = ev(min_kwh=1.0)
    assert m.variables(N)[-1] == "ev_short"
    assert len(m.variables(N)) == N + 1
    assert m.bounds(N)[-1] == (0.0, 3.0)
    assert m.costs(N) == [0.0] * N + [0.30]
    hard, link = m.rows(N, 2)
    assert hard.lower == 1.0 and link.lower == 4.0
    assert link.columns[-1] == 2 + N and link.coeffs[-1] == 1.0
    unit = [0.0] * N + [1.0]
    assert m.contribution_kwh(unit) == [0.0] * N
    assert len(m.contribution_kwh([1.0] * (N + 1))) == N
    assert m.violates_minimum([0.0] * N + [5.0]) == []


def test_price_ladder_skips_expensive_part_of_target():
    # 4 steps of 1 kWh: prices below, between and above the shortfall price.
    imp = [0.10, 0.20, 0.50, 0.60, 0.9, 0.9, 0.9, 0.9]
    m = ev(soft_target_kwh=4.0, shortfall_cost_eur_per_kwh=0.30)
    raw = solve(m, imp)
    assert delivered(raw, m) == pytest.approx(2.0, abs=1e-2)
    kw = raw.load_kw["ev"]
    assert kw[0] > 0 and kw[1] > 0 and kw[2:].max() < 1e-2


def test_efficiency_compares_price_per_delivered_kwh():
    imp = [0.28] + [0.9] * (N - 1)
    m = ev(efficiency=0.8, soft_target_kwh=1.0)  # 0.28/0.8 = 0.35 > 0.30
    assert delivered(solve(m, imp), m) == pytest.approx(0.0, abs=1e-6)
    m2 = ev(efficiency=0.8, soft_target_kwh=1.0, shortfall_cost_eur_per_kwh=0.40)
    assert delivered(solve(m2, imp), m2) > 0.5


def test_hard_minimum_met_even_when_expensive():
    m = ev(min_kwh=2.0, soft_target_kwh=4.0)
    raw = solve(m, [5.0] * N)
    assert delivered(raw, m) == pytest.approx(2.0, abs=1e-2)


def test_min_above_reachable_is_capped_and_solves():
    m = ev(departure_step=4, min_kwh=50.0, soft_target_kwh=60.0)  # reachable 4
    assert m.rows(N, 0)[0].lower == pytest.approx(4.0)
    raw = solve(m, [0.2] * N)
    assert delivered(raw, m) == pytest.approx(4.0, abs=1e-6)


def test_import_limit_sized_cap_by_caller_solves():
    # Caller contract: cap min_kwh at what a 2 kW import limit allows over
    # the window (2 kW * 8 * 0.25 h = 4 kWh); the model itself does not know it.
    limit_kwh = 2.0 * N * DT
    m = ev(min_kwh=min(6.0, limit_kwh), soft_target_kwh=min(8.0, limit_kwh))
    raw = solve(m, [0.2] * N)
    assert delivered(raw, m) == pytest.approx(limit_kwh, abs=1e-6)


def test_negative_prices_charge_up_to_target_not_beyond():
    m = ev(soft_target_kwh=3.0)
    raw = solve(m, [-5.0] * N)
    kw = raw.load_kw["ev"]
    assert kw.max() <= m.power_max_kw + 1e-6
    assert delivered(raw, m) >= 3.0 - 1e-6
    # Negative price rewards extra charging within power limits: more than the
    # target is allowed, never above what the balance and power allow.
    assert delivered(raw, m) <= m.reachable_kwh + 1e-6


def test_negative_price_charges_more_than_positive():
    m = ev(soft_target_kwh=2.0, shortfall_cost_eur_per_kwh=0.05)
    pos = delivered(solve(m, [0.20] * N), m)
    neg = delivered(solve(m, [-0.20] * N), m)
    assert neg > pos
    assert neg <= m.reachable_kwh + 1e-6


def test_emergency_floor_not_breached_by_ev():
    floor = (0.5,) * N
    m = ev(soft_target_kwh=8.0, shortfall_cost_eur_per_kwh=5.0)
    raw = solve(m, [0.1] * N, soc0=6.0, frozen=False, emergency_floor_frac=floor)
    assert raw.emergency_floor_kwh is not None
    soc = np.asarray(raw.soc_kwh)
    floors = np.asarray(raw.emergency_floor_kwh)
    assert (soc >= floors - 1e-6).all()


@pytest.mark.parametrize(
    "kw",
    [
        {"min_kwh": -1.0},
        {"min_kwh": 5.0},  # above soft target 4.0
        {"soft_target_kwh": math.nan},
        {"soft_target_kwh": -1.0},
        {"shortfall_cost_eur_per_kwh": 0.0},
        {"shortfall_cost_eur_per_kwh": math.inf},
        {"soft_target_kwh": None, "min_kwh": 1.0},
    ],
)
def test_invalid_soft_fields_rejected(kw):
    with pytest.raises(ValueError, match=r"min_kwh|soft_target|shortfall|finite"):
        ev(**kw)
