"""Joint optimisation (battery + flexible boiler) over ONE continuous 2026 timeline.

Two strategies, each one process, each ONE timeline from 2026-01-01 00:00 local to
the end of the data (no per-month run, no reset of SoC, tank, forecaster or
planner state; the months are only a reporting split of the one trace):

* ``J_causal``: rolling-horizon LP (horizon 48 h, re-plan every hour) that
  schedules battery and boiler together. Prices only through ``PriceView``
  (day-ahead visible from 13:00, persistence for unpublished quarters); base load,
  PV and boiler heat draw are forecast from earlier days only (``profile``
  forecast of ``strategies.PlannerStrategy``). The plan is executed open loop
  between re-plans against the real load/PV/heat draw; a reflex keeps the tank
  above its comfort floor (shortfall reported, never hidden).
* ``J_perfect_foresight_theoretical``: ONE LP over the whole year with everything
  known (upper bound, not causal).

EV: the household has no EV energy sensor (the bundle's ``ev_kwh`` is 0): the EV
is not modelled, its charging stays inside the inflexible base load.
Climate (airco): the flex module has no airco model; it stays in the base load.
The boiler is flexible from the first quarter with boiler energy (5 September);
before that its use is inside the base load and the tank is inactive.

    python benchmarks/2026-under-2027/runners/run_joint.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --calibration /scratch/calibration.private.json --out /scratch/bm/joint

Writes ``results.json`` (aggregates only) to ``--out`` outside git.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "scripts"))

import calibration_source as cs  # noqa: E402
import flex_loads as fl  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation import privacy  # noqa: E402

DT = st.DT_H
QPD = st.QUARTERS_PER_DAY
NAMES = ("J_causal", "J_perfect_foresight_theoretical")
PENALTY = fl.PENALTY_EUR_PER_KWH
TOL = 1e-6


# ------------------------------------------------------------------ LP


def joint_lp(
    *,
    pv,
    base,
    imp_p,
    exp_p,
    soc0,
    lo_soc,
    cal,
    spec,
    tank0,
    tank_end,
    tank_on,
    draw,
    weeks,
    soc_terminal,
    tank_terminal,
):
    """Battery + boiler LP over ``n`` quarters; returns the solution arrays.

    ``soc_terminal``: ``("equal", kWh or None)`` (end = kWh, default the start SoC),
    ``("min", kWh)`` (end >= kWh) or ``("slope", EUR per kWh stored)``.
    ``tank_terminal``: ``"equal"`` (end = start) or ``"min"`` (end >= start).
    ``weeks``: list of ``(positions, need_kwh, required)`` legionella cycles.
    """
    import highspy
    import numpy as np

    n = len(pv)
    bo = spec.boiler
    cap = bo.capacity_kwh_th
    inf = highspy.kHighsInf
    C, D, G, E, S, U, B, L, T, K = (i * n for i in range(10))
    W = 10 * n
    ncol = W + len(weeks)
    imp_p, exp_p = np.asarray(imp_p), np.asarray(exp_p)
    cost = np.zeros(ncol)
    # production convention: the full wear rate per DC kWh discharged, none on charge
    cost[D : D + n] = cal.wear_eur_per_dc_kwh / cal.eff_discharge
    cost[G : G + n] = imp_p
    cost[E : E + n] = -exp_p
    tie = 1e-7 / max(n, 1) * np.arange(n)
    cost[B : B + n] = imp_p + tie
    cost[L : L + n] = imp_p + tie
    cost[K : K + n] = PENALTY
    cost[W:] = PENALTY
    if soc_terminal[0] == "slope":
        cost[S + n - 1] -= soc_terminal[1]
    lower = np.zeros(ncol)
    upper = np.full(ncol, inf)
    on = np.asarray(tank_on, dtype=bool)
    lower[S : S + n] = lo_soc
    upper[S : S + n] = cal.capacity_kwh
    upper[C : C + n] = cal.max_charge_kw * DT
    upper[D : D + n] = cal.max_discharge_kw * DT
    upper[U : U + n] = pv
    upper[G : G + n] = cal.grid_limit_kw * DT
    el = bo.element_kw * DT
    upper[B : B + n] = np.where(on, el, 0.0)
    in_week = np.zeros(n, dtype=bool)
    for pos, _, _ in weeks:
        in_week[pos] = True
    upper[L : L + n] = np.where(on & in_week, el, 0.0)
    upper[T : T + n] = cap
    upper[K : K + n] = np.where(on, inf, 0.0)
    if soc_terminal[0] == "equal":
        target = soc0 if soc_terminal[1] is None else soc_terminal[1]
        lower[S + n - 1] = upper[S + n - 1] = target
    elif soc_terminal[0] == "min":
        lower[S + n - 1] = max(lower[S + n - 1], soc_terminal[1])
    if tank_terminal == "equal":
        lower[T + n - 1] = upper[T + n - 1] = tank_end
    else:
        lower[T + n - 1] = tank_end

    rows, cols, vals, rlo, rup = [], [], [], [], []
    r = 0

    def add(entries, lo, hi):
        nonlocal r
        for c, v in entries:
            rows.append(r)
            cols.append(c)
            vals.append(v)
        rlo.append(lo)
        rup.append(hi)
        r += 1

    loss = bo.standing_loss_kw * DT
    limit = cal.inverter_ac_max_kw * DT
    for t in range(n):
        # grid balance: imp - exp - c + d - cur - B - L = base - pv
        add(
            [
                (G + t, 1.0),
                (E + t, -1.0),
                (C + t, -1.0),
                (D + t, 1.0),
                (U + t, -1.0),
                (B + t, -1.0),
                (L + t, -1.0),
            ],
            base[t] - pv[t],
            base[t] - pv[t],
        )
        # SoC: s_t - s_{t-1} - eff_c c_t + d_t / eff_d = 0 (s_-1 = soc0)
        e = [(S + t, 1.0), (C + t, -cal.eff_charge), (D + t, 1.0 / cal.eff_discharge)]
        rhs = 0.0
        if t:
            e.append((S + t - 1, -1.0))
        else:
            rhs = soc0
        add(e, rhs, rhs)
        # shared inverter AC port: -L <= pv - cur - c + d <= L
        add(
            [(C + t, -1.0), (D + t, 1.0), (U + t, -1.0)],
            -limit - pv[t],
            limit - pv[t],
        )
        # tank: T_t - T_{t-1} - cop B_t - cop_l... (legionella is not stored) - K_t
        e = [(T + t, 1.0), (B + t, -bo.cop), (K + t, -1.0)]
        rhs = -draw[t] - (loss if on[t] else 0.0)
        if t:
            e.append((T + t - 1, -1.0))
        else:
            rhs += tank0
        add(e, rhs, rhs)
        # boiler element power and shared grid headroom of the flex loads
        add([(B + t, 1.0), (L + t, 1.0)], -inf, el)
        add(
            [(B + t, 1.0), (L + t, 1.0)],
            -inf,
            max(0.0, cal.grid_limit_kw * DT - base[t]),
        )
    for w, (pos, need, required) in enumerate(weeks):
        e = [(L + p, 1.0) for p in pos]
        if required:
            add([*e, (W + w, 1.0)], need, need)
        else:
            add(e, -inf, need)
            upper[W + w] = 0.0
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = ncol, r
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = cost, lower, upper
    lp.row_lower_, lp.row_upper_ = np.array(rlo), np.array(rup)
    # column-wise matrix from COO
    order = np.lexsort((np.asarray(rows), np.asarray(cols)))
    ci, ri, vv = (
        np.asarray(cols)[order],
        np.asarray(rows)[order],
        np.asarray(vals)[order],
    )
    starts = np.searchsorted(ci, np.arange(ncol + 1)).astype(np.int32)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_ = starts
    lp.a_matrix_.index_ = ri.astype(np.int32)
    lp.a_matrix_.value_ = vv
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", 1)
    h.passModel(lp)
    h.run()
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        raise RuntimeError(f"joint LP not optimal: {h.getModelStatus()}")
    x = np.asarray(h.getSolution().col_value)
    sl = lambda o: x[o : o + n].tolist()  # noqa: E731
    return {
        "c": sl(C),
        "d": sl(D),
        "imp": sl(G),
        "exp": sl(E),
        "soc": sl(S),
        "cur": sl(U),
        "B": sl(B),
        "L": sl(L),
        "tank": sl(T),
        "K": sl(K),
    }


# ------------------------------------------------------------------ trace


@dataclass(slots=True)
class JointTrace:
    imp: list = field(default_factory=list)
    exp: list = field(default_factory=list)
    charge: list = field(default_factory=list)
    discharge: list = field(default_factory=list)
    soc: list = field(default_factory=list)
    curtail: list = field(default_factory=list)
    boiler: list = field(default_factory=list)  # heat-pump electricity (stored heat)
    leg: list = field(default_factory=list)  # legionella electricity
    tank: list = field(default_factory=list)  # thermal energy at quarter end
    short: list = field(default_factory=list)  # unmet comfort draw (thermal kWh)
    start_soc: float = 0.0
    tank_start: float = 0.0


def check_battery(tr, cal, reserve, pv):
    """Hard floor, capacity, reserve (never crossed downwards by a discharge)."""
    prev = tr.start_soc
    for s, d, lo in zip(tr.soc, tr.discharge, reserve, strict=True):
        assert s >= cal.floor_kwh - TOL and s <= cal.capacity_kwh + TOL, s
        if d > TOL:
            assert s >= min(lo, prev) - TOL, (s, lo, prev)
        prev = s
    st.check_ac_port(
        pv,
        st.MonthTrace(charge=tr.charge, discharge=tr.discharge, curtail=tr.curtail),
        cal,
    )


def check_flex(tr, spec, draw, tank_on, weeks_idx, boiler_meas, tol=1e-5):
    """Recompute the tank from the executed boiler energy; return the check figures."""
    bo = spec.boiler
    cap = bo.capacity_kwh_th
    e = tr.tank_start
    short = 0.0
    e_min, e_max = e, e
    for b, d, on in zip(tr.boiler, draw, tank_on, strict=True):
        e += bo.cop * b - d - (bo.standing_loss_kw * DT if on else 0.0)
        if e < 0:
            short += -e
            e = 0.0
        assert e <= cap + tol, "tank above its capacity"
        e_min, e_max = min(e_min, e), max(e_max, e)
        assert b <= bo.element_kw * DT + tol
    leg_short = 0.0
    weeks_done = 0
    for pos in weeks_idx.values():
        got = sum(tr.leg[i] for i in pos)
        weeks_done += got >= bo.legionella_kwh - 0.01
        leg_short += max(0.0, bo.legionella_kwh - got)
        assert got <= bo.legionella_kwh + 0.01, "legionella cycle done twice"
    return {
        "tank_end_th": e,
        "tank_min_th": e_min,
        "tank_max_th": e_max,
        "short_th": short,
        "leg_short": leg_short,
        "leg_weeks": len(weeks_idx),
        "leg_weeks_done": weeks_done,
    }


# ------------------------------------------------------------------ strategies


class Env:
    """The one timeline: truth series and the tariff pieces (built per process)."""

    def __init__(self, whole, spec, bundle):
        self.job = whole
        self.mc = rb.month_context(whole)
        self.cal = self.mc["cal"]
        self.spec = spec
        idx = whole["idx"]
        starts = [whole["starts"][i] for i in idx]
        assert all(
            b - a == timedelta(minutes=15) for a, b in itertools.pairwise(starts)
        ), "the timeline must be contiguous"
        self.starts = starts
        self.n = len(idx)
        self.pv = whole["pv"]
        boiler = [bundle[s].get("boiler_kwh", 0.0) for s in starts]
        ev = [bundle[s].get("ev_kwh", 0.0) for s in starts]
        assert not any(ev), "the bundle holds EV energy: the EV is not modelled here"
        self.boiler_meas = boiler
        self.base = [h - b for h, b in zip(whole["load"], boiler, strict=True)]
        # boiler counter above the house-load counter: base load clipped at 0
        self.clipped_kwh = sum(-v for v in self.base if v < 0)
        self.base = [max(0.0, v) for v in self.base]
        first = next((i for i, v in enumerate(boiler) if v > 0), self.n)
        self.tank_on = [i >= first for i in range(self.n)]
        self.problem = fl.build_problem(spec, starts, [0.0] * self.n, boiler, self.base)
        self.draw = self.problem.boiler_draw_th
        self.weeks = self.problem.weeks
        self.imp_p = self.mc["imp_p"]
        self.exp_p = self.mc["exp_p"]
        self.reserve = rc.reserve_array(
            self.cal, whole["starts"], idx, whole["winter_frac"], whole["winter_months"]
        )
        self.tank0 = spec.boiler.tank_start_frac * spec.boiler.capacity_kwh_th


def run_perfect_foresight(env: Env) -> JointTrace:
    cal = env.cal
    weeks = [(pos, env.spec.boiler.legionella_kwh, True) for pos in env.weeks.values()]
    sol = joint_lp(
        pv=env.pv,
        base=env.base,
        imp_p=env.imp_p,
        exp_p=env.exp_p,
        soc0=cal.start_soc_kwh,
        lo_soc=env.reserve,
        cal=cal,
        spec=env.spec,
        tank0=env.tank0,
        tank_end=env.tank0,
        tank_on=env.tank_on,
        draw=env.draw,
        weeks=weeks,
        soc_terminal=("equal", None),
        tank_terminal="equal",
    )
    tr = JointTrace(
        imp=sol["imp"],
        exp=sol["exp"],
        charge=sol["c"],
        discharge=sol["d"],
        soc=sol["soc"],
        curtail=sol["cur"],
        boiler=sol["B"],
        leg=sol["L"],
        tank=sol["tank"],
        start_soc=cal.start_soc_kwh,
        tank_start=env.tank0,
    )
    tr.short = sol["K"]
    return tr


def _price(bp, j):
    """Persistence for a quarter that is not published yet (never the real price)."""
    while j >= bp.visible and j >= QPD:
        j -= QPD
    j = min(j, bp.visible - 1)
    return bp.import_price(j), bp.export_price(j)


def _fc(series, k, t, days):
    """Mean of the same quarter on the previous ``days`` days, measured before t."""
    first = (k - t) // QPD + 1
    vals = [
        series[j] for d in range(first, first + days) if 0 <= (j := k - QPD * d) < t
    ]
    return sum(vals) / len(vals) if vals else 0.0


def run_causal(
    env: Env, horizon_h=48, cadence_q=4, hard_end=True
) -> tuple[JointTrace, dict]:
    """Rolling-horizon joint strategy.

    ``hard_end``: every re-plan whose horizon reaches the trace end constrains
    SoC(trace end) = the start SoC (and the tank end = its start), and re-plans
    every quarter from then on. Equality is tried first; only if the LP is
    infeasible the tank end, then the SoC end, is relaxed to ``>=`` (counted in
    ``fallbacks``). Without ``hard_end`` the end state is valued (slope) instead.
    """
    cal, bo = env.cal, env.spec.boiler
    view, n = env.mc["view"], env.n
    cap, el = bo.capacity_kwh_th, bo.element_kw * DT
    loss = bo.standing_loss_kw * DT
    week_of = {}
    for key, pos in env.weeks.items():
        for i in pos:
            week_of[i] = key
    leg_done = dict.fromkeys(env.weeks, 0.0)
    tr = JointTrace(start_soc=cal.start_soc_kwh, tank_start=env.tank0)
    soc, tank = cal.start_soc_kwh, env.tank0
    st.check_soc(soc, cal)
    plan, t0, replans = None, 0, 0
    fallbacks = {
        "soc_equal_tank_equal": 0,
        "soc_equal_tank_min": 0,
        "soc_min_tank_min": 0,
    }
    hi, limit = cal.capacity_kwh, cal.inverter_ac_max_kw * DT
    for t in range(n):
        final = hard_end and t + horizon_h * 4 >= n  # horizon reaches the trace end
        if (
            plan is None
            or t - t0 >= (1 if final else cadence_q)
            or t - t0 >= len(plan["c"])
        ):
            steps = min(horizon_h * 4, n - t)
            ks = range(t, t + steps)
            bp = view.bind(env.job["idx"][t])

            pr = [_price(bp, env.job["idx"][k]) for k in ks]
            imps = [p[0] for p in pr]
            pv_fc = [_fc(env.pv, k, t, 3) for k in ks]
            base_fc = [
                min(_fc(env.base, k, t, 7), cal.grid_limit_kw * DT + p)
                for k, p in zip(ks, pv_fc, strict=True)
            ]
            draw_fc = [_fc(env.draw, k, t, 7) if env.tank_on[k] else 0.0 for k in ks]
            end = t + steps
            weeks = []
            for key, pos in env.weeks.items():
                inside = [i - t for i in pos if t <= i < end]
                need = bo.legionella_kwh - leg_done[key]
                if inside and need > 1e-9:
                    weeks.append((inside, need, pos[-1] < end))
            trailing = [
                bp.import_price(env.job["idx"][j])
                for j in range(max(0, t - 7 * QPD), t)
            ] or imps
            ranked = sorted(imps)
            q25 = ranked[max(1, math.ceil(0.25 * len(ranked))) - 1]
            slope = (
                max(0.0, min(q25, sum(trailing) / len(trailing))) * cal.eff_discharge
            )
            if end == n and not hard_end:  # end state valued as the year-end adjustment
                past = [bp.import_price(env.job["idx"][j]) for j in range(t)] or imps
                slope = sum(past) / len(past)
            try:
                if end == n and hard_end:
                    plan, mode = _plan_hard_end(
                        env, soc, tank, ks, pv_fc, base_fc, pr, draw_fc, weeks
                    )
                    fallbacks[mode] += 1
                else:
                    plan = _plan(
                        env, soc, tank, ks, pv_fc, base_fc, pr, draw_fc, weeks, slope
                    )
            except RuntimeError as exc:
                raise RuntimeError(
                    f"{exc} at quarter {t} (soc {soc}, tank {tank})"
                ) from exc
            t0 = t
            replans += 1
        o = t - t0
        if t % 4000 == 0:
            print(f"causal quarter {t}/{n}", file=sys.stderr, flush=True)
        on = env.tank_on[t]
        lo = env.reserve[t]
        # --- boiler / legionella (physical tank, real heat draw)
        b = lg = 0.0
        key = week_of.get(t)
        if on:
            if key is not None:
                lg = min(plan["L"][o], el, bo.legionella_kwh - leg_done[key])
                lg = max(0.0, lg)
            b = min(
                max(plan["B"][o], 0.0),
                el - lg,
                (cap - tank + env.draw[t] + loss) / bo.cop,
            )
            b = max(b, 0.0)
            after = tank + bo.cop * b - env.draw[t] - loss
            if after < 0:  # reflex: never plan on an empty tank
                extra = min(-after / bo.cop, el - lg - b)
                b += extra
                after = tank + bo.cop * b - env.draw[t] - loss
            short = max(0.0, -after)
            tank = max(0.0, after)
            if key is not None:
                leg_done[key] += lg
        else:
            short = 0.0
        # --- battery (physics of run_continuous.simulate_timevar)
        want_c, want_d = plan["c"][o], plan["d"][o]
        c = min(max(want_c, 0.0), cal.max_charge_kw * DT, (hi - soc) / cal.eff_charge)
        d = min(
            max(want_d, 0.0),
            cal.max_discharge_kw * DT,
            max(soc - lo, 0.0) * cal.eff_discharge,
        )
        if c > 0 and d > 0:
            c, d = (c, 0.0) if want_c >= want_d else (0.0, d)
        p = env.pv[t]
        net = p - c + d
        if net > limit:
            d = max(0.0, d - (net - limit))
            net = p - c + d
        cur = max(0.0, net - limit)
        if -net > limit:
            c = max(0.0, c - (-net - limit))
        soc += cal.eff_charge * c - d / cal.eff_discharge
        grid = env.base[t] + b + lg - p + cur + c - d
        if grid > cal.grid_limit_kw * DT and c > 0:  # grid charging yields to the limit
            c_cut = min(c, grid - cal.grid_limit_kw * DT)
            c -= c_cut
            soc -= cal.eff_charge * c_cut
            grid -= c_cut
        tr.curtail.append(cur)
        tr.imp.append(max(grid, 0.0))
        tr.exp.append(max(-grid, 0.0))
        tr.charge.append(c)
        tr.discharge.append(d)
        tr.soc.append(soc)
        tr.boiler.append(b)
        tr.leg.append(lg)
        tr.tank.append(tank)
        tr.short.append(short)
    return tr, {"replans": replans, "fallbacks": fallbacks}


def _plan_hard_end(env, soc, tank, ks, pv_fc, base_fc, pr, draw_fc, weeks):
    """Plan to the trace end with SoC = start SoC (relaxed only if infeasible)."""
    target = env.cal.start_soc_kwh
    tries = (
        ("soc_equal_tank_equal", ("equal", target), "equal"),
        ("soc_equal_tank_min", ("equal", target), "min"),
        ("soc_min_tank_min", ("min", target), "min"),
    )
    for mode, soc_t, tank_t in tries:
        try:
            return _plan(
                env,
                soc,
                tank,
                ks,
                pv_fc,
                base_fc,
                pr,
                draw_fc,
                weeks,
                None,
                soc_t,
                tank_t,
            ), mode
        except RuntimeError:
            continue
    raise RuntimeError("no feasible end-state plan")


def _plan(
    env,
    soc,
    tank,
    ks,
    pv_fc,
    base_fc,
    pr,
    draw_fc,
    weeks,
    slope,
    soc_terminal=None,
    tank_terminal="min",
):
    return joint_lp(
        pv=pv_fc,
        base=base_fc,
        imp_p=[p[0] for p in pr],
        exp_p=[p[1] for p in pr],
        soc0=soc,
        lo_soc=[min(env.reserve[k], soc) for k in ks],
        cal=env.cal,
        spec=env.spec,
        tank0=tank,
        tank_end=env.tank0,
        tank_on=[env.tank_on[k] for k in ks],
        draw=draw_fc,
        weeks=weeks,
        soc_terminal=soc_terminal or ("slope", slope),
        tank_terminal=tank_terminal,
    )


def _run(args):
    name, whole, spec, bundle, hard_end = args
    t0 = time.time()
    env = Env(whole, spec, bundle)
    meta = {"replans": 0, "fallbacks": {}}
    if name == "J_causal":
        tr, meta = run_causal(env, hard_end=hard_end)
    else:
        tr = run_perfect_foresight(env)
    check_battery(tr, env.cal, env.reserve, env.pv)
    fx = check_flex(tr, spec, env.draw, env.tank_on, env.weeks, env.boiler_meas)
    return name, tr, fx, meta, time.time() - t0


# ------------------------------------------------------------------ reporting


def _slice(tr, a, b, start_soc):
    return JointTrace(
        imp=tr.imp[a:b],
        exp=tr.exp[a:b],
        charge=tr.charge[a:b],
        discharge=tr.discharge[a:b],
        soc=tr.soc[a:b],
        curtail=tr.curtail[a:b],
        boiler=tr.boiler[a:b],
        leg=tr.leg[a:b],
        tank=tr.tank[a:b],
        short=tr.short[a:b],
        start_soc=start_soc,
    )


def joint_row(tr, a, b, env, mc, spec, name):
    """strategy_row of the runner plus the joint figures of quarters ``a:b``."""
    cal = mc["cal"]
    row = rb.strategy_row(
        tr,
        cal,
        mc["t27"],
        mc["prices"],
        mc["fixed_eur"],
        mc["avg_import"],
        mc["tax_rate_incl_vat"],
        mc["tax_reduction_eur"],
    )
    pr = mc["prices"]
    row["import_cost_eur"] = sum(
        i * p.import_price for i, p in zip(tr.imp, pr, strict=True)
    )
    row["export_revenue_eur"] = sum(
        e * p.export_price for e, p in zip(tr.exp, pr, strict=True)
    )
    # wear as production prices it: rate per DC kWh discharged (the runner's
    # strategy_row halves DC charged + DC discharged)
    wear = cal.wear_eur_per_dc_kwh * sum(tr.discharge) / cal.eff_discharge
    row["total_cost_eur"] += wear - row["wear_eur"]
    row["wear_eur"] = wear
    row["net_cost_eur"] = row["total_cost_eur"]
    row["battery_loss_kwh"] = sum(tr.charge) * (1 - cal.eff_charge) + sum(
        tr.discharge
    ) * (1 / cal.eff_discharge - 1)
    flex = [x + y for x, y in zip(tr.boiler, tr.leg, strict=True)]
    meas = env.boiler_meas[a:b]
    row["flexible_shifted_kwh"] = sum(
        max(0.0, f - m) for f, m in zip(flex, meas, strict=True)
    )
    row["boiler_kwh"] = sum(flex)
    row["boiler_measured_kwh"] = sum(meas)
    row["comfort_shortfall_kwh_th"] = sum(tr.short)
    row["tank_start_th"] = tr.tank_start
    row["tank_end_th"] = tr.tank[-1] if tr.tank else tr.tank_start
    row["tank_min_th"] = min(tr.tank) if tr.tank else tr.tank_start
    row["tank_max_th"] = max(tr.tank) if tr.tank else tr.tank_start
    tank_val = (
        (row["tank_end_th"] - row["tank_start_th"]) / spec.boiler.cop * mc["avg_import"]
    )
    row["tank_residual_value_eur"] = tank_val
    row["adjusted_cost_eur"] = (
        row["total_cost_eur"] - row["residual_value_eur"] - tank_val
    )
    return row


SUM_KEYS = (
    *rb.SUM_KEYS,
    "import_cost_eur",
    "export_revenue_eur",
    "net_cost_eur",
    "battery_loss_kwh",
    "flexible_shifted_kwh",
    "boiler_kwh",
    "boiler_measured_kwh",
    "comfort_shortfall_kwh_th",
    "tank_residual_value_eur",
)


def _agg(months, pick, names):
    chosen = [m for m in months if pick(m)]
    out = {}
    for n in names:
        a = {k: sum(m["strategies"][n][k] for m in chosen) for k in SUM_KEYS}
        a["min_soc_kwh"] = min(
            (m["strategies"][n]["min_soc_kwh"] for m in chosen), default=None
        )
        a["months"] = len(chosen)
        out[n] = a
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help="default $BENCH_CALIBRATION")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--only", default=",".join(NAMES))
    ap.add_argument(
        "--end-condition",
        choices=("hard", "value"),
        default="hard",
        help="hard: SoC(trace end) = start SoC in the causal planner (official);"
        " value: end state valued by a terminal slope (previous run)",
    )
    ap.add_argument("--price-known-hour", type=int, default=13)
    args = ap.parse_args(argv)
    out = Path(args.out)
    privacy.check_out_path(out)
    # the canonical file only, read from outside git (sha256 checked)
    cal_path = cs.canonical(args.calibration)
    cal = st.load_calibration(cal_path)
    winter_frac, winter_months = rc.winter_rule(cal_path)
    spec = fl.load_flex_spec(cal_path)
    bundle = rb.read_bundle(Path(args.bundle))
    p_starts, p_market = rb.read_prices(Path(args.prices))
    month_jobs = rb.build_jobs(
        bundle, p_starts, p_market, cal, None, args.price_known_hour
    )
    whole = dict(month_jobs[0])
    whole["idx"] = [i for j in month_jobs for i in j["idx"]]
    whole["load"] = [x for j in month_jobs for x in j["load"]]
    whole["pv"] = [x for j in month_jobs for x in j["pv"]]
    whole["winter_frac"], whole["winter_months"] = winter_frac, winter_months
    assert whole["idx"] == sorted(whole["idx"])
    names = args.only.split(",")
    # one process per strategy; the bundle subset the workers need only
    sub = {p_starts[i]: bundle[p_starts[i]] for i in whole["idx"]}
    with ProcessPoolExecutor(max_workers=len(names)) as pool:
        done = list(
            pool.map(
                _run,
                [(n, whole, spec, sub, args.end_condition == "hard") for n in names],
            )
        )
    traces = {n: t for n, t, *_ in done}
    checks = {n: fx for n, _, fx, *_ in done}
    meta = {n: m for n, _, _, m, _ in done}
    runtimes = {n: round(s, 1) for n, *_, s in done}
    env = Env(whole, spec, sub)

    months, pos = [], 0
    soc_in = {n: traces[n].start_soc for n in names}
    tank_in = {n: traces[n].tank_start for n in names}
    for job in month_jobs:
        n_q = len(job["idx"])
        mc = rb.month_context(job)
        rows = {}
        for n in names:
            tr = _slice(traces[n], pos, pos + n_q, soc_in[n])
            tr.tank_start = tank_in[n]
            rows[n] = joint_row(tr, pos, pos + n_q, env, mc, spec, n)
            soc_in[n] = tr.soc[-1]
            tank_in[n] = tr.tank[-1]
        pos += n_q
        expected = st.month_quarters(job["month"], cal.tz)
        months.append(
            {
                "month": job["month"],
                "avg_import_price_eur_kwh": mc["avg_import"],
                "strategies": rows,
                "quarters_simulated": n_q,
                "quarters_missing": expected - n_q,
                "complete": expected == n_q,
                "house_kwh": sum(job["load"]),
                "pv_kwh": sum(job["pv"]),
                "modelled_quarters": job["modelled_quarters"],
                "modelled": job["modelled_quarters"] > 0,
            }
        )
    assert pos == env.n
    mc = rb.month_context(whole)
    totals = {}
    for n in names:
        row = joint_row(traces[n], 0, env.n, env, mc, spec, n)
        row.update(
            {
                "avg_import_price_eur_kwh": mc["avg_import"],
                "tank_residual_kwh_th": row["tank_end_th"] - row["tank_start_th"],
                "replans": meta[n]["replans"],
                "terminal_fallbacks": meta[n]["fallbacks"],
                "runtime_s": runtimes[n],
                "tank_capacity_th": spec.boiler.capacity_kwh_th,
                "legionella_weeks_done": checks[n]["leg_weeks_done"],
                "legionella_weeks": checks[n]["leg_weeks"],
                "legionella_shortfall_kwh": checks[n]["leg_short"],
            }
        )
        totals[n] = row
    results = {
        "schema_version": rb.SCHEMA_VERSION,
        "tariff_regime": "2027",
        **rc.calibration_identity(cal_path),
        "strategies": {
            "J_causal": {
                "label": "joint battery + boiler, causal forecasts (rolling 48 h LP)",
                "theoretical": False,
                "causal": True,
            },
            "J_perfect_foresight_theoretical": {
                "label": "joint, perfect foresight, one year LP (THEORETICAL)",
                "theoretical": True,
                "causal": False,
            },
        },
        "assumptions": {
            # fractions only: absolute battery and grid values, efficiency and wear
            # are installation data (D-0488); calibration_sha256 identifies them
            "reserve_frac_winter": winter_frac,
            "reserve_frac_other": cal.reserve_frac,
            "floor_frac": cal.floor_frac,
            "start_soc_frac": cal.start_soc_frac,
            "wear_convention": "wear_eur_per_dc_kwh x DC kWh discharged (production)",
            "price_known_until_hour": args.price_known_hour,
            "ev_modelled": False,
            "end_condition": args.end_condition,
            "base_clipped_kwh": env.clipped_kwh,
            "boiler_from": next(
                (
                    s.astimezone(cal.tz).date().isoformat()
                    for s, v in zip(env.starts, env.tank_on, strict=True)
                    if v
                ),
                None,
            ),
            "flex": {
                "tank_capacity_th": spec.boiler.capacity_kwh_th,
                "tank_start_th": env.tank0,
                "legionella_kwh": spec.boiler.legionella_kwh,
            },
        },
        "monthly": months,
        "annual": {
            "measured_only": _agg(
                months, lambda m: m["complete"] and not m["modelled"], names
            ),
            "modelled": _agg(months, lambda m: m["complete"] and m["modelled"], names),
            "full_year": _agg(months, lambda m: m["complete"], names),
            "totals": totals,
        },
    }
    privacy.check_sim_output(results)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(
        json.dumps(
            {
                n: {
                    k: totals[n][k]
                    for k in (
                        "total_cost_eur",
                        "adjusted_cost_eur",
                        "import_kwh",
                        "export_kwh",
                        "end_soc_kwh",
                        "comfort_shortfall_kwh_th",
                        "runtime_s",
                    )
                }
                for n in names
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
