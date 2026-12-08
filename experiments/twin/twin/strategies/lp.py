"""Perfect-foresight optimiser (oracle): the theoretical maximum for a given model.

Formulation (per step t, kW, dt = 0.25 h; variables c, d, imp, exp >= 0, soc):
    imp - exp          = load + standby - pv + c - d
    soc_t - soc_{t-1}  = (eff_c * c - d / eff_d) * dt
    soc_min <= soc <= soc_max,  soc_end >= terminal SoC
    min  sum dt*(p_imp*imp - p_exp*exp + degradation * d/eff_d)   [- netting credit]
Separate charge (c) and discharge (d) variables, so the LP is purely linear.

Simultaneous charge and discharge: in the default LP relaxation it is NOT excluded
by a constraint. It is never needed for value except to burn energy when the
effective price of an extra kWh is negative (negative export price with PV surplus
and a full battery, or negative import price). The strategy returns the NET
setpoint c - d, so a simultaneous pair collapses to the lossless net value (the
simulator can only execute one signed setpoint), and the number of such steps is
reported in ``diagnostics``. ``binary=True`` switches to a MILP with one binary per
step (c <= Pmax*z, d <= Pmax*(1-z)) that excludes simultaneity exactly (slow on a
full year; use rolling windows).

Efficiency per power band: the LP uses ONE constant efficiency per direction (the
top band, or the mean over bands, see ``BatteryParams.lp_efficiency``) because the
band curve is convex in the stored-energy sense, which a plain LP would exploit in
the wrong order. The simulator re-evaluates the schedule with the true bands, so
reported results are always the real-model outcome.

Shared inverter limit (``battery.inverter_ac_kw = L``, DC-coupled hybrid): a curtailment variable
``cur`` in [0, pv] enters the balance (``imp - exp = load + standby - (pv - cur) + c - d``) and the
AC port ``pv - cur - c + d`` is held within +-L:  ``pv - L <= c - d + cur <= pv + L``. This limits
discharge to the room PV leaves, grid charging to ``pv + L`` and makes PV above that clipped
(``cur``), exactly the rules the simulator enforces.

Net metering (2026 scenario): variable ``nm_t <= exp_t`` with
``sum(nm in year) <= sum(imp in year)`` and credit ``(p_imp_t - p_exp_t) * nm_t``;
the LP therefore picks the most valuable exports to net (slightly optimistic compared
with the simulator's proportional netting).

Horizon: ``window_steps=None`` solves the whole frame once (terminal SoC = initial
SoC). Otherwise it re-solves every ``commit_steps`` over ``window_steps`` with the
actual SoC; the terminal SoC of each window is the SoC at its start.
"""

from __future__ import annotations

import time

import highspy
import numpy as np

from ..battery import BatteryParams
from ..frame import DT_H
from ..simulator import Context, Info, State
from ..tariff import TariffParams
from .base import Strategy


def _csc(rows, cols, vals, ncol):
    rows, cols, vals = (np.concatenate(x) for x in (rows, cols, vals))
    order = np.lexsort((rows, cols))
    start = np.concatenate([[0], np.cumsum(np.bincount(cols, minlength=ncol))])
    return start.astype(np.int32), rows[order].astype(np.int32), vals[order].astype(float)


