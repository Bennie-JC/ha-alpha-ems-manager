"""Flexibility models of the electric car and the heat-pump boiler (benchmark S6 basis).

Simulation only: nothing here talks to a device, and no inverter register is
written or modelled. The models schedule two loads over a horizon of whole quarter
hours (a local month in the benchmark) so that a joint strategy can build on them.

EV (``EvSpec``): the energy need per charge day comes from the measured sessions.
A charge day runs from 12:00 local to 12:00 local; the car is plugged in from
``plugin_hour`` and charging must stop at ``min(stop_hour, departure_hour)`` of the
next morning. The need of a day is capped at ``battery_kwh * target_soc``; the
energy that does not fit in the window (power or grid headroom) is reported as a
shortfall in kWh, never silently dropped.

Boiler (``BoilerSpec``): a tank with a comfort band between ``t_min_c`` and
``t_max_c`` (thermal capacity ``V * cp * dT``). The daily heat draw is the measured
electric energy times the COP minus the standing loss, spread over the day with an
hourly draw profile. The legionella cycle is extra electric energy
(``legionella_kwh_el``) that has to be delivered exactly once per ISO week, in the
quarters of that week inside the horizon (a week with no measured boiler energy has
no cycle). A week belongs to the horizon (month)
that holds its Thursday, so no week is counted twice across months. Tank energy at
the end equals the start (equal start and end state).

Both are solved together in one LP (``solve``): minimal cost at the given per-quarter
price, a shared grid headroom (grid limit minus the base load) and an optional
``blocked`` mask for quarters in which the battery charges from the grid (never
together with EV or boiler, unless the all-in import price is negative).
Comfort, EV and legionella constraints are soft with a very high penalty, so the
LP always returns a schedule and reports the unmet energy.
"""

from __future__ import annotations

import itertools
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

DT_H = 0.25
CP_KWH_PER_L_K = 4.186 / 3600.0  # water, kWh per litre and kelvin
PENALTY_EUR_PER_KWH = 1000.0  # shortfall penalty, far above any price
TOL_KWH = 0.01  # reporting tolerance of the acceptance tests


@dataclass(frozen=True, slots=True)
class EvSpec:
    battery_kwh: float
    target_soc: float
    max_kw: float
    plugin_hour: float
    departure_hour: float
    stop_hour: float
    min_session_kwh: float = 0.5

    def __post_init__(self) -> None:
        if self.battery_kwh <= 0 or not 0 < self.target_soc <= 1 or self.max_kw <= 0:
            raise ValueError("EV battery, target SoC and power must be positive")
        if not 12 <= self.plugin_hour < 24:
            raise ValueError("plugin_hour must lie in [12, 24)")
        if not 0 <= self.stop_hour < 12 or not 0 <= self.departure_hour < 12:
            raise ValueError("stop_hour and departure_hour must lie in [0, 12)")

    @property
    def end_hour(self) -> float:
        return min(self.stop_hour, self.departure_hour)

    @property
    def max_session_kwh(self) -> float:
        return self.battery_kwh * self.target_soc


@dataclass(frozen=True, slots=True)
class BoilerSpec:
    tank_litres: float
    t_min_c: float
    t_max_c: float
    t_legionella_c: float
    element_kw: float
    cop: float
    standing_loss_kw: float
    tank_start_frac: float = 0.5
    legionella_cop: float = 1.0
    legionella_kwh_el: float | None = None  # default from the tank and temperatures
    draw_profile: tuple[float, ...] = (
        0, 0, 0, 0, 0, 1, 3, 3, 2, 1, 1, 1, 1, 1, 1, 1, 1, 2, 3, 3, 2, 1, 0, 0,
    )  # fmt: skip

    def __post_init__(self) -> None:
        if self.tank_litres <= 0 or self.element_kw <= 0 or self.cop <= 0:
            raise ValueError("tank, element power and COP must be positive")
        if not self.t_min_c < self.t_max_c <= self.t_legionella_c:
            raise ValueError("need t_min < t_max <= t_legionella")
        if not 0 <= self.tank_start_frac <= 1 or self.standing_loss_kw < 0:
            raise ValueError("tank start fraction or standing loss out of range")
        if len(self.draw_profile) != 24 or min(self.draw_profile) < 0:
            raise ValueError("draw_profile needs 24 non-negative weights")
        if sum(self.draw_profile) <= 0 or self.legionella_cop <= 0:
            raise ValueError("draw_profile and legionella_cop must be positive")

    @property
    def capacity_kwh_th(self) -> float:
        return self.tank_litres * CP_KWH_PER_L_K * (self.t_max_c - self.t_min_c)

    @property
    def legionella_kwh(self) -> float:
        if self.legionella_kwh_el is not None:
            return self.legionella_kwh_el
        extra = self.tank_litres * CP_KWH_PER_L_K * (self.t_legionella_c - self.t_max_c)
        return extra / self.legionella_cop


