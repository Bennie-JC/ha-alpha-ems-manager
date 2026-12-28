"""Battery strategies and the quarter-hour simulator of the 2026-under-2027 benchmark.

Decision-time information. A causal strategy receives a ``Context`` and may read
prices only through ``PriceView``: the day-ahead prices of day D+1 become visible
at ``known_hour`` (13:00 local) of day D, never earlier. Reading a quarter that is
not published yet raises ``LookaheadError``. The quarter's own load and PV are
the real-time measurement of the inverter, not a forecast.

Strategies (kWh per quarter, AC side):

* ``S0`` no battery.
* ``S1`` inverter-default self-consumption: charge from the PV surplus, discharge
  to the load deficit, at the inverter's default power cap.
* ``S2`` maximal PV self-consumption: the same rule at the full battery power.
* ``PerfectForesight`` (``R``): LP over a whole month with every price, load and PV
  value known. It is an upper bound, never a causal strategy.

All strategies run under the same physics (``simulate_month``): SoC window
[reserve, capacity], power limits, one-way efficiencies and the shared inverter
AC port (PV used + discharge - charge within +-``inverter_ac_max_kw``). The
reserve, the hard floor and the AC port are asserted at every step.
"""

from __future__ import annotations

import json
import math
import random
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

DT_H = 0.25
EPS = 1e-9


class LookaheadError(RuntimeError):
    """A strategy read a price that was not published at decision time."""


class ConstraintViolation(AssertionError):
    """The SoC left the reserve or the hard floor, or the capacity."""


