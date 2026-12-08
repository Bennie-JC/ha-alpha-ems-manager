"""Rolling-horizon MPC and a competitor-like price-threshold rule baseline.

Both only use what ``Info`` exposes at decision time: prices published so far
(next day from 13:00 local, else until midnight), the live meter readings of the
current interval, and the forecast columns of the frame for later intervals.
"""

from __future__ import annotations

import time

import numpy as np

from ..battery import BatteryParams
from ..simulator import Info, State
from ..tariff import TariffParams
from .base import Strategy
from .lp import solve_schedule

MAX_HORIZON_STEPS = 192  # 48 h


class MPC(Strategy):
    """``mpc_lp``: re-solves a LP every 15 min over the known price horizon (max 48 h).

    Inputs per solve: known import/export prices; load and PV forecast columns for
    steps after the current one (the current step uses the live meter readings);
    the degradation cost; a SOFT terminal value for stored energy:
    ``terminal_frac * median(import price over the horizon) * discharge efficiency``
    EUR per DC kWh (no hard terminal SoC). Only the first step is executed, the
    plan is re-made with the actual SoC at the next step. ``binary=True`` is the
    MILP (``mpc_milp``): one binary per step excludes simultaneous charge/discharge.
    """

    name = "mpc_lp"

    def __init__(
        self,
        battery: BatteryParams,
        tariff: TariffParams,
        binary: bool = False,
        terminal_frac: float = 0.8,
        max_horizon_steps: int = MAX_HORIZON_STEPS,
        eff_mode: str = "top",
        time_limit_s: float = 10.0,
        pv_column: str = "pv_forecast_kw",
    ):
        self.battery, self.tariff = battery, tariff
        self.binary, self.terminal_frac = binary, terminal_frac
        self.max_h, self.eff_mode, self.time_limit = max_horizon_steps, eff_mode, time_limit_s
        self.pv_column = pv_column
        if binary:
            self.name = "mpc_milp"
        self.last_inputs: dict | None = None  # inspected by tests
        self.diagnostics = {"solves": 0, "failures": 0, "step_times": [], "solve_times": [], "simultaneous_steps": 0}

    def reset(self, ctx) -> None:
        self.diagnostics.update(solves=0, failures=0, step_times=[], solve_times=[], simultaneous_steps=0)

    def decide(self, state: State, info: Info) -> float:
        t0 = time.perf_counter()
        kp = info.known_prices()
        h = min(len(kp), self.max_h)
        fc = info.forecasts(h)
        load = fc["load_forecast_kw"].to_numpy(float).copy()
        pv = fc[self.pv_column].to_numpy(float).copy()
        load[0], pv[0] = info.load_kw, info.pv_kw  # nowcast for the running interval
        p_imp = kp["import_price"].to_numpy(float)[:h]
        p_exp = kp["export_price"].to_numpy(float)[:h]
        years = kp.index[:h].year.to_numpy()
        eff_d = self.battery.lp_efficiency(self.eff_mode)[1]
        tv = self.terminal_frac * float(np.median(p_imp)) * eff_d
        self.last_inputs = {"load": load, "pv": pv, "p_imp": p_imp, "p_exp": p_exp, "horizon_end": kp.index[h - 1]}
        g = self.diagnostics
        try:
            c, d, res = solve_schedule(
                load, pv, p_imp, p_exp, years, state.soc_kwh, self.battery, self.tariff,
                terminal_value=tv, eff_mode=self.eff_mode, binary=self.binary, time_limit_s=self.time_limit,
            )
        except RuntimeError:
            g["failures"] += 1
            return 0.0
        g["solves"] += 1
        g["solve_times"].append(res["solve_time_s"])
        g["simultaneous_steps"] += int(res["simultaneous_steps"] > 0 and c[0] > 1e-6 and d[0] > 1e-6)
        g["step_times"].append(time.perf_counter() - t0)
        return float(c[0] - d[0])


class PriceThresholdRBC(Strategy):
    """``rbc_price_threshold``: a competitor-like rule baseline (no forecasts).

    * Charge from the grid (full power) when the current import price is among the
      cheapest ``n_quarters`` of the known horizon AND the mean of the ``n_quarters``
      most expensive known prices, after round-trip losses, still exceeds the current
      price plus the degradation cost: ``p_top * eta_c * eta_d - p_now - degradation > 0``.
    * Otherwise (including the most expensive quarters) discharge to the household
      load (never export) and store PV surplus: the self-consumption default.
    ``n_quarters`` is capped at a quarter of the known horizon.
    """

    name = "rbc_price_threshold"

    def __init__(self, battery: BatteryParams, n_quarters: int = 16):
        self.battery, self.n = battery, n_quarters
        self.eta_c, self.eta_d = battery.lp_efficiency("top")

    def decide(self, state: State, info: Info) -> float:
        b = self.battery
        prices = info.known_prices()["import_price"].to_numpy(float)
        n = max(1, min(self.n, len(prices) // 4))
        srt = np.sort(prices)
        cheap_limit = srt[n - 1]
        p_now = info.import_price
        net_load = info.load_kw + b.standby_kw - info.pv_kw  # >0 deficit, <0 PV surplus
        if p_now <= cheap_limit and len(prices) >= 8:
            margin = srt[-n:].mean() * self.eta_c * self.eta_d - p_now - b.degradation_eur_kwh
            if margin > 0:
                return b.max_charge_kw
        # Expensive quarters (>= dear_limit) and everything else: cover the load from the
        # battery / store PV surplus, i.e. the self-consumption default. The explicit
        # "discharge in the top quarters" rule therefore coincides with the fallback.
        return -net_load
