"""Financial invariants of the base LP on synthetic scenarios (invented data).

Per scenario: the per-quarter energy balance with eta_c / eta_d, an independent
recomputation of the net EUR result against the LP objective, no profit from
cycling at import == export, no loss at eta = 1 and wear = 0, and wear never
raising the discharge. Wear is counted once, on the DC discharge side.

Tolerance: 1e-6 EUR on the objective (HiGHS default feasibility is 1e-7 and
the scenarios are small, non-degenerate LPs); flows compare at 1e-6 kWh.
"""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.optimizer import TerminalValue
from custom_components.alpha_ems_manager.ems.optimizer.model import RawSolution

from .lp_scenario_helpers import make_problem, net_return, no_battery, solve_lp

TOL = 1e-6
N = 24
CAP = 8.0


def _bat(eta_c: float = 0.95, eta_d: float = 0.95, wear: float = 0.02) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=CAP,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        bands=(EfficiencyBand(4.0, eta_c, eta_d),),
        wear_eur_per_dc_kwh=wear,
    )


def _wave(low: float, high: float) -> list[float]:
    """Cheap first third, dear middle, medium end: a clear daily spread."""
    return [low] * 8 + [high] * 8 + [(low + high) / 2] * 8


def _scenarios() -> dict[str, dict]:
    imp = _wave(0.08, 0.34)
    exp = [p - 0.05 for p in imp]
    load = [0.15, 0.3, 0.1] * 8
    pv = [0.0] * 6 + [0.5] * 10 + [0.0] * 8
    term = TerminalValue(CAP, (3.0,), (0.20, 0.05))
    base = {"imp": imp, "exp": exp, "load": load}
    return {
        "spread_no_pv": {**base, "pv": [0.0] * N, "soc0": 0.0},
        "spread_pv_soc": {**base, "pv": pv, "soc0": 4.0},
        "spread_terminal": {**base, "pv": pv, "soc0": 2.0, "terminal": term},
        "negative_dip": {
            "imp": [0.20] * 8 + [-0.02] * 8 + [0.30] * 8,
            "exp": [0.10] * 8 + [-0.08] * 8 + [0.15] * 8,
            "load": load,
            "pv": pv,
            "soc0": 1.0,
        },
    }


SCENARIOS = _scenarios()


def _solve(sc: dict, bat: BatterySpec, **over) -> RawSolution:
    return solve_lp(
        over.get("imp", sc["imp"]),
        over.get("exp", sc["exp"]),
        sc["load"],
        sc["pv"],
        bat,
        sc["soc0"],
        sc.get("terminal"),
    )


@pytest.mark.parametrize("name", sorted(SCENARIOS))
@pytest.mark.parametrize("eta", [(0.95, 0.92), (1.0, 1.0), (0.80, 0.85)])
def test_energy_balance_per_quarter_with_efficiencies(name, eta) -> None:
    # 1) load + charge + export - import - pv_used - discharge = 0 (no spill) and
    #    soc_t = soc_t-1 + eta_c * charge_ac - discharge_ac / eta_d.
    sc, (eta_c, eta_d) = SCENARIOS[name], eta
    sol = _solve(sc, _bat(eta_c, eta_d))
    assert float(np.max(sol.forced_spill_kwh, initial=0.0)) < TOL
    soc_prev = sc["soc0"]
    for t in range(N):
        grid_side = (
            sc["load"][t]
            + sol.charge_ac_kwh[t]
            + sol.export_kwh[t]
            - sol.import_kwh[t]
            - sol.pv_used_kwh[t]
            - sol.discharge_ac_kwh[t]
        )
        assert abs(grid_side) < TOL, (name, t)
        soc = soc_prev + eta_c * sol.charge_ac_kwh[t] - sol.discharge_ac_kwh[t] / eta_d
        assert sol.soc_kwh[t] == pytest.approx(soc, abs=TOL), (name, t)
        soc_prev = sol.soc_kwh[t]


@pytest.mark.parametrize("name", sorted(SCENARIOS))
@pytest.mark.parametrize("wear", [0.0, 0.02, 0.06])
def test_net_eur_recomputed_independently_matches_objective(name, wear) -> None:
    # 2) net = export revenue - import cost - wear on DC discharge + value of the
    #    end SoC (terminal), summed from the raw flows, not from the model rows.
    sc = SCENARIOS[name]
    eta_c, eta_d = 0.95, 0.92
    sol = _solve(sc, _bat(eta_c, eta_d, wear))
    revenue = sum(e * p for e, p in zip(sol.export_kwh, sc["exp"], strict=True))
    cost = sum(i * p for i, p in zip(sol.import_kwh, sc["imp"], strict=True))
    wear_eur = wear * sum(d / eta_d for d in sol.discharge_ac_kwh)
    terminal = sc.get("terminal")
    end_value = 0.0 if terminal is None else terminal.value(sol.end_soc_kwh)
    net = revenue - cost - wear_eur + end_value
    assert net == pytest.approx(net_return(sol), abs=TOL)


def test_flat_price_import_equals_export_gives_no_cycling_profit() -> None:
    # 3) With import == export at every step, eta < 1 and wear >= 0, a battery
    #    that starts empty cannot beat having none: every cycle loses energy.
    pv = SCENARIOS["spread_pv_soc"]["pv"]
    load = SCENARIOS["spread_pv_soc"]["load"]
    for price in (0.05, 0.20):
        for wear in (0.0, 0.03):
            flat = [price] * N
            problem = make_problem(flat, flat, load, pv, _bat(0.95, 0.95, wear), 0.0)
            with_battery = solve_lp(flat, flat, load, pv, _bat(0.95, 0.95, wear), 0.0)
            assert net_return(with_battery) <= net_return(no_battery(problem)) + TOL
            assert float(np.sum(with_battery.discharge_ac_kwh)) < TOL


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_lossless_free_battery_is_never_worse_than_doing_nothing(name) -> None:
    # 4) eta = 1 and wear = 0: the battery can stay idle, so the net return with
    #    it is at least the return without it (plus whatever SoC it brings).
    sc = SCENARIOS[name]
    bat = _bat(1.0, 1.0, 0.0)
    problem = make_problem(
        sc["imp"], sc["exp"], sc["load"], sc["pv"], bat, sc["soc0"], sc.get("terminal")
    )
    with_battery = _solve(sc, bat)
    assert net_return(with_battery) >= net_return(no_battery(problem)) - TOL


@pytest.mark.parametrize("name", ["spread_no_pv", "spread_pv_soc", "negative_dip"])
def test_raising_wear_never_increases_total_discharge(name) -> None:
    # 5) Wear is a cost per DC kWh discharged, so more wear can only discharge less.
    sc = SCENARIOS[name]
    totals = [
        float(np.sum(_solve(sc, _bat(wear=w)).discharge_ac_kwh))
        for w in (0.0, 0.01, 0.03, 0.08, 0.30)
    ]
    for lower_wear, higher_wear in pairwise(totals):
        assert higher_wear <= lower_wear + TOL, totals
