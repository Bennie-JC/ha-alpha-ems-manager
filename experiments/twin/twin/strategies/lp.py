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

Grid exclusivity: in steps with import price < export price (never otherwise profitable)
one binary per step makes import and export mutually exclusive (big-M = grid flow the
balance can need); without it simultaneous import and export is an unbounded gain. Other
steps are unchanged.

Efficiency per power band: the LP uses ONE constant efficiency per direction (the
top band, or the mean over bands, see ``BatteryParams.lp_efficiency``) because the
band curve is convex in the stored-energy sense, which a plain LP would exploit in
the wrong order. The simulator re-evaluates the schedule with the true bands, so
reported results are always the real-model outcome.

``eff_mode='bands'`` (MILP, ``binary=True`` required) models the real power-dependent
bands: per step at most one band binary (charge or discharge) is on and the power lies
in that band's half-open ``(lo, hi]`` interval, accounted at the band's efficiency (open
edge = ``lo + 1e-6`` kW).

Shared inverter limit (``battery.inverter_ac_kw = L``, DC-coupled hybrid): a curtailment
variable ``cur`` in [0, pv] enters the balance (``imp - exp = load + standby - (pv -
cur) + c - d``) and the AC port ``pv - cur - c + d`` is held within +-L: ``pv - L <= c -
d + cur <= pv + L``. This limits discharge to the room PV leaves, grid charging to ``pv
+ L`` and makes PV above that clipped (``cur``), exactly the rules the simulator
enforces.

Net metering (2026 scenario): variable ``nm_t <= exp_t`` with
``sum(nm in year) <= sum(imp in year) + room`` and credit
``(p_imp_t - p_exp_t) * nm_t``. ``room`` is ``tariff.ytd_netting_room_kwh`` for the
first year of a solve that starts at the frame's first step, 0 otherwise. The
simulator settles chronologically per quarter (``TariffParams.net_metering_credit``):
an export only nets against the year-to-date headroom
``max(0, ytd_import - ytd_export)`` before it, and every export (netted or not)
consumes that room. The yearly cap ignores the order of imports and exports and lets
the LP pick the most valuable exports to net, so it is optimistic against the
simulator and, in 2026, no longer a true lower bound.

``chronological_netting=True`` (off by default) models the settlement exactly:
headroom ``R_t = R_{t-1} + imp_t - exp_t`` per year (first year from ``room``),
``nm_t = min(exp_t, max(0, R_{t-1}))`` via one binary per step for ``max(0, R)``,
plus import/export exclusivity binaries in every step (a wash import + export would
otherwise net against the room). The credit then equals the settled credit of the
LP's own flows (``info["netting_credit_eur"]``). Rows from ``NETTING_ENDS_YEAR`` earn
nothing. It is a MILP: on a week it is orders of magnitude slower than the LP, hence
opt-in, with the solver ``time_limit_s`` as the cap (the incumbent is feasible, so
the credit identity holds even then). Remaining simplifications: a rolling window
after the first starts with room 0 (the headroom built before it is not carried), and
the plan is settled on the simulator's band efficiencies, not the LP's constant ones.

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
from ..tariff import NETTING_ENDS_YEAR, TariffParams
from .base import Strategy


def _csc(rows, cols, vals, ncol):
    rows, cols, vals = (np.concatenate(x) for x in (rows, cols, vals))
    order = np.lexsort((rows, cols))
    start = np.concatenate([[0], np.cumsum(np.bincount(cols, minlength=ncol))])
    return (
        start.astype(np.int32),
        rows[order].astype(np.int32),
        vals[order].astype(float),
    )


TIEBREAK_EUR = (
    1e-7  # objective weight per kW-step on charge, discharge and curtailment columns
)