def solve_schedule(
    load,
    pv,
    p_imp,
    p_exp,
    years,
    soc0,
    battery: BatteryParams,
    tariff: TariffParams,
    standby_kw: float | None = None,
    terminal_soc: float | None = None,
    terminal_value: float | None = None,
    eff_mode: str = "top",
    binary: bool = False,
    time_limit_s: float = 600.0,
):
    """Solve the LP/MILP over arrays of equal length. Returns (c, d, info dict)."""
    n = len(load)
    sb = battery.standby_kw if standby_kw is None else standby_kw
    eff_c, eff_d = battery.lp_efficiency(eff_mode)
    soc0 = min(max(soc0, battery.soc_min_kwh), battery.soc_max_kwh)
    term = soc0 if terminal_soc is None else terminal_soc
    if terminal_value is not None:  # soft terminal: stored energy is valued, no hard constraint
        term = battery.soc_min_kwh
    netting = tariff.net_metering
    C, D, IMP, EXP, SOC = (np.arange(n) + k * n for k in range(5))
    col = 5 * n
    NM = np.arange(n) + col if netting else None
    col += n if netting else 0
    limit = battery.inverter_ac_kw
    CUR = np.arange(n) + col if limit is not None else None
    col += n if limit is not None else 0
    Z = np.arange(n) + col if binary else None
    ncol = col + (n if binary else 0)

    cost = np.zeros(ncol)
    lower = np.zeros(ncol)
    upper = np.full(ncol, highspy.kHighsInf)
    cost[C] = 1e-7  # tie-break: avoid pointless tiny cycling
    cost[D] = DT_H * battery.degradation_eur_kwh / eff_d + 1e-7
    cost[IMP] = DT_H * p_imp
    cost[EXP] = -DT_H * p_exp
    upper[C], upper[D] = battery.max_charge_kw, battery.max_discharge_kw
    lower[SOC], upper[SOC] = battery.soc_min_kwh, battery.soc_max_kwh
    lower[SOC[-1]] = min(max(term, battery.soc_min_kwh), battery.soc_max_kwh)
    if terminal_value is not None:
        cost[SOC[-1]] -= terminal_value  # EUR per DC kWh left in the battery
    if netting:
        cost[NM] = -DT_H * (p_imp - p_exp)
    if limit is not None:
        cost[CUR] = 1e-7  # tie-break: only curtail when it is needed or pays
        upper[CUR] = np.asarray(pv, float)
    if binary:
        upper[Z] = 1.0

    r, c_, v, rlo, rup = [], [], [], [], []
    t = np.arange(n)
    # balance rows 0..n-1:  c - d - imp + exp = pv - load - sb
    for cols, val in ((C, 1.0), (D, -1.0), (IMP, -1.0), (EXP, 1.0)):
        r.append(t), c_.append(cols), v.append(np.full(n, val))
    if limit is not None:
        r.append(t), c_.append(CUR), v.append(np.ones(n))
    rhs = pv - load - sb
    rlo.append(rhs), rup.append(rhs)
    # soc rows n..2n-1:  soc_t - soc_{t-1} - eff_c*dt*c + dt/eff_d*d = (soc0 if t==0)
    r += [n + t, n + t, n + t]
    c_ += [SOC, C, D]
    v += [np.ones(n), np.full(n, -eff_c * DT_H), np.full(n, DT_H / eff_d)]
    r.append(n + t[1:]), c_.append(SOC[:-1]), v.append(-np.ones(n - 1))
    rhs = np.zeros(n)
    rhs[0] = soc0
    rlo.append(rhs), rup.append(rhs)
    nrow = 2 * n
    if limit is not None:  # pv - L <= c - d + cur <= pv + L
        for cols, val in ((C, 1.0), (D, -1.0), (CUR, 1.0)):
            r.append(nrow + t), c_.append(cols), v.append(np.full(n, val))
        rlo.append(np.asarray(pv, float) - limit), rup.append(np.asarray(pv, float) + limit)
        nrow += n
    if netting:
        r.append(nrow + t), c_.append(NM), v.append(np.ones(n))  # nm - exp <= 0
        r.append(nrow + t), c_.append(EXP), v.append(-np.ones(n))
        rlo.append(np.full(n, -highspy.kHighsInf)), rup.append(np.zeros(n))
        nrow += n
        uniq, gid = np.unique(np.asarray(years), return_inverse=True)  # sum nm - sum imp <= 0
        r += [nrow + gid, nrow + gid]
        c_ += [NM, IMP]
        v += [np.ones(n), -np.ones(n)]
        rlo.append(np.full(len(uniq), -highspy.kHighsInf)), rup.append(np.zeros(len(uniq)))
        nrow += len(uniq)
    if binary:
        r += [nrow + t, nrow + t]  # c - Pc*z <= 0
        c_ += [C, Z]
        v += [np.ones(n), np.full(n, -battery.max_charge_kw)]
        rlo.append(np.full(n, -highspy.kHighsInf)), rup.append(np.zeros(n))
        nrow += n
        r += [nrow + t, nrow + t]  # d + Pd*z <= Pd
        c_ += [D, Z]
        v += [np.ones(n), np.full(n, battery.max_discharge_kw)]
        rlo.append(np.full(n, -highspy.kHighsInf)), rup.append(np.full(n, battery.max_discharge_kw))
        nrow += n

    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = ncol, nrow
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = cost, lower, upper
    lp.row_lower_, lp.row_upper_ = np.concatenate(rlo), np.concatenate(rup)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = _csc(r, c_, v, ncol)
    if binary:
        lp.integrality_ = [highspy.HighsVarType.kContinuous] * (ncol - n) + [highspy.HighsVarType.kInteger] * n

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("time_limit", float(time_limit_s))
    h.setOptionValue("threads", 1)
    if binary:
        h.setOptionValue("mip_rel_gap", 1e-4)
    h.passModel(lp)
    t0 = time.perf_counter()
    h.run()
    elapsed = time.perf_counter() - t0
    status = h.modelStatusToString(h.getModelStatus())
    sol = np.asarray(h.getSolution().col_value)
    if len(sol) != ncol:
        raise RuntimeError(f"HiGHS returned no solution (status: {status})")
    if status not in ("Optimal", "Time limit reached"):
        raise RuntimeError(f"HiGHS status: {status}")
    c, d = np.clip(sol[C], 0, None), np.clip(sol[D], 0, None)
    simult = int(np.sum((c > 1e-6) & (d > 1e-6)))
    cur = np.clip(sol[CUR], 0, None) if limit is not None else np.zeros(n)
    return c, d, {"curtailed": cur, "status": status, "solve_time_s": elapsed, "objective": h.getInfo().objective_function_value, "simultaneous_steps": simult}