@dataclass(frozen=True, slots=True)
class Calibration:
    capacity_kwh: float
    reserve_frac: float
    floor_frac: float
    start_soc_frac: float
    max_charge_kw: float
    max_discharge_kw: float
    inverter_default_max_kw: float
    inverter_ac_max_kw: float
    grid_limit_kw: float
    eff_charge: float
    eff_discharge: float
    wear_eur_per_dc_kwh: float
    timezone: str = "Europe/Amsterdam"

    @property
    def reserve_kwh(self) -> float:
        return self.reserve_frac * self.capacity_kwh

    @property
    def floor_kwh(self) -> float:
        return self.floor_frac * self.capacity_kwh

    @property
    def start_soc_kwh(self) -> float:
        return self.start_soc_frac * self.capacity_kwh

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_calibration(path: Path) -> Calibration:
    """Read and validate a calibration file (private, or the generic example)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    names = Calibration.__dataclass_fields__.keys() - {"timezone"}
    missing = sorted(names - raw.keys())
    if missing:
        raise ValueError(f"calibration lacks: {', '.join(missing)}")
    cal = Calibration(
        **{k: raw[k] for k in names}, timezone=raw.get("timezone", "Europe/Amsterdam")
    )
    if cal.capacity_kwh <= 0:
        raise ValueError("capacity_kwh must be positive")
    if not 0 <= cal.floor_frac <= cal.reserve_frac < 1:
        raise ValueError("need 0 <= floor_frac <= reserve_frac < 1")
    if not cal.reserve_frac <= cal.start_soc_frac <= 1:
        raise ValueError("start_soc_frac must lie between reserve_frac and 1")
    if not (0 < cal.eff_charge <= 1 and 0 < cal.eff_discharge <= 1):
        raise ValueError("efficiencies must lie in (0, 1]")
    if (
        min(
            cal.max_charge_kw,
            cal.max_discharge_kw,
            cal.inverter_default_max_kw,
            cal.inverter_ac_max_kw,
        )
        <= 0
    ):
        raise ValueError("power and inverter AC limits must be positive")
    return cal


class PriceView:
    """Prices with their publication time; the only way a strategy sees prices."""

    def __init__(
        self,
        starts: list[datetime],
        import_price: list[float],
        export_price: list[float],
        tz: ZoneInfo,
        known_hour: int = 13,
    ):
        self._tz = tz
        self._known_hour = known_hour
        self._imp = list(import_price)
        self._exp = list(export_price)
        self._local = [s.astimezone(tz) for s in starts]
        self._ord = [d.date().toordinal() for d in self._local]

    def __len__(self) -> int:
        return len(self._imp)

    def visible_until(self, t: int) -> int:
        """First quarter index that is NOT published at the start of quarter ``t``."""
        now = self._local[t]
        cutoff = now.date().toordinal() + (1 if now.hour >= self._known_hour else 0)
        return bisect_right(self._ord, cutoff)

    def bind(self, t: int) -> BoundPrices:
        return BoundPrices(self, t, self.visible_until(t))


class BoundPrices:
    """The prices visible at decision quarter ``t``."""

    def __init__(self, view: PriceView, t: int, visible: int):
        self._view, self.t, self.visible = view, t, visible

    def _check(self, k: int) -> int:
        if not 0 <= k < self.visible:
            raise LookaheadError(
                f"price of quarter {k} is not published at decision quarter {self.t}"
            )
        return k

    def import_price(self, k: int) -> float:
        return self._view._imp[self._check(k)]

    def export_price(self, k: int) -> float:
        return self._view._exp[self._check(k)]


@dataclass(frozen=True, slots=True)
class Context:
    """What a causal strategy may use at quarter ``t``."""

    t: int
    soc_kwh: float
    load_kwh: float  # measured in real time, this quarter
    pv_kwh: float  # measured in real time, this quarter
    prices: BoundPrices
    cal: Calibration


class Strategy:
    name = "?"
    causal = True

    def act(self, ctx: Context) -> tuple[float, float]:
        """Requested (charge, discharge) kWh AC; physics clamps it."""
        raise NotImplementedError


class S0(Strategy):
    name = "S0"

    def act(self, ctx):
        return 0.0, 0.0


class _SelfConsumption(Strategy):
    def _cap_kwh(self, cal: Calibration) -> float:
        raise NotImplementedError

    def act(self, ctx):
        cap = self._cap_kwh(ctx.cal)
        net = ctx.pv_kwh - ctx.load_kwh
        return min(max(net, 0.0), cap), min(max(-net, 0.0), cap)


class S1(_SelfConsumption):
    name = "S1"

    def _cap_kwh(self, cal):
        return cal.inverter_default_max_kw * DT_H


class S2(_SelfConsumption):
    name = "S2"

    def _cap_kwh(self, cal):
        return min(cal.max_charge_kw, cal.max_discharge_kw) * DT_H


CAUSAL = (S0, S1, S2)

QUARTERS_PER_DAY = 96
FORECASTS = ("noisy", "profile")


@dataclass(frozen=True, slots=True)
class PlannerSettings:
    """One planner strategy variant (S3, S4, S5): everything that is not the code."""

    horizon_h: int = 48
    cadence_q: int = 4  # re-plan every N quarters (4 = hourly)
    hurdle_eur_kwh: float = 0.0  # minimum margin on grid charging (planner field)
    forecast: str = "noisy"  # "noisy": actual x log-normal error; "profile": causal
    sigma: float = 0.25  # log-normal sigma of the "noisy" forecast error
    seed: int = 20261227
    # Hard end condition: SoC at the trace end = this fraction of capacity (see
    # PlannerStrategy ``end_index``). None = no end condition.
    end_soc_frac: float | None = None

    def __post_init__(self) -> None:
        if self.forecast not in FORECASTS:
            raise ValueError(f"forecast must be one of {FORECASTS}")
        if self.horizon_h < 1 or self.cadence_q < 1:
            raise ValueError("horizon_h and cadence_q must be >= 1")
        if self.sigma < 0 or self.hurdle_eur_kwh < 0:
            raise ValueError("sigma and hurdle_eur_kwh must not be negative")
        if self.end_soc_frac is not None and not 0.0 <= self.end_soc_frac <= 1.0:
            raise ValueError("end_soc_frac must be within [0, 1]")


class PlannerStrategy(Strategy):
    """The real planner LP (via an adapter), re-planned every ``cadence_q`` quarters.

    Decision-time information at quarter ``t``:

    * prices only through ``ctx.prices`` (``LookaheadError`` otherwise); a quarter
      that is not published yet gets the price of the same time of the latest
      earlier day that is (persistence), never the real price;
    * load and PV: ``forecast="profile"`` reads the measured series before ``t``
      only (mean of the same quarter on earlier days); ``forecast="noisy"`` is
      the actual value times a seeded log-normal error (sigma, seed in the
      results): a noisy oracle, optimistic about the forecast, not causal in
      shape. No historical forecast exists for the home;
    * the plan is executed open loop between re-plans (the planned charge and
      discharge per quarter), against the real load and PV, like the replay of
      ``tools/simulation/replan.py``.
    """

    def __init__(
        self, name, adapter, load, pv, settings: PlannerSettings, end_index=None
    ):
        """``end_index``: price-grid index just after the last simulated quarter;
        required with ``settings.end_soc_frac``. A re-plan whose horizon reaches
        it is clipped there and gets the hard end SoC."""
        if settings.end_soc_frac is not None and end_index is None:
            raise ValueError("end_soc_frac needs the end_index of the trace")
        self.end_index = end_index
        self.name = name
        self.adapter = adapter
        self.cfg = settings
        self._load, self._pv = load, pv  # measured series by price-grid index
        self._plan: tuple[list[float], list[float]] | None = None
        self._t0 = 0
        self.replans = 0
        self._noise: dict[tuple[str, int], float] = {}

    def _series(self, kind: str) -> list[float]:
        return self._load if kind == "load" else self._pv

    def _noise_factor(self, kind: str, k: int) -> float:
        key = (kind, k)
        if key not in self._noise:
            rng = random.Random(f"{self.cfg.seed}:{kind}:{k}")
            self._noise[key] = math.exp(rng.gauss(0.0, self.cfg.sigma))
        return self._noise[key]

    def forecast(self, kind: str, k: int, t: int) -> float:
        """Forecast of quarter ``k`` made at quarter ``t`` (``k >= t``)."""
        series = self._series(kind)
        if self.cfg.forecast == "noisy":
            v = series[k] if k < len(series) else 0.0
            return v * self._noise_factor(kind, k)
        days = 7 if kind == "load" else 3
        first = (k - t) // QUARTERS_PER_DAY + 1  # first day back that is before t
        vals = [
            series[j]
            for d in range(first, first + days)
            if 0 <= (j := k - QUARTERS_PER_DAY * d) < t
        ]
        return sum(vals) / len(vals) if vals else 0.0

    def _price(self, prices: BoundPrices, k: int) -> tuple[float, float]:
        j = k
        while j >= prices.visible and j >= QUARTERS_PER_DAY:
            j -= QUARTERS_PER_DAY
        if j >= prices.visible:  # no earlier day: the last published quarter
            j = prices.visible - 1
        return prices.import_price(j), prices.export_price(j)

    def _terminal_slope(self, prices: BoundPrices, imps: list[float], cal) -> float:
        """min(25th pct of the horizon prices, mean of the last 7 days) x efficiency."""
        t = prices.t
        trailing = [
            prices.import_price(j) for j in range(max(0, t - 7 * QUARTERS_PER_DAY), t)
        ] or imps
        ranked = sorted(imps)
        q25 = ranked[max(1, math.ceil(0.25 * len(ranked))) - 1]
        return max(0.0, min(q25, sum(trailing) / len(trailing))) * cal.eff_discharge

    def _replan(self, ctx: Context) -> None:
        from planner_versions import PlanInputs

        cal, t = ctx.cal, ctx.t
        steps = min(self.cfg.horizon_h * 4, len(self._load) - t)
        end_soc = None
        if self.cfg.end_soc_frac is not None:
            steps = min(steps, self.end_index - t)
            if t + steps == self.end_index:
                end_soc = self.cfg.end_soc_frac * cal.capacity_kwh
        ks = range(t, t + steps)
        pr = [self._price(ctx.prices, k) for k in ks]
        imps = [p[0] for p in pr]
        pv_fc = [self.forecast("pv", k, t) for k in ks]
        # A forecast load the grid alone cannot serve would make the LP infeasible
        # whatever the SoC; cap it at the grid limit plus the forecast PV.
        load_fc = [
            min(self.forecast("load", k, t), cal.grid_limit_kw * DT_H + p)
            for k, p in zip(ks, pv_fc, strict=True)
        ]
        inputs = PlanInputs(
            step_h=DT_H,
            import_price=imps,
            export_price=[p[1] for p in pr],
            load_kwh=load_fc,
            pv_kwh=pv_fc,
            soc0_kwh=ctx.soc_kwh,
            capacity_kwh=cal.capacity_kwh,
            floor_frac=cal.floor_frac,
            reserve_frac=cal.reserve_frac,
            max_charge_kw=cal.max_charge_kw,
            max_discharge_kw=cal.max_discharge_kw,
            eff_charge=cal.eff_charge,
            eff_discharge=cal.eff_discharge,
            wear_eur_per_dc_kwh=cal.wear_eur_per_dc_kwh,
            inverter_ac_max_kw=cal.inverter_ac_max_kw,
            grid_limit_kw=cal.grid_limit_kw,
            terminal_slope_eur_kwh=self._terminal_slope(ctx.prices, imps, cal),
            hurdle_eur_kwh=self.cfg.hurdle_eur_kwh,
            end_soc_kwh=end_soc,
        )
        self._plan = self.adapter.plan(inputs)
        self._t0 = t
        self.replans += 1

    def act(self, ctx):
        off = ctx.t - self._t0
        if self._plan is None or off >= self.cfg.cadence_q or off >= len(self._plan[0]):
            self._replan(ctx)
            off = 0
        return self._plan[0][off], self._plan[1][off]


@dataclass(slots=True)
class MonthTrace:
    """Per-quarter flows of one strategy over a month (kWh)."""

    imp: list[float] = field(default_factory=list)
    exp: list[float] = field(default_factory=list)
    charge: list[float] = field(default_factory=list)  # AC in
    discharge: list[float] = field(default_factory=list)  # AC out
    soc: list[float] = field(default_factory=list)  # end of quarter
    curtail: list[float] = field(default_factory=list)  # PV not used
    start_soc: float = 0.0


def check_soc(soc: float, cal: Calibration) -> None:
    if soc < cal.floor_kwh - 1e-6:
        raise ConstraintViolation(f"SoC {soc:.4f} below the hard floor")
    if soc < cal.reserve_kwh - 1e-6:
        raise ConstraintViolation(f"SoC {soc:.4f} below the reserve")
    if soc > cal.capacity_kwh + 1e-6:
        raise ConstraintViolation(f"SoC {soc:.4f} above the capacity")


def ac_port(pv: float, cur: float, c: float, d: float) -> float:
    """Net AC flow of the inverter port: PV used + battery out - battery in."""
    return pv - cur - c + d


def check_ac_port(
    pv: list[float], tr: MonthTrace, cal: Calibration, tol: float = 1e-6
) -> None:
    """Assert |PV used + discharge - charge| <= inverter AC limit in every quarter."""
    limit = cal.inverter_ac_max_kw * DT_H
    for p, cu, c, d in zip(pv, tr.curtail, tr.charge, tr.discharge, strict=True):
        if abs(ac_port(p, cu, c, d)) > limit + tol:
            raise ConstraintViolation("inverter AC limit exceeded")


def simulate_month(
    strategy: Strategy,
    idx: list[int],
    load: list[float],
    pv: list[float],
    view: PriceView,
    cal: Calibration,
) -> MonthTrace:
    """Run a causal strategy over the quarters ``idx`` (indices into ``view``)."""
    soc = cal.start_soc_kwh
    check_soc(soc, cal)
    tr = MonthTrace(start_soc=soc)
    lo, hi = cal.reserve_kwh, cal.capacity_kwh
    for t, ld, p in zip(idx, load, pv, strict=True):
        want_c, want_d = strategy.act(Context(t, soc, ld, p, view.bind(t), cal))
        c = min(max(want_c, 0.0), cal.max_charge_kw * DT_H, (hi - soc) / cal.eff_charge)
        d = min(
            max(want_d, 0.0),
            cal.max_discharge_kw * DT_H,
            (soc - lo) * cal.eff_discharge,
        )
        if c > 0 and d > 0:  # one direction per quarter
            c, d = (c, 0.0) if want_c >= want_d else (0.0, d)
        # Shared inverter AC port, DC-coupled: PV + discharge - charge within
        # +-limit. Cut the discharge first, then curtail PV; grid charging is
        # capped at the limit (plus the PV that feeds the battery directly).
        limit = cal.inverter_ac_max_kw * DT_H
        net = p - c + d
        if net > limit:
            d = max(0.0, d - (net - limit))
            net = p - c + d
        cur = max(0.0, net - limit)
        if -net > limit:
            c = max(0.0, c - (-net - limit))
        soc += cal.eff_charge * c - d / cal.eff_discharge
        grid = ld - p + cur + c - d
        tr.curtail.append(cur)
        tr.imp.append(max(grid, 0.0))
        tr.exp.append(max(-grid, 0.0))
        tr.charge.append(c)
        tr.discharge.append(d)
        tr.soc.append(soc)
        check_soc(soc, cal)
    check_ac_port(pv, tr, cal)
    return tr


def perfect_foresight(
    load: list[float],
    pv: list[float],
    imp_price: list[float],
    exp_price: list[float],
    cal: Calibration,
) -> MonthTrace:
    """Upper bound: cost-minimal schedule with everything known, end SoC = start SoC."""
    import highspy
    import numpy as np

    n = len(load)
    if n == 0:
        return MonthTrace(start_soc=cal.start_soc_kwh)
    inf = highspy.kHighsInf
    ncol = 6 * n
    C, D, G, E, S, U = 0, n, 2 * n, 3 * n, 4 * n, 5 * n
    cost = np.zeros(ncol)
    half_wear = cal.wear_eur_per_dc_kwh / 2.0
    cost[C:D] = half_wear * cal.eff_charge
    cost[D:G] = half_wear / cal.eff_discharge
    cost[G:E] = imp_price
    cost[E:S] = -np.asarray(exp_price)
    lower = np.zeros(ncol)
    upper = np.full(ncol, inf)
    upper[C:D] = cal.max_charge_kw * DT_H
    upper[D:G] = cal.max_discharge_kw * DT_H
    lower[S:U] = cal.reserve_kwh
    upper[S:U] = cal.capacity_kwh
    upper[U:] = pv  # curtailment: at most the PV of the quarter
    lower[S + n - 1] = upper[S + n - 1] = cal.start_soc_kwh
    start, index, value, rlo, rup = [0], [], [], [], []
    for t in range(n):  # balance: imp - exp - c + d - cur = load - pv
        index += [C + t, D + t, G + t, E + t, U + t]
        value += [-1.0, 1.0, 1.0, -1.0, -1.0]
        start.append(len(index))
        rlo.append(load[t] - pv[t])
        rup.append(load[t] - pv[t])
    for t in range(n):  # s_t - s_{t-1} - eff_c c_t + d_t / eff_d = 0
        index += [C + t, D + t, S + t]
        value += [-cal.eff_charge, 1.0 / cal.eff_discharge, 1.0]
        if t:
            index.append(S + t - 1)
            value.append(-1.0)
        start.append(len(index))
        rhs = cal.start_soc_kwh if t == 0 else 0.0
        rlo.append(rhs)
        rup.append(rhs)
    limit = cal.inverter_ac_max_kw * DT_H
    for t in range(n):  # AC port: -L <= pv - cur - c + d <= L
        index += [C + t, D + t, U + t]
        value += [-1.0, 1.0, -1.0]
        start.append(len(index))
        rlo.append(-limit - pv[t])
        rup.append(limit - pv[t])
    lp = highspy.HighsLp()
    lp.num_col_, lp.num_row_ = ncol, 3 * n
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
        raise RuntimeError(f"perfect-foresight LP not optimal: {h.getModelStatus()}")
    x = np.asarray(h.getSolution().col_value)
    tr = MonthTrace(start_soc=cal.start_soc_kwh)
    tr.charge, tr.discharge = x[C:D].tolist(), x[D:G].tolist()
    tr.imp, tr.exp, tr.soc = x[G:E].tolist(), x[E:S].tolist(), x[S:U].tolist()
    tr.curtail = x[U:].tolist()
    for soc in tr.soc:
        check_soc(soc, cal)
    check_ac_port(pv, tr, cal)
    return tr


def local_month(ts: datetime, tz: ZoneInfo) -> str:
    local = ts.astimezone(tz)
    return f"{local.year:04d}-{local.month:02d}"


def month_quarters(month: str, tz: ZoneInfo) -> int:
    """Quarters in a local calendar month (DST months have 92..100 per day)."""
    y, m = int(month[:4]), int(month[5:])
    first = datetime(y, m, 1, tzinfo=tz).astimezone(UTC)
    nxt = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=tz).astimezone(UTC)
    return round((nxt - first).total_seconds() / 900)