def _add_chrono_rows(mats, nrow, cols, neg_gain, years, net, battery, room_kw):
    """Rows of the chronological netting room; returns the new row count.

    The simulator settles quarter t as ``nm_t = min(exp_t, max(0, R_{t-1}))`` with the
    year-to-date headroom ``R_t = R_{t-1} + imp_t - exp_t`` (reset to 0 each year, the
    first year starting at ``room_kw``). All exports consume room, netted or not.
    ``PM = max(0, RM)`` takes one binary per step (``PM <= RM + M(1-PB)``,
    ``PM <= M*PB``), ``nm <= min(exp, PM_prev)``, and where netting costs money
    (``p_imp < p_exp``) a second binary forces ``nm`` up to that min as well.
    Rows from ``NETTING_ENDS_YEAR`` on earn no credit (``nm = 0``).
    """
    r, c_, v, rlo, rup, upper = mats
    NM, RM, PM, PB, QB = (cols[k] for k in ("NM", "RM", "PM", "PB", "QB"))
    IMP, EXP = cols["IMP"], cols["EXP"]
    n = len(NM)
    inf = highspy.kHighsInf
    t = np.arange(n)
    first = np.concatenate([[True], years[1:] != years[:-1]])
    start = np.where(first, 0.0, np.nan)
    start[0] = room_kw
    # R_t - R_{t-1} - imp_t + exp_t = start_t (year starts) or 0
    r += [nrow + t, nrow + t, nrow + t]
    c_ += [RM, IMP, EXP]
    v += [np.ones(n), -np.ones(n), np.ones(n)]
    sub = t[~first]
    r.append(nrow + sub), c_.append(RM[sub - 1]), v.append(-np.ones(len(sub)))
    rlo.append(np.where(first, start, 0.0)), rup.append(np.where(first, start, 0.0))
    nrow += n
    # big-M: |R| can never exceed the start room plus the grid flow the balance allows
    m_imp = np.maximum(-net, 0.0) + battery.max_charge_kw
    m_exp = np.maximum(net, 0.0) + battery.max_discharge_kw
    big = room_kw + np.cumsum(m_imp + m_exp) + 1.0
    # PM >= RM, PM <= RM + M(1-PB), PM <= M*PB (PM >= 0 is the column bound)
    for cc, vals, lo, hi in (
        ([PM, RM], [1.0, -1.0], 0.0, inf),
        ([PM, RM, PB], [1.0, -1.0, big], -inf, big),
        ([PM, PB], [1.0, -big], -inf, 0.0),
    ):
        for col, val in zip(cc, vals, strict=True):
            r.append(nrow + t), c_.append(col)
            v.append(np.broadcast_to(np.asarray(val, float), (n,)).copy())
        rlo.append(np.full(n, lo)), rup.append(np.full(n, hi))
        nrow += n
    # nm_t <= exp_t ; nm_t <= PM_{t-1} (the start room at year starts)
    r += [nrow + t, nrow + t]
    c_ += [NM, EXP]
    v += [np.ones(n), -np.ones(n)]
    rlo.append(np.full(n, -inf)), rup.append(np.zeros(n))
    nrow += n
    upper[NM] = np.where(first, start, inf)
    upper[NM[years >= NETTING_ENDS_YEAR]] = 0.0
    if len(sub):
        r += [nrow + np.arange(len(sub))] * 2
        c_ += [NM[sub], PM[sub - 1]]
        v += [np.ones(len(sub)), -np.ones(len(sub))]
        rlo.append(np.full(len(sub), -inf)), rup.append(np.zeros(len(sub)))
        nrow += len(sub)
    # where netting costs money the solver would net less: force nm up to the min.
    # nm >= exp - M*q ; nm >= PM_prev - M*(1-q)  (PM_prev is the start at year starts)
    for k, s_ in enumerate(neg_gain):
        if years[s_] >= NETTING_ENDS_YEAR:
            continue
        m = big[s_] + m_exp[s_]
        prev = room_kw if first[s_] else None
        r += [[nrow]] * 3
        c_ += [[NM[s_]], [EXP[s_]], [QB[k]]]
        v += [[1.0], [-1.0], [m]]
        rlo.append(np.array([0.0])), rup.append(np.array([inf]))
        nrow += 1
        r += [[nrow]] * (3 if prev is None else 2)
        if prev is None:
            c_ += [[NM[s_]], [PM[s_ - 1]], [QB[k]]]
            v += [[1.0], [-1.0], [-m]]
            rlo.append(np.array([-m])), rup.append(np.array([inf]))
        else:
            c_ += [[NM[s_]], [QB[k]]]
            v += [[1.0], [-m]]
            rlo.append(np.array([prev - m])), rup.append(np.array([inf]))
        nrow += 1
    return nrow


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
    mip_gap: float | None = None,
    netting_room_kwh: float = 0.0,
    chronological_netting: bool = False,
):
    """Solve the LP/MILP over arrays of equal length. Returns (c, d, info dict).

    ``netting_room_kwh`` raises the first year's netting cap by the headroom built up
    before these arrays (see ``TariffParams.ytd_netting_room_kwh``).

    ``chronological_netting=True`` (MILP, binaries per step) models the simulator's
    quarter-by-quarter settlement exactly instead of the yearly cap; see the module
    docstring.

    ``eff_mode='bands'`` (MILP only) lets each step charge or discharge in exactly
    one power band at that band's efficiency, with the simulator's half-open band
    edges ``(lo, hi]``.
    """
    bands_mode = eff_mode == "bands"
    if bands_mode and not binary:
        raise ValueError("eff_mode='bands' requires the MILP path (binary=True)")
    n = len(load)
    sb = battery.standby_kw if standby_kw is None else standby_kw
    eff_c, eff_d = battery.lp_efficiency("top" if bands_mode else eff_mode)
    soc0 = min(max(soc0, battery.soc_min_kwh), battery.soc_max_kwh)
    term = soc0 if terminal_soc is None else terminal_soc
    if (
        terminal_value is not None
    ):  # soft terminal: stored energy is valued, no hard constraint
        term = battery.soc_min_kwh
    netting = tariff.net_metering
    C, D, IMP, EXP, SOC = (np.arange(n) + k * n for k in range(5))
    col = 5 * n
    NM = np.arange(n) + col if netting else None
    col += n if netting else 0
    limit = battery.inverter_ac_kw
    CUR = np.arange(n) + col if limit is not None else None
    col += n if limit is not None else 0
    Z = np.arange(n) + col if binary and not bands_mode else None
    col += n if Z is not None else 0
    # band columns per direction: (power cols, binary cols, lo, hi, eff)
    cbands, dbands, bin_cols = [], [], []
    if bands_mode:
        for target, spec, pmax in (
            (cbands, battery.charge_eff_bands, battery.max_charge_kw),
            (dbands, battery.discharge_eff_bands, battery.max_discharge_kw),
        ):
            lo = 0.0
            for hi_edge, eff in spec:
                if lo >= pmax:
                    break
                hi = min(hi_edge, pmax)
                if hi > lo:
                    target.append(
                        (np.arange(n) + col, np.arange(n) + col + n, lo, hi, eff)
                    )
                    bin_cols.append(target[-1][1])
                    col += 2 * n
                lo = hi_edge
    # grid exclusivity: only in steps where importing is cheaper than exporting is
    # simultaneous import and export ever profitable (and then unbounded), so only
    # those steps get a binary
    gsteps = np.flatnonzero(np.asarray(p_imp, float) < np.asarray(p_exp, float))
    if netting and chronological_netting:
        # chronological room: a wash import + export in the same step would net
        # against the room in the LP, while the simulator settles only the net flow
        gsteps = np.arange(n)
    GB = np.arange(len(gsteps)) + col
    col += len(gsteps)
    chrono = bool(netting and chronological_netting)
    if chrono:
        # RM: year-to-date headroom after the step (free, kW-steps), PM = max(0, RM),
        # PB: binary (RM > 0), QB: binary for steps where netting costs money
        RM = np.arange(n) + col
        PM = np.arange(n) + col + n
        PB = np.arange(n) + col + 2 * n
        col += 3 * n
        neg_gain = np.flatnonzero(np.asarray(p_imp, float) < np.asarray(p_exp, float))
        QB = np.arange(len(neg_gain)) + col
        col += len(neg_gain)
    ncol = col
    # (columns, efficiency) pairs used by every row that touches charge /
    # discharge power
    ccols = [(b[0], b[4]) for b in cbands] if bands_mode else [(C, eff_c)]
    dcols = [(b[0], b[4]) for b in dbands] if bands_mode else [(D, eff_d)]

    cost = np.zeros(ncol)
    lower = np.zeros(ncol)
    upper = np.full(ncol, highspy.kHighsInf)
    for cols, _ in ccols:
        cost[cols] = 1e-7  # tie-break: avoid pointless tiny cycling
    for cols, e in dcols:
        cost[cols] = DT_H * battery.degradation_eur_kwh / e + 1e-7
    cost[IMP] = DT_H * p_imp
    cost[EXP] = -DT_H * p_exp
    if bands_mode:
        upper[C], upper[D] = (
            0.0,
            0.0,
        )  # plain columns unused: the band columns carry the power
        for b in (*cbands, *dbands):
            upper[b[0]] = b[3]
            upper[b[1]] = 1.0
    else:
        upper[C], upper[D] = battery.max_charge_kw, battery.max_discharge_kw
    lower[SOC], upper[SOC] = battery.soc_min_kwh, battery.soc_max_kwh
    lower[SOC[-1]] = min(max(term, battery.soc_min_kwh), battery.soc_max_kwh)
    if terminal_value is not None:
        cost[SOC[-1]] -= terminal_value  # EUR per DC kWh left in the battery
    if netting:
        cost[NM] = -DT_H * (p_imp - p_exp)
    if chrono:
        lower[RM] = -highspy.kHighsInf
        upper[PB] = 1.0
        upper[QB] = 1.0
    if limit is not None:
        cost[CUR] = 1e-7  # tie-break: only curtail when it is needed or pays
        upper[CUR] = np.asarray(pv, float)
    if Z is not None:
        upper[Z] = 1.0
    upper[GB] = 1.0

    r, c_, v, rlo, rup = [], [], [], [], []
    t = np.arange(n)
    # balance rows 0..n-1:  c - d - imp + exp = pv - load - sb
    for cols, val in (
        *[(x, 1.0) for x, _ in ccols],
        *[(x, -1.0) for x, _ in dcols],
        (IMP, -1.0),
        (EXP, 1.0),
    ):
        r.append(t), c_.append(cols), v.append(np.full(n, val))
    if limit is not None:
        r.append(t), c_.append(CUR), v.append(np.ones(n))
    rhs = pv - load - sb
    rlo.append(rhs), rup.append(rhs)
    # soc rows n..2n-1:  soc_t - soc_{t-1} - eff_c*dt*c + dt/eff_d*d = (soc0 if t==0)
    r.append(n + t), c_.append(SOC), v.append(np.ones(n))
    for cols, e in ccols:
        r.append(n + t), c_.append(cols), v.append(np.full(n, -e * DT_H))
    for cols, e in dcols:
        r.append(n + t), c_.append(cols), v.append(np.full(n, DT_H / e))
    r.append(n + t[1:]), c_.append(SOC[:-1]), v.append(-np.ones(n - 1))
    rhs = np.zeros(n)
    rhs[0] = soc0
    rlo.append(rhs), rup.append(rhs)
    nrow = 2 * n
    if limit is not None:  # pv - L <= c - d + cur <= pv + L
        for cols, val in (
            *[(x, 1.0) for x, _ in ccols],
            *[(x, -1.0) for x, _ in dcols],
            (CUR, 1.0),
        ):
            r.append(nrow + t), c_.append(cols), v.append(np.full(n, val))
        (
            rlo.append(np.asarray(pv, float) - limit),
            rup.append(np.asarray(pv, float) + limit),
        )
        nrow += n
    if netting and not chrono:
        r.append(nrow + t), c_.append(NM), v.append(np.ones(n))  # nm - exp <= 0
        r.append(nrow + t), c_.append(EXP), v.append(-np.ones(n))
        rlo.append(np.full(n, -highspy.kHighsInf)), rup.append(np.zeros(n))
        nrow += n
        uniq, gid = np.unique(
            np.asarray(years), return_inverse=True
        )  # sum nm - sum imp <= 0
        r += [nrow + gid, nrow + gid]
        c_ += [NM, IMP]
        v += [np.ones(n), -np.ones(n)]
        cap = np.zeros(len(uniq))
        cap[0] = max(0.0, netting_room_kwh) / DT_H  # kWh -> kW-steps, first year only
        rlo.append(np.full(len(uniq), -highspy.kHighsInf)), rup.append(cap)
        nrow += len(uniq)
    if chrono:
        nrow = _add_chrono_rows(
            (r, c_, v, rlo, rup, upper),
            nrow,
            {"NM": NM, "RM": RM, "PM": PM, "PB": PB, "QB": QB, "IMP": IMP, "EXP": EXP},
            neg_gain,
            np.asarray(years),
            np.asarray(pv, float) - np.asarray(load, float) - sb,
            battery,
            max(0.0, netting_room_kwh) / DT_H,
        )
    if bands_mode:
        eps = 1e-6  # kW: reproduces the simulator's open lower band edge
        inf = highspy.kHighsInf
        for cols, ybin, lo, hi, _e in (*cbands, *dbands):
            r += [nrow + t, nrow + t]  # P_k - hi*y_k <= 0
            c_ += [cols, ybin]
            v += [np.ones(n), np.full(n, -hi)]
            rlo.append(np.full(n, -inf)), rup.append(np.zeros(n))
            nrow += n
            if lo > 0:
                r += [nrow + t, nrow + t]  # P_k - (lo+eps)*y_k >= 0
                c_ += [cols, ybin]
                v += [np.ones(n), np.full(n, -(lo + eps))]
                rlo.append(np.zeros(n)), rup.append(np.full(n, inf))
                nrow += n
        for ybin in bin_cols:  # at most one band (either direction) per step
            r.append(nrow + t), c_.append(ybin), v.append(np.ones(n))
        rlo.append(np.full(n, -inf)), rup.append(np.ones(n))
        nrow += n
    elif binary:
        r += [nrow + t, nrow + t]  # c - Pc*z <= 0
        c_ += [C, Z]
        v += [np.ones(n), np.full(n, -battery.max_charge_kw)]
        rlo.append(np.full(n, -highspy.kHighsInf)), rup.append(np.zeros(n))
        nrow += n
        r += [nrow + t, nrow + t]  # d + Pd*z <= Pd
        c_ += [D, Z]
        v += [np.ones(n), np.full(n, battery.max_discharge_kw)]
        (
            rlo.append(np.full(n, -highspy.kHighsInf)),
            rup.append(np.full(n, battery.max_discharge_kw)),
        )
        nrow += n
    # imp <= Mi*g, exp <= Me*(1-g): big-M = the largest grid flow the balance can need
    if len(gsteps):
        g = len(gsteps)
        pc, pd = battery.max_charge_kw, battery.max_discharge_kw
        net = np.asarray(pv, float)[gsteps] - np.asarray(load, float)[gsteps] - sb
        m_imp, m_exp = np.maximum(-net, 0.0) + pc, np.maximum(net, 0.0) + pd
        gi = np.arange(g)
        r += [nrow + gi, nrow + gi]  # imp - Mi*g <= 0
        c_ += [IMP[gsteps], GB]
        v += [np.ones(g), -m_imp]
        rlo.append(np.full(g, -highspy.kHighsInf)), rup.append(np.zeros(g))
        nrow += g
        r += [nrow + gi, nrow + gi]  # exp + Me*g <= Me
        c_ += [EXP[gsteps], GB]
        v += [np.ones(g), m_exp]
        rlo.append(np.full(g, -highspy.kHighsInf)), rup.append(m_exp)
        nrow += g

    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = ncol, nrow
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = cost, lower, upper
    lp.row_lower_, lp.row_upper_ = np.concatenate(rlo), np.concatenate(rup)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_, lp.a_matrix_.index_, lp.a_matrix_.value_ = _csc(r, c_, v, ncol)
    mixed = binary or len(gsteps) > 0 or chrono
    if mixed:
        integrality = [highspy.HighsVarType.kContinuous] * ncol
        extra = [PB, QB] if chrono else []
        for cols in ([*bin_cols] if bands_mode else [Z] if binary else []) + [
            GB,
            *extra,
        ]:
            for j in cols:
                integrality[int(j)] = highspy.HighsVarType.kInteger
        lp.integrality_ = integrality

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("time_limit", float(time_limit_s))
    h.setOptionValue("threads", 1)
    if mixed:
        h.setOptionValue("mip_rel_gap", 1e-4 if mip_gap is None else float(mip_gap))
    if bands_mode or chrono:
        # the lower band edge is lo + 1e-6: feasibility tolerances must be well
        # below that, or the
        # solver may sit "inside" the edge and take the higher band's efficiency
        h.setOptionValue("primal_feasibility_tolerance", 1e-9)
        h.setOptionValue("mip_feasibility_tolerance", 1e-9)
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
    c = np.clip(sum(sol[cols] for cols, _ in ccols), 0, None)
    d = np.clip(sum(sol[cols] for cols, _ in dcols), 0, None)
    simult = int(np.sum((c > 1e-6) & (d > 1e-6)))
    cur = np.clip(sol[CUR], 0, None) if limit is not None else np.zeros(n)
    # the 1e-7 tie-breaks sit in the objective on every power column (all band
    # columns sum to c / d)
    credit = (
        float(np.sum(DT_H * (np.asarray(p_imp) - np.asarray(p_exp)) * sol[NM]))
        if netting
        else 0.0
    )
    tiebreak = TIEBREAK_EUR * float(c.sum() + d.sum() + cur.sum())
    return (
        c,
        d,
        {
            "curtailed": cur,
            "status": status,
            "tiebreak_eur": tiebreak,
            "solve_time_s": elapsed,
            "objective": h.getInfo().objective_function_value,
            "simultaneous_steps": simult,
            "netting_credit_eur": credit,
            "import_kw": np.clip(sol[IMP], 0, None),
            "export_kw": np.clip(sol[EXP], 0, None),
        },
    )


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
        mip_gap: float | None = None,
        chronological_netting: bool = False,
    ):
        self._chrono = chronological_netting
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
        self._mip_gap = mip_gap
        self.diagnostics = {
            "solves": 0,
            "solve_time_s": 0.0,
            "simultaneous_steps": 0,
            "statuses": set(),
            "objective_eur": 0.0,
            "tiebreak_eur": 0.0,
            "netting_credit_eur": 0.0,
        }
        self._plan = np.zeros(0)
        self._plan_start = 0

    def reset(self, ctx: Context) -> None:
        if ctx.n_steps != len(self._load):
            raise ValueError(
                "PerfectForesightLP was built for a different frame length"
            )
        self._plan, self._plan_start = np.zeros(0), 0
        self.diagnostics.update(
            solves=0,
            solve_time_s=0.0,
            simultaneous_steps=0,
            statuses=set(),
            objective_eur=0.0,
            tiebreak_eur=0.0,
        )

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
            self._load[s],
            self._pv[s],
            self._p_imp[s],
            self._p_exp[s],
            self._years[s],
            soc,
            self._battery,
            self._tariff,
            eff_mode=self._eff_mode,
            binary=self._binary,
            time_limit_s=self._time_limit,
            **({} if self._mip_gap is None else {"mip_gap": self._mip_gap}),
            # The headroom from before the frame is known only at its start; a
            # later window keeps the plain in-window cap (the simulator still
            # settles chronologically).
            netting_room_kwh=self._tariff.ytd_netting_room_kwh if i == 0 else 0.0,
            chronological_netting=self._chrono,
        )
        self._plan, self._plan_start = (c - d)[:commit], i
        g = self.diagnostics
        g["solves"] += 1
        g["solve_time_s"] += info["solve_time_s"]
        g["simultaneous_steps"] += info["simultaneous_steps"]
        g["statuses"].add(info["status"])
        g["objective_eur"] += info["objective"]
        g["tiebreak_eur"] += info["tiebreak_eur"]
        g["netting_credit_eur"] += info.get("netting_credit_eur", 0.0)