@dataclass(frozen=True, slots=True)
class FlexSpec:
    ev: EvSpec
    boiler: BoilerSpec
    grid_limit_kw: float
    timezone: str = "Europe/Amsterdam"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_flex_spec(path: Path) -> FlexSpec:
    """Read the ``flex`` section of a calibration file (private, or the example)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    flex = raw.get("flex")
    if flex is None:
        raise ValueError("calibration has no 'flex' section")
    boiler = dict(flex["boiler"])
    if "draw_profile" in boiler:
        boiler["draw_profile"] = tuple(boiler["draw_profile"])
    return FlexSpec(
        ev=EvSpec(**flex["ev"]),
        boiler=BoilerSpec(**boiler),
        grid_limit_kw=float(raw["grid_limit_kw"]),
        timezone=raw.get("timezone", "Europe/Amsterdam"),
    )


def battery_available_to_flex_kwh(
    soc_kwh: float, reserve_kwh: float, eff_discharge: float
) -> float:
    """AC energy the home battery may give to EV or boiler: nothing below the reserve.

    The reserve lies at or above the hard floor, so this also keeps the floor.
    """
    return max(0.0, soc_kwh - reserve_kwh) * eff_discharge


def may_overlap_grid_charge(all_in_import_price: float) -> bool:
    """EV/boiler may share a quarter with battery grid charging only below 0 EUR."""
    return all_in_import_price < 0.0


# ------------------------------------------------------------------ needs


def week_key(local: datetime) -> tuple[int, int]:
    iso = local.isocalendar()
    return (iso.year, iso.week)


def week_thursday(key: tuple[int, int]) -> date:
    return date.fromisocalendar(key[0], key[1], 4)


@dataclass(slots=True)
class FlexProblem:
    """Needs over a horizon of contiguous quarters (UTC starts, ascending)."""

    spec: FlexSpec
    starts: list[datetime]
    ev_window: list[bool]
    ev_day: list[str | None]  # charge day of a window quarter
    ev_need_kwh: dict[str, float]
    ev_clipped_kwh: float
    ev_outside_window_kwh: float
    boiler_draw_th: list[float]
    weeks: dict[tuple[int, int], list[int]]  # owned ISO weeks -> quarter indices
    base_kwh: list[float]
    measured_ev_kwh: list[float]
    measured_boiler_kwh: list[float]


def _charge_day(local: datetime) -> str:
    return (local - timedelta(hours=12)).date().isoformat()


def _frac_hour(local: datetime) -> float:
    return local.hour + local.minute / 60.0


def _check_grid(starts: list[datetime]) -> None:
    for a, b in itertools.pairwise(starts):
        if b - a != timedelta(minutes=15):
            raise ValueError("flex horizon needs contiguous quarter hours")


def build_problem(
    spec: FlexSpec,
    starts: list[datetime],
    ev_kwh: list[float],
    boiler_kwh: list[float],
    base_kwh: list[float] | None = None,
) -> FlexProblem:
    """Derive EV sessions and the boiler heat need from measured quarter energy."""
    n = len(starts)
    if len(ev_kwh) != n or len(boiler_kwh) != n:
        raise ValueError("series must match the quarter grid")
    base = list(base_kwh) if base_kwh is not None else [0.0] * n
    if len(base) != n:
        raise ValueError("base_kwh must match the quarter grid")
    _check_grid(starts)
    tz = spec.tz
    local = [s.astimezone(tz) for s in starts]
    ev, bo = spec.ev, spec.boiler

    # --- EV: measured energy per charge day, window per charge day
    day_kwh: dict[str, float] = defaultdict(float)
    outside = 0.0
    window, day_of = [], []
    for loc, e in zip(local, ev_kwh, strict=True):
        h = _frac_hour(loc)
        in_win = h >= ev.plugin_hour or h < ev.end_hour
        window.append(in_win)
        day_of.append(_charge_day(loc) if in_win else None)
        day_kwh[_charge_day(loc)] += e
        if e > 0 and not in_win:
            outside += e
    need: dict[str, float] = {}
    clipped = 0.0
    for day, kwh in day_kwh.items():
        if kwh < ev.min_session_kwh:
            continue  # sensor noise, not a session
        need[day] = min(kwh, ev.max_session_kwh)
        clipped += kwh - need[day]

    # --- boiler: owned ISO weeks, legionella removed from the measured energy
    members: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, loc in enumerate(local):
        members[week_key(loc)].append(i)
    dates = {loc.date() for loc in local}
    # A week belongs to the horizon with its Thursday; a week without any measured
    # boiler energy (sensor not there yet, or no data) has no cycle to schedule.
    weeks = {
        k: v
        for k, v in members.items()
        if week_thursday(k) in dates and sum(boiler_kwh[i] for i in v) > 0
    }
    heat_el = list(boiler_kwh)
    for idx in weeks.values():
        total = sum(boiler_kwh[i] for i in idx)
        if total > 0:
            scale = max(0.0, total - bo.legionella_kwh) / total
            for i in idx:
                heat_el[i] = boiler_kwh[i] * scale
    by_day: dict[date, list[int]] = defaultdict(list)
    for i, loc in enumerate(local):
        by_day[loc.date()].append(i)
    draw = [0.0] * n
    for idx in by_day.values():
        heat_th = sum(heat_el[i] for i in idx) * bo.cop
        heat_th = max(0.0, heat_th - bo.standing_loss_kw * DT_H * len(idx))
        weights = [bo.draw_profile[local[i].hour] for i in idx]
        wsum = sum(weights)
        for i, w in zip(idx, weights, strict=True):
            draw[i] = heat_th * w / wsum if wsum > 0 else 0.0
    return FlexProblem(
        spec=spec,
        starts=list(starts),
        ev_window=window,
        ev_day=day_of,
        ev_need_kwh=need,
        ev_clipped_kwh=clipped,
        ev_outside_window_kwh=outside,
        boiler_draw_th=draw,
        weeks=weeks,
        base_kwh=base,
        measured_ev_kwh=list(ev_kwh),
        measured_boiler_kwh=list(boiler_kwh),
    )


# ------------------------------------------------------------------ result


@dataclass(slots=True)
class FlexSchedule:
    ev_kwh: list[float]
    boiler_kwh: list[float]
    legionella_kwh: list[float]
    tank_th: list[float]
    ev_shortfall_kwh: dict[str, float]
    boiler_shortfall_kwh_th: float
    legionella_by_week: dict[tuple[int, int], float]
    legionella_shortfall_kwh: dict[tuple[int, int], float]
    tank_start_th: float
    # The flex models never use the home battery and write no inverter register.
    battery_discharge_kwh: float = 0.0
    register_writes: tuple = field(default=())

    def __post_init__(self) -> None:
        assert self.battery_discharge_kwh == 0.0
        assert self.register_writes == ()

    @property
    def total_shortfall_kwh(self) -> float:
        return (
            sum(self.ev_shortfall_kwh.values())
            + self.boiler_shortfall_kwh_th
            + sum(self.legionella_shortfall_kwh.values())
        )

    def grid_kwh(self) -> list[float]:
        return [
            a + b + c
            for a, b, c in zip(
                self.ev_kwh, self.boiler_kwh, self.legionella_kwh, strict=True
            )
        ]


def cost_eur(kwh: list[float], price: list[float]) -> float:
    """Energy times the per-quarter price (all-in import, simple gross cost)."""
    return sum(e * p for e, p in zip(kwh, price, strict=True))


# ------------------------------------------------------------------ solver


def solve(
    problem: FlexProblem,
    price: list[float],
    blocked: list[bool] | None = None,
) -> FlexSchedule:
    """Cost-minimal EV + boiler schedule; unmet energy is reported, not hidden."""
    import highspy
    import numpy as np

    spec, bo, ev = problem.spec, problem.spec.boiler, problem.spec.ev
    n = len(problem.starts)
    if len(price) != n or (blocked is not None and len(blocked) != n):
        raise ValueError("price and blocked must match the quarter grid")
    if n == 0:
        return FlexSchedule([], [], [], [], {}, 0.0, {}, {}, 0.0)
    days = sorted(problem.ev_need_kwh)
    weeks = sorted(problem.weeks)
    inf = highspy.kHighsInf
    cap = bo.capacity_kwh_th
    e0 = bo.tank_start_frac * cap
    # columns: EV, B (heat el), L (legionella el), E (tank), U (comfort slack),
    #          V (EV day slack), W (legionella week slack)
    EV, B, L, E, U = 0, n, 2 * n, 3 * n, 4 * n
    V = 5 * n
    W = V + len(days)
    ncol = W + len(weeks)
    cost = np.zeros(ncol)
    tie = 1e-7 / max(n, 1)
    for t in range(n):
        for c in (EV, B, L):
            cost[c + t] = price[t] + tie * t
    cost[U : U + n] = PENALTY_EUR_PER_KWH
    cost[V:] = PENALTY_EUR_PER_KWH
    lower = np.zeros(ncol)
    upper = np.full(ncol, inf)
    for t in range(n):
        shut = (
            blocked is not None and blocked[t] and not may_overlap_grid_charge(price[t])
        )
        upper[EV + t] = 0.0 if (shut or not problem.ev_window[t]) else ev.max_kw * DT_H
        upper[B + t] = 0.0 if shut else bo.element_kw * DT_H
        upper[L + t] = 0.0 if shut else bo.element_kw * DT_H
        upper[E + t] = cap
    in_week = {i for idx in problem.weeks.values() for i in idx}
    for t in range(n):
        if t not in in_week:
            upper[L + t] = 0.0
    lower[E + n - 1] = upper[E + n - 1] = e0  # equal start and end state
    start, index, value, rlo, rup = [0], [], [], [], []

    def row(entries, lo, hi):
        for c, v in entries:
            index.append(c)
            value.append(v)
        start.append(len(index))
        rlo.append(lo)
        rup.append(hi)

    for t in range(n):  # tank: E_t - E_{t-1} - cop B_t - U_t = -draw_t - loss dt
        entries = [(E + t, 1.0), (B + t, -bo.cop), (U + t, -1.0)]
        rhs = -problem.boiler_draw_th[t] - bo.standing_loss_kw * DT_H
        if t:
            entries.append((E + t - 1, -1.0))
        else:
            rhs += e0
        row(entries, rhs, rhs)
    for t in range(n):  # shared grid headroom and element power
        head = max(0.0, spec.grid_limit_kw * DT_H - problem.base_kwh[t])
        row([(EV + t, 1.0), (B + t, 1.0), (L + t, 1.0)], -inf, head)
        row([(B + t, 1.0), (L + t, 1.0)], -inf, bo.element_kw * DT_H)
    for d, day in enumerate(days):  # EV need per charge day
        entries = [(EV + t, 1.0) for t in range(n) if problem.ev_day[t] == day]
        row(
            [*entries, (V + d, 1.0)], problem.ev_need_kwh[day], problem.ev_need_kwh[day]
        )
    for w, key in enumerate(weeks):  # legionella exactly once per owned week
        entries = [(L + t, 1.0) for t in problem.weeks[key]]
        row([*entries, (W + w, 1.0)], bo.legionella_kwh, bo.legionella_kwh)
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = ncol, len(rlo)
    lp.col_cost_, lp.col_lower_, lp.col_upper_ = cost, lower, upper
    lp.row_lower_, lp.row_upper_ = np.array(rlo), np.array(rup)
    lp.a_matrix_.format_ = highspy.MatrixFormat.kRowwise
    lp.a_matrix_.start_ = np.array(start, dtype=np.int32)
    lp.a_matrix_.index_ = np.array(index, dtype=np.int32)
    lp.a_matrix_.value_ = np.array(value)
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", 1)
    h.passModel(lp)
    h.run()
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        raise RuntimeError(f"flex LP not optimal: {h.getModelStatus()}")
    x = np.asarray(h.getSolution().col_value)
    leg = x[L:E].tolist()
    return FlexSchedule(
        ev_kwh=x[EV:B].tolist(),
        boiler_kwh=x[B:L].tolist(),
        legionella_kwh=leg,
        tank_th=x[E:U].tolist(),
        ev_shortfall_kwh={d: float(x[V + i]) for i, d in enumerate(days)},
        boiler_shortfall_kwh_th=float(x[U:V].sum()),
        legionella_by_week={k: sum(leg[t] for t in problem.weeks[k]) for k in weeks},
        legionella_shortfall_kwh={k: float(x[W + i]) for i, k in enumerate(weeks)},
        tank_start_th=e0,
    )


def measured_cost_eur(problem: FlexProblem, price: list[float]) -> dict[str, float]:
    """Cost of the loads exactly as measured (their own timing) at the given price."""
    return {
        "ev_eur": cost_eur(problem.measured_ev_kwh, price),
        "boiler_eur": cost_eur(problem.measured_boiler_kwh, price),
    }


__all__ = [
    "TOL_KWH",
    "BoilerSpec",
    "EvSpec",
    "FlexProblem",
    "FlexSchedule",
    "FlexSpec",
    "battery_available_to_flex_kwh",
    "build_problem",
    "cost_eur",
    "load_flex_spec",
    "may_overlap_grid_charge",
    "measured_cost_eur",
    "solve",
]
