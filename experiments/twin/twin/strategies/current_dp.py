"""``current_integration``: the production planner (``economic.solve``) run offline.

At every quarter the strategy rebuilds the inputs the production coordinator would have had
(``coordinator.py`` ``_economic_plan`` / ``_solve_economic``) from information known at that
time only, calls the production DP and maps the FIRST interval of the plan to a battery
setpoint with the production execution rules. See ``CURRENT_DP.md`` for the mapping and
every simplification.

Information discipline: prices = ``info.known_prices()`` (day-ahead horizon); load and PV
forecast = same-quarter-of-day mean over the previous ``forecast_days`` days of
``info.history()`` (or the frame's forecast columns when present); SoC = ``state``. The live
meter reading ``info.load_kw`` / ``info.pv_kw`` is used only by the 60 s correction loop
model (it may reduce a grid charge, never add import).

``forecast_mode='oracle'`` hands the true future load/PV to the DP. It is a diagnostic for the
discretisation measurement, never a result.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from .. import integration_shim
from ..frame import DT_H
from ..simulator import Context, Info, State
from .base import Strategy

integration_shim.load()
from custom_components.alpha_ems_manager import economic as ec  # noqa: E402
from custom_components.alpha_ems_manager.battery import build_limits  # noqa: E402
from custom_components.alpha_ems_manager.const import (  # noqa: E402
    DEFAULT_BATTERY_MIN_SOC_PERCENT,
    DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    TERMINAL_LOOKAHEAD_INTERVALS,
)
from custom_components.alpha_ems_manager.reserve import (  # noqa: E402
    build_reserve_reachable,
    uncertainty_margin,
)
from custom_components.alpha_ems_manager.simulation import IntervalDemand  # noqa: E402

PRODUCTION_MIN_TRADE_GAIN_EUR = 0.10  # const.py:2144
PRODUCTION_THROUGHPUT_COST_EUR_KWH = 0.0  # const.py:2203
SLOTS = 96


@dataclass(frozen=True)
class CurrentDPParams:
    """Production defaults; every field is a flag."""

    round_trip_efficiency_percent: float = DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT
    min_trade_gain_eur: float = PRODUCTION_MIN_TRADE_GAIN_EUR
    degradation_eur_kwh: float = PRODUCTION_THROUGHPUT_COST_EUR_KWH
    grid_charge_margin_eur_kwh: float = 0.0
    allow_grid_charging: bool = True
    allow_battery_export: bool = True
    min_soc_percent: float = DEFAULT_BATTERY_MIN_SOC_PERCENT
    forecast_days: int = 7
    forecast_mode: str = "history"  # "history" (causal) | "oracle" (diagnostic)
    mae_kwh_per_interval: float | None = None
    lookahead: int = TERMINAL_LOOKAHEAD_INTERVALS
    #: production re-plans every quarter (1). >1 reuses the later intervals of the last plan
    #: (a speed-up for the year run: one DP call is ~1 s of pure Python).
    replan_every: int = 1
    #: ``None`` = production's ``select_bucket_kwh`` (0.15-0.40 kWh); a number overrides it (measurement only)
    bucket_kwh: float | None = None


class CurrentIntegration(Strategy):
    name = "current_integration"

    def __init__(self, params: CurrentDPParams | None = None, oracle_frame=None):
        self.p = params or CurrentDPParams()
        if self.p.forecast_mode not in ("history", "oracle"):
            raise ValueError("forecast_mode must be 'history' or 'oracle'")
        if self.p.forecast_mode == "oracle" and oracle_frame is None:
            raise ValueError("forecast_mode='oracle' needs oracle_frame")
        self._oracle = oracle_frame
        self.diagnostics = {"solves": 0, "solve_time_s": 0.0, "simultaneous_steps": 0, "statuses": set()}
        self.call_times_s: list[float] = []
        self.actions: dict[str, int] = {}
        self._plan_step = -1
        self._plan = None

    # ---------------------------------------------------------------- lifecycle
    def reset(self, ctx: Context) -> None:
        b = ctx.battery
        self._standby_kw = b.standby_kw
        self._limits, reason = build_limits(
            capacity_kwh=b.capacity_kwh,
            max_charge_kw=b.max_charge_kw,
            max_discharge_kw=b.max_discharge_kw,
            round_trip_efficiency_percent=self.p.round_trip_efficiency_percent,
            max_soc_percent=b.soc_max_frac * 100.0,
        )
        if self._limits is None:
            raise ValueError(f"production build_limits refused the battery: {reason}")
        self._floor = self._limits.energy_for_soc(self.p.min_soc_percent)
        self._bucket, _rule = ec.select_bucket_kwh(self._limits, floor_energy_kwh=self._floor)
        if self.p.bucket_kwh is not None:
            self._bucket = self.p.bucket_kwh
        self._table = ec.build_physics_table(self._limits, floor_energy_kwh=self._floor, bucket_kwh=self._bucket)
        if self._table is None:
            raise ValueError("production build_physics_table returned None")
        self.call_times_s = []
        self.actions = {}
        self.diagnostics.update(solves=0, solve_time_s=0.0)
        self._plan = None

    # --------------------------------------------------------------- forecasts
    def _profile(self, info: Info):
        """Causal same-slot mean of the last ``forecast_days`` days -> (load, pv) per slot (kW)."""
        h = info.history()
        n = min(len(h), self.p.forecast_days * SLOTS)
        load = np.full(SLOTS, np.nan)
        pv = np.full(SLOTS, np.nan)
        if n == 0:
            return load, pv
        t = h.iloc[-n:]
        local = t.index.tz_localize(None)
        slot = (local.hour * 4 + local.minute // 15).to_numpy()
        lv, pvv = t["load_kw"].to_numpy(float), t["pv_kw"].to_numpy(float)
        cnt = np.bincount(slot, minlength=SLOTS).astype(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            load = np.where(cnt > 0, np.bincount(slot, lv, SLOTS) / cnt, np.nan)
            pv = np.where(cnt > 0, np.bincount(slot, pvv, SLOTS) / cnt, np.nan)
        return load, pv

    def _demands(self, info: Info, n: int, today_count: int, first_index: int):
        ts = info.ts
        if self.p.forecast_mode == "oracle":
            sl = slice(info.step, info.step + n)
            loads = self._oracle["load_kw"].to_numpy(float)[sl]
            pvs = self._oracle["pv_kw"].to_numpy(float)[sl]
            loads = np.pad(loads, (0, n - len(loads)), constant_values=np.nan)
            pvs = np.pad(pvs, (0, n - len(pvs)), constant_values=np.nan)
        else:
            pl, pp = self._profile(info)
            slot0 = ts.hour * 4 + ts.minute // 15
            slots = (slot0 + np.arange(n)) % SLOTS
            loads, pvs = pl[slots], pp[slots]
            cols = info.forecasts(n)
            if "load_forecast_kw" in cols:
                v = cols["load_forecast_kw"].to_numpy(float)
                loads[: len(v)] = v
            if "pv_forecast_kw" in cols:
                v = cols["pv_forecast_kw"].to_numpy(float)
                pvs[: len(v)] = v
            if np.isnan(loads[0]):  # no history yet: the only causal figure is the live reading
                loads[np.isnan(loads)] = info.load_kw
        out = []
        for k in range(n):
            load = None if np.isnan(loads[k]) else float(loads[k]) * DT_H
            pv = None if np.isnan(pvs[k]) else float(pvs[k]) * DT_H
            out.append(IntervalDemand(index=first_index + k, baseline_kwh=load, pv_kwh=pv))
        return tuple(out)

    # -------------------------------------------------------------------- plan
    def plan(self, state: State, info: Info):
        """Production DP over the known price horizon; returns the ``EconomicPlan``."""
        kp = info.known_prices()
        n_priced = len(kp)
        n = n_priced + self.p.lookahead
        ts = info.ts
        midnight = ts.normalize()
        first_index = int((ts - midnight).total_seconds() // 900)
        today_count = int((_next_midnight(midnight) - midnight).total_seconds() // 900)
        demands = self._demands(info, n, today_count, first_index)
        imp = kp["import_price"].to_numpy(float)
        exp = kp["export_price"].to_numpy(float)
        prices = tuple(
            ec.IntervalPrice(import_eur_kwh=float(imp[k]), export_eur_kwh=float(exp[k])) if k < n_priced else ec.IntervalPrice()
            for k in range(n)
        )
        return self._solve(state.soc_kwh, demands, prices, today_count)

    def _solve(self, start_energy, demands, prices, today_count, *, reserve="reachability", terminal_floor=None, flat_terminal=False):
        L, floor, p = self._limits, self._floor, self.p
        actionable = ec.actionable_intervals(demands, prices)
        if reserve == "reachability":
            probe = build_reserve_reachable(
                limits=L, floor_energy_kwh=floor, demands=demands, grid_credit_intervals=actionable
            )
            margin = uncertainty_margin(
                probe, mae_kwh_per_interval=p.mae_kwh_per_interval, usable_capacity_kwh=L.capacity_kwh
            )
            reach = build_reserve_reachable(
                limits=L,
                floor_energy_kwh=floor + margin.total_dc_kwh,
                demands=demands,
                grid_credit_intervals=actionable,
            )
            curve = tuple(e.required_dc_kwh for e in reach.intervals)
        else:  # "floor": a flat floor, used by the discretisation measurement
            curve = tuple(floor for _ in demands)
        horizon = ec.build_horizon(demands=demands, prices=prices, required_reserve_kwh=curve, table=self._table)
        if not horizon.intervals:
            return None
        edge = ec.edge_value_eur_per_kwh(prices[:actionable], discharge_efficiency=L.discharge_efficiency)
        creditable = ec.edge_creditable_energy_kwh(
            ceiling_kwh=L.energy_for_soc(L.max_soc_percent),
            forecast_surplus_kwh=sum(d.surplus_kwh for d in demands[:actionable]),
        )
        if reserve == "floor":  # measurement: no value for energy left at the end
            edge, creditable = 0.0, 0.0
        tv = None
        if reserve == "reachability" and not flat_terminal:  # flat_terminal: the replay harness' beta.34 credit
            win = ec.post_horizon_window(
                demands, prices, horizon_intervals=actionable, today_interval_count=today_count, lookahead=p.lookahead
            )
            export_edge = 0.0
            if p.allow_battery_export:
                for price in reversed(prices[:actionable]):
                    if price.export_eur_kwh is not None:
                        export_edge = max(0.0, price.export_eur_kwh)
                        break
            tv = ec.TerminalValue(
                demand_ac_kwh=win.demand_ac_kwh,
                displaced_price_eur_kwh=win.displaced_price_eur_kwh,
                export_price_eur_kwh=export_edge,
                discharge_efficiency=L.discharge_efficiency or 1.0,
                edge_value_eur_per_kwh=edge,
                edge_creditable_kwh=creditable,
                window_basis=win.basis,
                window_intervals=win.intervals,
                window_stopped_by=win.stopped_by,
            )
        actions = {ECONOMIC_ACTION_DISCHARGE, ECONOMIC_ACTION_CURTAIL}
        if p.allow_grid_charging:
            actions.add(ECONOMIC_ACTION_CHARGE)
        if p.allow_battery_export:
            actions.add(ECONOMIC_ACTION_EXPORT)
        t0 = time.perf_counter()
        plan = ec.solve(
            table=self._table,
            horizon=horizon,
            start_energy_kwh=start_energy,
            terminal_floor_kwh=floor if terminal_floor is None else terminal_floor,
            minimum_trade_gain_eur=p.min_trade_gain_eur,
            permitted=frozenset(actions),
            grid_charge_margin_eur_per_kwh=p.grid_charge_margin_eur_kwh,
            battery_throughput_cost_eur_per_kwh=p.degradation_eur_kwh,
            edge_value_eur_per_kwh=edge,
            edge_creditable_kwh=creditable,
            terminal_value=tv,
            floor_energy_kwh=floor,
            # production: ambient is modelled only when export is not permitted
            ambient_self_consumption=not p.allow_battery_export,
        )
        dt = time.perf_counter() - t0
        self.call_times_s.append(dt)
        self.diagnostics["solves"] += 1
        self.diagnostics["solve_time_s"] += dt
        return plan

    # --------------------------------------------------------------- execution
    def setpoint_from_plan(self, plan, info: Info, k: int = 0) -> float:
        """Map plan interval ``k`` (0 = the first) to a battery setpoint (+ charge, - discharge, kW AC).

        * ``charge`` (grid purchase): constant power of the planned energy, but the 60 s
          correction loop may only reduce import: the charge is capped so that grid import
          never exceeds the planned import of the quarter.
        * ``export``: constant discharge power of the planned battery AC energy.
        * everything else (hold, discharge = serve load, curtail, idle): NO command; the
          inverter's own self-consumption runs.
        """
        if plan is None or not plan.available or not plan.intervals:
            return self._self_consumption(info)
        first = plan.intervals[min(k, len(plan.intervals) - 1)]
        self.actions[first.action] = self.actions.get(first.action, 0) + 1
        if first.action == ECONOMIC_ACTION_CHARGE and self.p.allow_grid_charging:
            planned = first.battery_charge_ac_kwh / DT_H
            net_house = info.load_kw + self._standby_kw - info.pv_kw  # live reading
            planned_import = first.grid_import_kwh / DT_H
            cap = max(0.0, planned_import - net_house)
            return float(max(0.0, min(planned, cap)))
        if first.action == ECONOMIC_ACTION_EXPORT and self.p.allow_battery_export:
            return -float(first.battery_discharge_ac_kwh / DT_H)
        return self._self_consumption(info)

    def _self_consumption(self, info: Info) -> float:
        return info.pv_kw - info.load_kw - self._standby_kw

    def decide(self, state: State, info: Info) -> float:
        k = state.step - self._plan_step
        if self._plan is None or k >= self.p.replan_every or k >= len(self._plan.intervals):
            self._plan, self._plan_step, k = self.plan(state, info), state.step, 0
        return self.setpoint_from_plan(self._plan, info, k)

    def runtime_stats(self) -> dict:
        t = np.asarray(self.call_times_s or [0.0])
        return {
            "dp_calls": len(self.call_times_s),
            "dp_mean_ms": round(float(t.mean()) * 1000, 2),
            "dp_p95_ms": round(float(np.percentile(t, 95)) * 1000, 2),
            "dp_max_ms": round(float(t.max()) * 1000, 2),
        }


def _next_midnight(midnight):
    import pandas as pd

    return (midnight.tz_localize(None) + pd.Timedelta(days=1)).tz_localize(midnight.tz)


#: Named settings for the settings-and-discretisation experiment (``CURRENT_DP_SETTINGS.md``).
#: Each profile is a full set of overrides on top of ``CurrentDPParams``; the bucket is applied by
#: ``CurrentIntegration.reset`` after production's ``select_bucket_kwh`` (no patching of ``economic``).
DP_PROFILES: dict[str, dict] = {
    "production": {},
    "live": {  # P0: the live installation's settings, production bucket
        "min_trade_gain_eur": 0.20, "grid_charge_margin_eur_kwh": 0.05, "degradation_eur_kwh": 0.0,
        "allow_grid_charging": True, "allow_battery_export": True,
    },
    "degradation": {  # P1: P0 + 0.015 EUR/kWh AC throughput cost (= ~0.03 EUR/kWh DC discharged), no trade gate
        "min_trade_gain_eur": 0.0, "grid_charge_margin_eur_kwh": 0.05, "degradation_eur_kwh": 0.015,
        "allow_grid_charging": True, "allow_battery_export": True,
    },
    "fine": {  # P2: P1 + 0.10 kWh bucket
        "min_trade_gain_eur": 0.0, "grid_charge_margin_eur_kwh": 0.05, "degradation_eur_kwh": 0.015,
        "allow_grid_charging": True, "allow_battery_export": True, "bucket_kwh": 0.10,
    },
    "matched-eff": {  # P3: P2 + DP round trip = the twin's high-band effective value (0.94 * 0.94 ~ 0.88)
        "min_trade_gain_eur": 0.0, "grid_charge_margin_eur_kwh": 0.05, "degradation_eur_kwh": 0.015,
        "allow_grid_charging": True, "allow_battery_export": True, "bucket_kwh": 0.10,
        "round_trip_efficiency_percent": 88.0,
    },
}


def add_cli_args(ap) -> None:
    """``--dp-*`` flags of ``current_integration`` (defaults = production defaults).

    ``--dp-profile`` selects a named set (``DP_PROFILES``); an explicitly given flag overrides it.
    """
    d = CurrentDPParams()
    ap.add_argument("--dp-profile", choices=sorted(DP_PROFILES), default="production",
                    help="named DP settings; explicit --dp-* flags override it")
    ap.add_argument("--dp-bucket-kwh", type=float, default=None, help="SoC bucket in kWh (default: production select_bucket_kwh)")
    ap.add_argument("--dp-min-trade-gain", type=float, default=None, help=f"EUR per run (production {d.min_trade_gain_eur})")
    ap.add_argument("--dp-degradation-eur-kwh", type=float, default=None, help="DP throughput cost per AC kWh, both directions (production 0)")
    ap.add_argument("--dp-round-trip-percent", type=float, default=None, help="production 90, split evenly")
    ap.add_argument("--dp-grid-charge-margin", type=float, default=None)
    ap.add_argument("--dp-no-grid-charge", action="store_true", help="production default is OFF; the twin default is ON")
    ap.add_argument("--dp-no-export", action="store_true", help="production default is OFF; the twin default is ON")
    ap.add_argument("--dp-forecast-days", type=int, default=None, help=f"history days for the load/PV profile ({d.forecast_days})")
    ap.add_argument("--dp-replan-every", type=int, default=None, help="quarters between DP calls (production 1)")


def from_args(args) -> CurrentIntegration:
    kw = dict(DP_PROFILES[getattr(args, "dp_profile", "production")])
    for flag, field in (
        ("dp_bucket_kwh", "bucket_kwh"),
        ("dp_min_trade_gain", "min_trade_gain_eur"),
        ("dp_degradation_eur_kwh", "degradation_eur_kwh"),
        ("dp_round_trip_percent", "round_trip_efficiency_percent"),
        ("dp_grid_charge_margin", "grid_charge_margin_eur_kwh"),
        ("dp_forecast_days", "forecast_days"),
        ("dp_replan_every", "replan_every"),
    ):
        v = getattr(args, flag, None)
        if v is not None:
            kw[field] = v
    if getattr(args, "dp_no_grid_charge", False):
        kw["allow_grid_charging"] = False
    if getattr(args, "dp_no_export", False):
        kw["allow_battery_export"] = False
    return CurrentIntegration(CurrentDPParams(**kw))


# --------------------------------------------------------------------------- discretisation
class FixedPlan(Strategy):
    """Replays a precomputed battery setpoint series (used to cost an open-loop DP plan)."""

    name = "fixed_plan"

    def __init__(self, setpoints_kw):
        self._sp = list(setpoints_kw)

    def decide(self, state: State, info: Info) -> float:
        return float(self._sp[state.step])


def open_loop_dp_day(frame, tariff, battery, params: CurrentDPParams):
    """One perfect-information DP solve over ``frame`` (same conditions as the LP).

    Constant efficiency, zero ``min_trade_gain``, flat floor reserve instead of the
    reachability curve, no terminal credit, start SoC = floor = terminal floor, true
    load/PV as forecast. Returns the setpoints (kW) and the plan.
    """
    from ..simulator import Context

    strat = CurrentIntegration(params)
    strat.reset(Context(battery, tariff, len(frame)))
    load = frame["load_kw"].to_numpy(float) * DT_H
    pv = frame["pv_kw"].to_numpy(float) * DT_H
    spot = frame["spot_eur_kwh"].to_numpy(float)
    imp, exp = np.asarray(tariff.import_price(spot), float), np.asarray(tariff.export_price(spot), float)
    demands = tuple(IntervalDemand(index=k, baseline_kwh=float(load[k]), pv_kwh=float(pv[k])) for k in range(len(frame)))
    prices = tuple(ec.IntervalPrice(import_eur_kwh=float(imp[k]), export_eur_kwh=float(exp[k])) for k in range(len(frame)))
    plan = strat._solve(strat._floor, demands, prices, len(frame), reserve="floor")
    sp = [0.0] * len(frame)
    for k, iv in enumerate(plan.intervals):
        sp[k] = (iv.battery_charge_ac_kwh - iv.battery_discharge_ac_kwh) / DT_H
    return sp, plan, strat


def discretisation_gap(days, year=2025, seed=42, bucket_kwh=None):
    """DP vs perfect-foresight LP on single days. Returns a list of per-day dicts."""
    from ..battery import INF, BatteryParams
    from ..simulator import simulate
    from ..synthetic import generate
    from ..tariff import TariffParams
    from .lp import PerfectForesightLP
    from .simple import NoBattery

    eff = DEFAULT_BATTERY_ROUND_TRIP_EFFICIENCY_PERCENT / 100.0
    one_way = eff**0.5
    tariff = TariffParams.scenario("2027")
    battery = BatteryParams(
        charge_eff_bands=((INF, one_way),), discharge_eff_bands=((INF, one_way),),
        standby_w=0.0, initial_soc_frac=0.20, degradation_eur_kwh=0.0,
    )
    full = generate(year=year, seed=seed)
    params = CurrentDPParams(min_trade_gain_eur=0.0, degradation_eur_kwh=0.0, bucket_kwh=bucket_kwh)
    rows = []
    for day in days:
        f = full.loc[day]
        base = simulate(f, tariff, battery, NoBattery()).summary["total_cost_eur"]
        lp = simulate(f, tariff, battery, PerfectForesightLP(f, tariff, battery)).summary["total_cost_eur"]
        sp, plan, strat = open_loop_dp_day(f, tariff, battery, params)
        strat_bucket = round(strat._bucket, 4)
        dp = simulate(f, tariff, battery, FixedPlan(sp)).summary["total_cost_eur"]
        rows.append({
            "day": day, "bucket_kwh": strat_bucket, "no_battery_eur": base, "lp_eur": lp, "dp_eur": dp,
            "dp_plan_cost_eur": plan.cost_eur, "dp_end_soc_kwh": plan.end_energy_dc_kwh, "gap_eur": dp - lp,
            "gap_pct_of_lp_savings": 100.0 * (dp - lp) / (base - lp) if base - lp > 1e-9 else float("nan"),
        })
    return rows


def replan_sensitivity(windows, year=2025, seed=42):
    """Cost of ``current_integration`` re-planning every quarter (production) vs every 4th."""
    from ..battery import BatteryParams
    from ..simulator import simulate
    from ..synthetic import generate
    from ..tariff import TariffParams

    full, tariff, battery, rows = generate(year=year, seed=seed), TariffParams.scenario("2027"), BatteryParams(), []
    for w in windows:
        a, b = w.split(":")
        f = full.loc[a:b]
        out = {"window": w}
        for every in (1, 4):
            s = CurrentIntegration(CurrentDPParams(replan_every=every))
            out[f"total_eur_replan_{every}"] = simulate(f, tariff, battery, s).summary["total_cost_eur"]
            out[f"dp_mean_ms_replan_{every}"] = s.runtime_stats()["dp_mean_ms"]
        rows.append(out)
    return rows


def _main() -> None:
    import argparse
    import json

    ap = argparse.ArgumentParser(prog="python -m twin.strategies.current_dp", description=discretisation_gap.__doc__)
    ap.add_argument("--days", default="2025-01-15,2025-04-10,2025-06-18,2025-10-08")
    ap.add_argument("--out")
    ap.add_argument("--bucket-kwh", type=float, help="override the production bucket (sensitivity)")
    ap.add_argument("--replan-check", help="comma list of START:END windows; prints replan 1 vs 4 instead")
    a = ap.parse_args()
    if a.replan_check:
        import json

        print(json.dumps(replan_sensitivity(a.replan_check.split(",")), indent=1))
        return
    rows = discretisation_gap([d for d in a.days.split(",") if d], bucket_kwh=a.bucket_kwh)
    head = "| Day | bucket kWh | no_battery € | LP € | DP € | DP − LP € | gap % of LP savings |\n|---|---|---|---|---|---|---|"
    body = "\n".join(
        f"| {r['day']} | {r['bucket_kwh']} | {r['no_battery_eur']:.4f} | {r['lp_eur']:.4f} | {r['dp_eur']:.4f} "
        f"| {r['gap_eur']:+.4f} | {r['gap_pct_of_lp_savings']:.2f} |"
        for r in rows
    )
    print(head + "\n" + body)
    if a.out:
        from pathlib import Path

        Path(a.out).write_text(json.dumps({"rows": rows, "external_files_sha256": "none"}, indent=2, default=float) + "\n")


if __name__ == "__main__":
    _main()