class PerfectForesightLP(Strategy):
    """Oracle: knows the whole frame in advance (see module docstring)."""

    name = "perfect_foresight_lp"

    def __init__(
        self,
        frame,
        tariff: TariffParams,
        battery: BatteryParams,
        window_steps: int | None = None,
        commit_steps: int | None = None,
        binary: bool = False,
        eff_mode: str = "top",
        time_limit_s: float = 600.0,
    ):
        self._load = frame["load_kw"].to_numpy(float)
        self._pv = frame["pv_kw"].to_numpy(float)
        spot = frame["spot_eur_kwh"].to_numpy(float)
        self._p_imp = np.asarray(tariff.import_price(spot), float)
        self._p_exp = np.asarray(tariff.export_price(spot), float)
        self._years = frame.index.tz_localize(None).year.to_numpy()
        self._tariff, self._battery = tariff, battery
        self._window = window_steps
        self._commit = commit_steps or window_steps
        self._binary, self._eff_mode, self._time_limit = binary, eff_mode, time_limit_s
        self.diagnostics = {"solves": 0, "solve_time_s": 0.0, "simultaneous_steps": 0, "statuses": set(), "objective_eur": 0.0}
        self._plan = np.zeros(0)
        self._plan_start = 0

    def reset(self, ctx: Context) -> None:
        if ctx.n_steps != len(self._load):
            raise ValueError("PerfectForesightLP was built for a different frame length")
        self._plan, self._plan_start = np.zeros(0), 0
        self.diagnostics.update(solves=0, solve_time_s=0.0, simultaneous_steps=0, statuses=set(), objective_eur=0.0)

    def decide(self, state: State, info: Info) -> float:
        i = state.step
        if i >= self._plan_start + len(self._plan):
            self._solve_from(i, state.soc_kwh)
        return float(self._plan[i - self._plan_start])

    def _solve_from(self, i: int, soc: float) -> None:
        n = len(self._load)
        end = n if self._window is None else min(n, i + self._window)
        commit = end - i if self._window is None else min(self._commit, end - i)
        s = slice(i, end)
        c, d, info = solve_schedule(
            self._load[s], self._pv[s], self._p_imp[s], self._p_exp[s], self._years[s], soc,
            self._battery, self._tariff, eff_mode=self._eff_mode, binary=self._binary,
            time_limit_s=self._time_limit,
        )
        self._plan, self._plan_start = (c - d)[:commit], i
        g = self.diagnostics
        g["solves"] += 1
        g["solve_time_s"] += info["solve_time_s"]
        g["simultaneous_steps"] += info["simultaneous_steps"]
        g["statuses"].add(info["status"])
        g["objective_eur"] += info["objective"]
