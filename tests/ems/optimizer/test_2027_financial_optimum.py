"""2027 regime: the plan follows the financial optimum (invented prices).

From 2027 self-consumption has no automatic priority over export. Four scenarios
run the real LP with the safety limits as in production (10 % physical floor,
40 % winter reserve, grid limit, inverter limit). Each scenario re-solves the
same problem with the alternative forced through a bound and reports the
alternative cost, so the table shows what the other choice would have cost.

The markdown table goes to ``$EMS_FINANCIAL_OPTIMUM_TABLE`` or a pytest tmp dir,
never into the git tree.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.model import RawSolution

from ..integration.conftest import requires_solver
from ..lp_scenario_helpers import INV, battery, net_return

pytestmark = requires_solver

N = 16
CAP = 10.0
PHYSICAL_FLOOR = 0.10
WINTER_RESERVE = 0.40
WEAR = 0.02
ETA = 0.95
GRID_KW = 17.0
TOL = 1e-6


@dataclass(frozen=True)
class Scenario:
    name: str
    action: str
    problem: Problem
    chosen: RawSolution
    alternative: RawSolution
    alternative_label: str

    @property
    def chosen_eur(self) -> float:
        return net_return(self.chosen)

    @property
    def alternative_eur(self) -> float:
        return net_return(self.alternative)

    @property
    def difference_eur(self) -> float:
        return self.chosen_eur - self.alternative_eur


def _problem(imp, exp, load, pv, soc0_frac: float) -> Problem:
    bat = battery(capacity_kwh=CAP, min_soc_frac=PHYSICAL_FLOOR, wear=WEAR)
    return Problem(
        steps=N,
        step_h=0.25,
        import_price=list(imp),
        export_price=list(exp),
        load_kwh=list(load),
        pv_kwh=list(pv),
        battery=bat,
        inverter=INV,
        soc0_kwh=CAP * soc0_frac,
        max_import_kw=GRID_KW,
        max_export_kw=GRID_KW,
        emergency_floor_frac=(WINTER_RESERVE,) * N,
    )


def _solve(problem: Problem) -> RawSolution:
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return sol


def _arr(default: float, **steps: float) -> list[float]:
    out = [default] * N
    for key, val in steps.items():
        out[int(key[1:])] = val
    return out


def _span(default: float, first: int, last: int, value: float) -> list[float]:
    out = [default] * N
    out[first : last + 1] = [value] * (last - first + 1)
    return out


@cache
def _scenarios() -> dict[str, Scenario]:
    out: dict[str, Scenario] = {}

    # (a) Evening peak where export pays: 80 % SoC, export 0.40 at 0.45 import.
    p = _problem(
        imp=_span(0.30, 8, 11, 0.45),
        exp=_span(0.05, 8, 11, 0.40),
        load=[0.1] * N,
        pv=[0.0] * N,
        soc0_frac=0.8,
    )
    out["a_export_peak"] = Scenario(
        "a: evening peak, export pays",
        "export in peak quarters",
        p,
        _solve(p),
        _solve(replace(p, max_export_kw=0.0)),
        "no export",
    )

    # (b) Flat day, PV surplus early, high import price later: store and hold.
    p = _problem(
        imp=_span(0.25, 10, 13, 0.50),
        exp=[0.05] * N,
        load=_span(0.0, 10, 13, 1.0),
        pv=_span(0.0, 2, 5, 1.0),
        soc0_frac=WINTER_RESERVE,
    )
    out["b_store_for_later"] = Scenario(
        "b: flat day, high import later",
        "store PV, discharge at high import price",
        p,
        _solve(p),
        _solve(replace(p, max_battery_ac_kw=0.0)),
        "no battery",
    )

    # (c) Negative export price during PV surplus: do not export, absorb it.
    p = _problem(
        imp=[0.30] * N,
        exp=_span(0.0, 4, 7, -0.05),
        load=[0.0] * N,
        pv=_span(0.0, 4, 7, 1.0),
        soc0_frac=0.5,
    )
    out["c_negative_export"] = Scenario(
        "c: negative export price",
        "no export, charge battery",
        p,
        _solve(p),
        _solve(replace(p, max_battery_ac_kw=0.0)),
        "no battery (PV surplus exported)",
    )

    # (d) Spread smaller than losses + wear: SoC at the reserve, nothing to gain.
    p = _problem(
        imp=_span(0.32, 10, 11, 0.31),
        exp=[0.30] * N,
        load=_span(0.0, 10, 11, 0.5),
        pv=_span(0.0, 2, 3, 0.5),
        soc0_frac=WINTER_RESERVE,
    )
    out["d_gain_below_losses"] = Scenario(
        "d: gain below losses + wear",
        "no battery action",
        p,
        _solve(p),
        _solve(replace(p, max_export_kw=0.0)),
        "forced storage (export blocked)",
    )
    return out


def _assert_limits(sc: Scenario) -> None:
    sol, p = sc.chosen, sc.problem
    floor = CAP * WINTER_RESERVE
    assert float(np.min(sol.soc_kwh)) >= floor - TOL
    assert float(np.min(sol.soc_kwh)) >= CAP * PHYSICAL_FLOOR - TOL
    assert float(np.max(sol.soc_kwh)) <= CAP + TOL
    assert float(np.max(sol.import_kwh)) <= p.max_import_kw * p.step_h + TOL
    assert float(np.max(sol.export_kwh)) <= p.max_export_kw * p.step_h + TOL
    ac_cap = p.inverter.max_ac_kw * p.step_h
    assert float(np.max(sol.charge_ac_kwh)) <= ac_cap + TOL
    assert float(np.max(sol.discharge_ac_kwh)) <= ac_cap + TOL


@pytest.mark.parametrize(
    "key",
    [
        "a_export_peak",
        "b_store_for_later",
        "c_negative_export",
        "d_gain_below_losses",
    ],
)
def test_safety_limits_hold_in_every_scenario(key: str) -> None:
    sc = _scenarios()[key]
    _assert_limits(sc)
    assert sc.chosen_eur >= sc.alternative_eur - TOL


def test_a_exports_in_peak_and_alternative_is_worse() -> None:
    sc = _scenarios()["a_export_peak"]
    peak = sc.chosen.export_kwh[8:12]
    assert float(np.sum(peak)) > 1.0
    assert float(np.sum(sc.chosen.export_kwh[:8])) == pytest.approx(0.0, abs=TOL)
    assert sc.difference_eur > 0.2


def test_b_stores_early_and_discharges_for_the_later_price() -> None:
    sc = _scenarios()["b_store_for_later"]
    assert float(np.sum(sc.chosen.charge_ac_kwh[2:6])) > 1.0
    assert float(np.sum(sc.chosen.discharge_ac_kwh[10:14])) > 1.0
    assert float(np.sum(sc.chosen.export_kwh)) == pytest.approx(0.0, abs=TOL)
    assert sc.difference_eur > 0.3


def test_c_negative_export_price_gives_zero_export() -> None:
    sc = _scenarios()["c_negative_export"]
    assert float(np.sum(sc.chosen.export_kwh)) == pytest.approx(0.0, abs=TOL)
    assert float(np.sum(sc.chosen.charge_ac_kwh[4:8])) > 1.0
    assert float(np.sum(sc.alternative.export_kwh)) > 1.0
    assert sc.difference_eur > 0.05


def test_d_gain_below_losses_and_wear_means_no_battery_action() -> None:
    sc = _scenarios()["d_gain_below_losses"]
    assert float(np.sum(sc.chosen.charge_ac_kwh)) == pytest.approx(0.0, abs=TOL)
    assert float(np.sum(sc.chosen.discharge_ac_kwh)) == pytest.approx(0.0, abs=TOL)
    # Storing the 1 kWh PV surplus: sell at 0.30 now versus avoid 0.31 later.
    kwh = float(np.sum(sc.problem.pv_kwh))
    gross_gain = (0.31 - 0.30) * kwh
    value_back = 0.31 * kwh * ETA * ETA
    losses_and_wear = (0.30 * kwh - value_back) + 2 * WEAR * kwh * ETA
    assert gross_gain < losses_and_wear
    assert 0.0 < sc.difference_eur < losses_and_wear


def _table() -> str:
    rows = [
        "| scenario | chosen action | alternative EUR | difference EUR |",
        "|---|---|---|---|",
    ]
    for sc in _scenarios().values():
        rows.append(
            f"| {sc.name} | {sc.action} (net {sc.chosen_eur:.4f} EUR) "
            f"| {sc.alternative_eur:.4f} ({sc.alternative_label}) "
            f"| {sc.difference_eur:.4f} |"
        )
    return "\n".join(rows) + "\n"


def test_markdown_table_lists_all_scenarios(tmp_path: Path) -> None:
    target = Path(os.environ.get("EMS_FINANCIAL_OPTIMUM_TABLE", tmp_path / "t.md"))
    target.write_text(_table(), encoding="utf-8")
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines[0] == (
        "| scenario | chosen action | alternative EUR | difference EUR |"
    )
    assert len(lines) == 2 + 4
    for sc in _scenarios().values():
        assert any(line.startswith(f"| {sc.name} |") for line in lines)
    print(_table())
