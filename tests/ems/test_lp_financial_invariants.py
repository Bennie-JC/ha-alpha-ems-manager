"""Financial invariants of the base LP on synthetic scenarios (invented data).

Per scenario: the per-quarter energy balance with eta_c / eta_d, an independent
recomputation of the net EUR result against the LP objective, no profit from
cycling at import == export, no loss at eta = 1 and wear = 0, and wear never
raising the discharge. Wear is counted once, on the DC discharge side.

Tolerance: 1e-6 EUR on the objective (HiGHS default feasibility is 1e-7 and
the scenarios are small, non-degenerate LPs); flows compare at 1e-6 kWh.
"""

from __future__ import annotations

from dataclasses import replace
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


# --- comfort rows and the reserve floor (P-930) -------------------------------
from custom_components.alpha_ems_manager.ems.assets.load import (  # noqa: E402
    LoadRow,
    LoadSpec,
)
from custom_components.alpha_ems_manager.ems.optimizer import (  # noqa: E402
    ComfortRequirement,
    SolveError,
    build_and_solve,
    solve_plan,
)

DEAR_FIRST = [0.34] * 8 + [0.08] * 16
DT_ = 0.25


class _Heater:
    """Plain load: one kW variable per step, energy = kW x step."""

    def __init__(self, steps: int, power_max_kw: float = 2.0) -> None:
        self.spec = LoadSpec("heater", steps, 0.0, power_max_kw)

    def variables(self, n: int) -> list[str]:
        return [f"p{t}" for t in range(n)]

    def bounds(self, n: int) -> list[tuple[float, float]]:
        return [(0.0, self.spec.power_max_kw)] * n

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        return []

    def contribution_kwh(self, solution) -> list[float]:
        return [float(v) * DT_ for v in solution]


def _comfort_problem(*reqs: ComfortRequirement, **extra):
    return make_problem(
        DEAR_FIRST,
        [p - 0.05 for p in DEAR_FIRST],
        [0.1] * N,
        [0.0] * N,
        _bat(),
        0.0,
        loads=[_Heater(N)],
        comfort=reqs,
        **extra,
    )


def _heater_kwh(plan, t_end: int = N) -> float:
    return sum(plan.loads["heater"][:t_end]) * DT_


def test_no_comfort_requirement_leaves_the_heater_off_and_dict_unchanged() -> None:
    plan = solve_plan(_comfort_problem())
    assert _heater_kwh(plan) == pytest.approx(0.0, abs=TOL)
    assert plan.comfort_slack_kwh == {}
    assert "comfort_slack_kwh" not in plan.to_dict()


def test_hard_floor_is_never_violated_even_when_dear() -> None:
    plan = solve_plan(_comfort_problem(ComfortRequirement("heater", 8, 1.0)))
    assert _heater_kwh(plan, 8) >= 1.0 - TOL
    assert plan.comfort_slack_kwh == {"heater": 0.0}


def test_unreachable_hard_floor_fails_instead_of_relaxing() -> None:
    # 2 kW x 8 steps x 0.25 h = 4 kWh at most
    with pytest.raises(SolveError):
        build_and_solve(_comfort_problem(ComfortRequirement("heater", 8, 10.0)))


def test_cheap_soft_comfort_is_given_up_and_reported() -> None:
    req = ComfortRequirement("heater", 8, soft_min_kwh=1.0, slack_eur_per_kwh=0.10)
    plan = solve_plan(_comfort_problem(req))
    assert _heater_kwh(plan, 8) == pytest.approx(0.0, abs=TOL)
    assert plan.comfort_slack_kwh["heater"] == pytest.approx(1.0, abs=TOL)
    assert plan.to_dict()["comfort_slack_kwh"]["heater"] == pytest.approx(1.0, abs=TOL)


def test_dear_soft_comfort_is_bought_and_slack_is_zero() -> None:
    req = ComfortRequirement("heater", 8, soft_min_kwh=1.0, slack_eur_per_kwh=5.0)
    plan = solve_plan(_comfort_problem(req))
    assert _heater_kwh(plan, 8) == pytest.approx(1.0, abs=TOL)
    assert plan.comfort_slack_kwh["heater"] == pytest.approx(0.0, abs=TOL)


def test_hard_floor_holds_while_the_soft_remainder_is_slack() -> None:
    req = ComfortRequirement("heater", 8, 0.5, 1.0, slack_eur_per_kwh=0.10)
    plan = solve_plan(_comfort_problem(req))
    assert _heater_kwh(plan, 8) == pytest.approx(0.5, abs=TOL)
    assert plan.comfort_slack_kwh["heater"] == pytest.approx(0.5, abs=TOL)


@pytest.mark.parametrize(
    "req",
    [
        ComfortRequirement("nope", 8, 1.0),
        ComfortRequirement("heater", 0, 1.0),
        ComfortRequirement("heater", N + 1, 1.0),
        ComfortRequirement("heater", 8, -1.0),
        ComfortRequirement("heater", 8, 1.0, slack_eur_per_kwh=float("nan")),
    ],
)
def test_bad_comfort_input_is_rejected(req) -> None:
    with pytest.raises(ValueError, match="comfort"):
        build_and_solve(_comfort_problem(req))


def _floor_problem(floor, soc0: float = 4.0, **extra):
    bat = replace(_bat(), min_soc_frac=0.1, max_soc_frac=0.9)
    return make_problem(
        DEAR_FIRST,
        [p - 0.05 for p in DEAR_FIRST],
        [0.3] * N,
        [0.0] * N,
        bat,
        soc0,
        emergency_floor_frac=floor,
        loads=[_Heater(N)],
        **extra,
    )


@pytest.mark.parametrize(
    ("label", "floor", "expect_min_soc"),
    [
        ("reserve_off", None, 0.8),  # physical minimum: 10 % of 8 kWh
        ("on_not_raised", (0.05,) * N, 0.8),  # below the physical minimum
        ("on_raised", (0.5,) * N, 4.0),
        ("higher_floor_wins", (0.7,) * N, 5.6),
    ],
)
def test_emergency_floor_stays_hard_next_to_comfort_rows(
    label, floor, expect_min_soc
) -> None:
    req = ComfortRequirement("heater", 8, 0.5, 1.0, slack_eur_per_kwh=0.10)
    plan = solve_plan(_floor_problem(floor, comfort=(req,)))
    # the first steps may be capped to what the start SoC can reach
    soc = [s.soc_kwh for s in plan.steps][3:]
    assert min(soc) >= expect_min_soc - TOL
    if floor is not None and floor[0] >= 0.5:
        # the floor is reached and never traded against the soft slack
        assert min(soc) == pytest.approx(expect_min_soc, abs=1e-4)
    assert _heater_kwh(plan, 8) >= 0.5 - TOL  # hard floor kept as well
    assert plan.comfort_slack_kwh["heater"] >= -TOL
