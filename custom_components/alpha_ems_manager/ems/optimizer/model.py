"""Base LP for battery, PV and grid over quarter-hour steps (HiGHS)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from ..assets.battery import BatterySpec
from ..assets.pv import InverterSpec

# Variable blocks, each of length ``steps``, in column order.
_BLOCKS = ("import", "export", "charge_ac", "discharge_ac", "pv_used", "soc")


class SolveError(RuntimeError):
    """The solver did not return an optimal solution."""


@dataclass(frozen=True)
class Problem:
    """Inputs of one optimisation run (energies in kWh per step, prices in EUR/kWh)."""

    steps: int
    step_h: float
    import_price: Sequence[float]
    export_price: Sequence[float]
    load_kwh: Sequence[float]
    pv_kwh: Sequence[float]
    battery: BatterySpec
    inverter: InverterSpec
    soc0_kwh: float


@dataclass(frozen=True)
class RawSolution:
    """Solver output: per-step AC energies (kWh) and DC SoC at the end of each step."""

    status: str
    objective: float
    import_kwh: np.ndarray
    export_kwh: np.ndarray
    charge_ac_kwh: np.ndarray
    discharge_ac_kwh: np.ndarray
    pv_used_kwh: np.ndarray
    soc_kwh: np.ndarray
    end_soc_kwh: float
    term_values: dict[str, float] = field(default_factory=dict)


def _index(steps: int) -> dict[str, np.ndarray]:
    return {
        name: np.arange(i * steps, (i + 1) * steps) for i, name in enumerate(_BLOCKS)
    }


def _validate(problem: Problem) -> None:
    n = problem.steps
    if n <= 0 or problem.step_h <= 0:
        raise ValueError("steps and step_h must be > 0")
    for name in ("import_price", "export_price", "load_kwh", "pv_kwh"):
        if len(getattr(problem, name)) != n:
            raise ValueError(f"{name} must have length {n}")
    b = problem.battery
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    if not lo - 1e-9 <= problem.soc0_kwh <= hi + 1e-9:
        raise ValueError(f"soc0_kwh must lie within [{lo}, {hi}]")


def _objective(problem: Problem, index: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Named full-length cost vectors; the LP cost is their sum."""
    total = len(_BLOCKS) * problem.steps
    imp = np.zeros(total)
    exp = np.zeros(total)
    imp[index["import"]] = np.asarray(problem.import_price, dtype=float)
    exp[index["export"]] = -np.asarray(problem.export_price, dtype=float)
    return {"import": imp, "export": exp}


def _model_status(h) -> str:
    return h.modelStatusToString(h.getModelStatus())


def build_and_solve(problem: Problem) -> RawSolution:
    """Solve the LP; ValueError on bad input, SolveError if not optimal."""
    _validate(problem)
    import highspy

    n, dt, b = problem.steps, problem.step_h, problem.battery
    idx = _index(n)
    total = len(_BLOCKS) * n
    eta_c, eta_d = b.nominal_efficiencies()
    soc_lo, soc_hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    inf = highspy.kHighsInf

    lb = np.zeros(total)
    ub = np.full(total, inf)
    ub[idx["charge_ac"]] = b.max_charge_kw * dt
    ub[idx["discharge_ac"]] = b.max_discharge_kw * dt
    ub[idx["pv_used"]] = np.maximum(np.asarray(problem.pv_kwh, dtype=float), 0.0)
    lb[idx["soc"]] = soc_lo
    ub[idx["soc"]] = soc_hi

    terms = _objective(problem, idx)
    cost = sum(terms.values())

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.addVars(total, lb, ub)
    h.changeColsCost(total, np.arange(total, dtype=np.int32), cost)

    load = np.asarray(problem.load_kwh, dtype=float)
    inv_cap = problem.inverter.max_ac_kw * dt
    for t in range(n):
        # load + charge + export - import - pv_used - discharge = 0
        cols = [
            idx["charge_ac"][t],
            idx["export"][t],
            idx["import"][t],
            idx["pv_used"][t],
            idx["discharge_ac"][t],
        ]
        h.addRow(-load[t], -load[t], 5, cols, [1.0, 1.0, -1.0, -1.0, -1.0])
        # soc[t] - soc[t-1] - eta_c*charge + discharge/eta_d = -standby*dt
        rhs = -b.standby_kw * dt
        cols = [idx["soc"][t], idx["charge_ac"][t], idx["discharge_ac"][t]]
        vals = [1.0, -eta_c, 1.0 / eta_d]
        if t == 0:
            rhs += problem.soc0_kwh
        else:
            cols.append(idx["soc"][t - 1])
            vals.append(-1.0)
        h.addRow(rhs, rhs, len(cols), cols, vals)
        h.addRow(
            -inf, inv_cap, 2, [idx["pv_used"][t], idx["discharge_ac"][t]], [1.0, 1.0]
        )

    h.run()
    status = _model_status(h)
    if status != "Optimal":
        raise SolveError(f"solver status: {status}")

    x = np.asarray(h.getSolution().col_value, dtype=float)
    soc = x[idx["soc"]]
    return RawSolution(
        status=status,
        objective=float(h.getInfo().objective_function_value),
        import_kwh=x[idx["import"]],
        export_kwh=x[idx["export"]],
        charge_ac_kwh=x[idx["charge_ac"]],
        discharge_ac_kwh=x[idx["discharge_ac"]],
        pv_used_kwh=x[idx["pv_used"]],
        soc_kwh=soc,
        end_soc_kwh=float(soc[-1]),
        term_values={k: float(v @ x) for k, v in terms.items()},
    )
