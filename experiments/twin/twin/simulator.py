"""15-minute simulator: enforces the battery physics and accounts costs."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .battery import BatteryParams, band_efficiency, max_ac_for_dc
from .forecast import (
    STREAM_LOAD, STREAM_PV, IssueLayout, issue_z, load_issue_forecast, pv_arrays_forecast, pv_issue_forecast,
    smooth_pv,
)
from .frame import DT_H, FORECAST_COLUMNS, validate_frame
from .tariff import TariffParams

DAY_AHEAD_HOUR = 13  # prices of the next day are known from 13:00 local time


@dataclass(frozen=True)
class State:
    step: int
    ts: pd.Timestamp
    soc_kwh: float
    soc_frac: float


@dataclass(frozen=True)
class Context:
    """Static run information handed to ``Strategy.reset``."""

    battery: BatteryParams
    tariff: TariffParams
    n_steps: int
    dt_h: float = DT_H


class _Data:
    """Precomputed arrays shared by all Info objects of a run."""

    def __init__(self, frame, tariff):
        self.frame = frame
        self.load = frame["load_kw"].to_numpy(float)
        self.pv = frame["pv_kw"].to_numpy(float)
        self.spot = frame["spot_eur_kwh"].to_numpy(float)
        self.p_imp = np.asarray(tariff.import_price(self.spot), float)
        self.p_exp = np.asarray(tariff.export_price(self.spot), float)
        local = frame.index.tz_localize(None)
        day = (local.normalize() - local.normalize()[0]).days.to_numpy()
        known_day = day + (local.hour.to_numpy() >= DAY_AHEAD_HOUR)
        self.known_end = np.searchsorted(day, known_day, side="right")
        self.years = local.year.to_numpy()
        self.forecast_cols = [c for c in FORECAST_COLUMNS if c in frame.columns]
        self.pv_model = frame.attrs.get("pv_forecast")
        self.load_model = frame.attrs.get("load_forecast")
        self.issued = frame.attrs.get("load_forecast_issues")  # real issued load forecasts (IssuedForecasts)
        if self.issued is not None:
            self.issued.bind(frame.index)
        if self.pv_model or self.load_model:
            self.layout = IssueLayout(frame.index)
        self.pv_smooth = smooth_pv(self.pv) if self.pv_model else None
        if self.pv_model and "arrays" in self.pv_model:  # one actual/smoothed series per PV array
            self.pv_arr = [frame[a["column"]].to_numpy(float) for a in self.pv_model["arrays"]]
            self.pv_arr_smooth = [smooth_pv(x) for x in self.pv_arr]
            self.hours = local.hour.to_numpy()


class Info:
    """What is known at the start of interval ``step`` (decision time).

    * ``load_kw`` / ``pv_kw``: live meter readings of the current interval (nowcast,
      what a reactive controller like the AlphaESS default sees);
    * ``spot_eur_kwh`` / ``import_price`` / ``export_price``: current interval prices;
    * ``known_prices()``: day-ahead prices published so far (to 24-48 h ahead);
    * ``history()``: all frame rows strictly before this interval;
    * ``forecasts(h)``: forecast columns (if the frame has any) for the next ``h`` steps; PV
      forecasts carry an error that grows with the lead time from this decision.
    Nothing else of the future is reachable through this object.
    """

    __slots__ = ("_d", "step", "ts", "dt_h", "load_kw", "pv_kw", "spot_eur_kwh", "import_price", "export_price")

    def __init__(self, d: _Data, step: int, ts: pd.Timestamp):
        self._d = d
        self.step = step
        self.ts = ts
        self.dt_h = DT_H
        self.load_kw = float(d.load[step])
        self.pv_kw = float(d.pv[step])
        self.spot_eur_kwh = float(d.spot[step])
        self.import_price = float(d.p_imp[step])
        self.export_price = float(d.p_exp[step])

    def known_prices(self) -> pd.DataFrame:
        d, i = self._d, self.step
        end = int(d.known_end[i])
        return pd.DataFrame(
            {"spot_eur_kwh": d.spot[i:end], "import_price": d.p_imp[i:end], "export_price": d.p_exp[i:end]},
            index=d.frame.index[i:end],
        )

    def history(self) -> pd.DataFrame:
        return self._d.frame.iloc[: self.step]

    def forecasts(self, horizon_steps: int = 96) -> pd.DataFrame:
        d, i = self._d, self.step
        out = d.frame[d.forecast_cols].iloc[i : i + horizon_steps].copy()
        if d.pv_model or d.load_model:
            # errors are drawn per forecast issue (latest 6-hourly issue at or before now), grow with
            # the hours since that issue, and never reuse the noise of another issue
            lay, sl = d.layout, slice(i, i + len(out))
            k = np.arange(len(out))
            lead = (lay.offset[i] + k) * DT_H
            day_rel = lay.day[sl] - lay.issue_day[i]
            if d.pv_model:
                m = d.pv_model
                if "arrays" in m:
                    f, p10, p90 = pv_arrays_forecast(
                        m, [x[sl] for x in d.pv_arr], [x[sl] for x in d.pv_arr_smooth], lay.block[i],
                        int(lay.offset[i]), k, day_rel, lead, d.hours[sl],
                    )
                else:
                    z = issue_z(m["seed"], STREAM_PV, lay.block[i], int(lay.offset[i]), k, day_rel)
                    f, p10, p90 = pv_issue_forecast(d.pv[sl], d.pv_smooth[sl], z, lead, m["kwp"], m["bias"], m["scale"], m["shape_mix"])
                out["pv_forecast_kw"], out["pv_p10_kw"], out["pv_p90_kw"] = f, p10, p90
            if d.load_model:
                m = d.load_model
                z = issue_z(m["seed"], STREAM_LOAD, lay.block[i], int(lay.offset[i]), k, day_rel)
                out["load_forecast_kw"] = load_issue_forecast(out["load_forecast_kw"].to_numpy(), z, lead, m["scale"])
        if d.issued is not None:
            # latest real issue at or before now; quarters without one keep the frame's own column
            kw = d.issued.values(self.ts, i, i + len(out)) / DT_H
            out["load_forecast_kw"] = np.where(np.isnan(kw), out["load_forecast_kw"].to_numpy(), kw)
        return out


@dataclass
class SimResult:
    strategy: str
    steps: pd.DataFrame
    summary: dict

    def daily(self) -> pd.DataFrame:
        s = self.steps
        day = s.index.strftime("%Y-%m-%d")
        g = pd.DataFrame(
            {
                "load_kwh": s["load_kw"] * DT_H,
                "pv_kwh": s["pv_kw"] * DT_H,
                "curtailed_kwh": s["curtailed_kw"] * DT_H,
                "import_kwh": s["import_kw"] * DT_H,
                "export_kwh": s["export_kw"] * DT_H,
                "grid_cost_eur": s["cost_eur"],
                "degradation_eur": s["degradation_eur"],
                "throughput_kwh": s["dc_discharged_kwh"],
            }
        ).groupby(day).sum()
        g["soc_end_kwh"] = s["soc_kwh"].groupby(day).last()
        g.insert(0, "strategy", self.strategy)
        g.index.name = "date"
        return g


def simulate(frame: pd.DataFrame, tariff: TariffParams, battery: BatteryParams, strategy) -> SimResult:
    """Run ``strategy`` over ``frame`` and account energy and money.

    Sign convention of the setpoint ``p`` (AC kW at the battery inverter): + charge,
    - discharge. Grid balance per step: ``import - export = load + standby - (pv - curtailed) + p``.

    Shared inverter limit (``battery.inverter_ac_kw = L``, only when a battery is installed): the AC
    port of the DC-coupled hybrid carries ``pv - curtailed - p`` (PV surplus plus battery discharge
    out, grid charging in) and must stay within +-L. PV and battery efficiencies are already in
    ``pv_kw`` and the efficiency bands, so no separate inverter efficiency is applied (no double
    counting). Discharge is limited to the room PV leaves (``L - pv``), grid charging to
    ``pv + L``; PV above what the battery takes plus ``L`` is curtailed. ``frame["pv_kw"]`` is the
    PV that is available, so strategies and the forecast never see the clipping.
    """
    validate_frame(frame)
    n = len(frame)
    d = _Data(frame, tariff)
    strategy.reset(Context(battery, tariff, n))
    installed = strategy.uses_battery
    standby = battery.standby_kw if installed else 0.0
    soc = battery.initial_soc_kwh
    lo, hi = battery.soc_min_kwh, battery.soc_max_kwh

    limit = battery.inverter_ac_kw if installed else None
    out = {k: np.zeros(n) for k in ("p_req", "p", "soc", "imp", "exp", "dc_in", "dc_out", "cur")}
    stamps = list(frame.index)
    for i in range(n):
        p_req = 0.0
        if installed:
            state = State(i, stamps[i], soc, soc / battery.capacity_kwh)
            p_req = float(strategy.decide(state, Info(d, i, stamps[i])))
            if not np.isfinite(p_req):
                raise ValueError(f"strategy {strategy.name} returned a non-finite setpoint")
        p = min(max(p_req, -battery.max_discharge_kw), battery.max_charge_kw)
        if limit is not None:
            p = max(min(p, d.pv[i] + limit), -max(limit - d.pv[i], 0.0))
        dc_in = dc_out = 0.0
        if p > 1e-9:
            p = min(p, max_ac_for_dc(battery.charge_eff_bands, (hi - soc) / DT_H, True))
            dc_in = p * band_efficiency(battery.charge_eff_bands, p) * DT_H if p > 0 else 0.0
        elif p < -1e-9:
            q = min(-p, max_ac_for_dc(battery.discharge_eff_bands, (soc - lo) / DT_H, False))
            p = -q
            dc_out = q / band_efficiency(battery.discharge_eff_bands, q) * DT_H if q > 0 else 0.0
        else:
            p = 0.0
        soc = min(max(soc + dc_in - dc_out, lo), hi) if installed else soc
        cur = max(d.pv[i] - p - limit, 0.0) if limit is not None else 0.0
        grid = d.load[i] + standby - (d.pv[i] - cur) + p
        out["cur"][i] = cur
        out["p_req"][i], out["p"][i], out["soc"][i] = p_req, p, soc
        out["imp"][i], out["exp"][i] = max(grid, 0.0), max(-grid, 0.0)
        out["dc_in"][i], out["dc_out"][i] = dc_in, dc_out

    steps = pd.DataFrame(
        {
            "load_kw": d.load,
            "pv_kw": d.pv,
            "setpoint_req_kw": out["p_req"],
            "battery_kw": out["p"],
            "soc_kwh": out["soc"],
            "import_kw": out["imp"],
            "export_kw": out["exp"],
            "import_price": d.p_imp,
            "export_price": d.p_exp,
            "dc_charged_kwh": out["dc_in"],
            "dc_discharged_kwh": out["dc_out"],
            "curtailed_kw": out["cur"],
        },
        index=frame.index,
    )
    steps["cost_eur"] = (steps["import_kw"] * steps["import_price"] - steps["export_kw"] * steps["export_price"]) * DT_H
    steps["degradation_eur"] = steps["dc_discharged_kwh"] * battery.degradation_eur_kwh
    steps.attrs["standby_kw"] = standby

    grid_cost = float(steps["cost_eur"].sum())
    credit = tariff.net_metering_credit(d.years, out["imp"], out["exp"], d.p_imp, d.p_exp)
    fixed = tariff.fixed_costs(n * DT_H / 24.0)
    throughput = float(out["dc_out"].sum())
    # Strategies end at different SoC. Value (end - start) SoC at the period's mean
    # import price x top-band discharge efficiency (what the energy would save later).
    end_soc = float(out["soc"][-1])
    soc_value = float(d.p_imp.mean()) * battery.lp_efficiency("top")[1]
    soc_credit = (end_soc - battery.initial_soc_kwh) * soc_value if installed else 0.0
    degradation = float(steps["degradation_eur"].sum())
    summary = {
        "grid_cost_eur": grid_cost,
        "netting_credit_eur": credit,
        "fixed_costs_eur": fixed,
        "net_cost_eur": grid_cost - credit + fixed,
        "degradation_eur": degradation,
        "total_cost_eur": grid_cost - credit + fixed + degradation,
        "curtailed_kwh": float(out["cur"].sum() * DT_H),
        "end_soc_kwh": end_soc if installed else 0.0,
        "soc_adjusted_total_eur": grid_cost - credit + fixed + degradation - soc_credit,
        "import_kwh": float(out["imp"].sum() * DT_H),
        "export_kwh": float(out["exp"].sum() * DT_H),
        "throughput_kwh": throughput,
        "cycles": throughput / battery.capacity_kwh if installed else 0.0,
    }
    return SimResult(strategy.name, steps, summary)
