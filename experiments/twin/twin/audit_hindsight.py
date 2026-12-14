"""Audit step 3: hindsight optimum and self-consumption baseline per quarter and day.

Input: the per-quarter frame of ``audit_loader``, the flows of ``audit_flows`` and
the actual prices of ``audit_prices.rebuild_prices`` (same pricing as the price
step: net metering with the annual cap before ``rules_from``, per-quarter
post-netting terms from it).

Per local calendar day (the LP is solved per day, so the solve time stays
bounded) three costs are valued with ONE accountant (the package's
``self_consumption_compare``) and ONE end-SoC valuation:

* ``actual_cost_eur``: the measured grid flows at the actual prices, plus wear,
  minus the terminal value of the measured end SoC;
* ``hindsight_cost_eur``: the LP with perfect information (real prices, load and
  PV) from the measured SoC at the start of the day;
* ``selfcons_cost_eur``: ``simulate_self_consumption`` on the same problem.

All three start from the measured SoC of the day (so the day boundary carries
the real SoC over, never a simulated one) and use the same terminal value
(median import price of the day, ``TERMINAL_FRAC``, the EmsLP default). Round
trip losses (efficiency of the problem's battery) and wear are in every cost.
The terminal value is booked on the last quarter of the day, so the quarters of a
day sum to the day.

``regret_vs_hindsight_eur = actual - hindsight`` (about >= 0, within
``REGRET_TOLERANCE_EUR``: the LP uses one efficiency band and the measured
quarter flows carry rounding); ``gain_vs_selfcons_eur = selfcons - actual``.
A day with a missing input or an LP that did not solve is ``not_checked``: its
costs are NaN, never zero. Only aggregates leave the process (``hindsight_summary``).
"""

from __future__ import annotations

import importlib
from dataclasses import replace

import numpy as np
import pandas as pd

from . import integration_shim
from .audit_flows import QUARTER_H
from .battery import BatteryParams
from .ems_core import load_ems

TERMINAL_FRAC = 0.8  # same default as strategies.EmsLP
REGRET_TOLERANCE_EUR = 0.05  # per day; hindsight may lose this much to model gaps
TIME_LIMIT_S = 10.0  # per day, as the harness' EmsLP
COST_COLUMNS = (
    "actual_cost_eur",
    "hindsight_cost_eur",
    "selfcons_cost_eur",
    "regret_vs_hindsight_eur",
    "gain_vs_selfcons_eur",
)
QUARTER_COLUMNS = ("day", "status", *COST_COLUMNS)
DAY_COLUMNS = ("status", "quarters", *COST_COLUMNS)
SUMMARY_KEYS = (
    "days_checked",
    "days_not_checked",
    "actual_cost_total_eur",
    "hindsight_cost_total_eur",
    "selfcons_cost_total_eur",
    "regret_total_eur",
    "gain_total_eur",
    "days_regret_below_tolerance",
)
_NEEDED = (
    "pv_kwh",
    "load_kwh",
    "battery_soc_pct",
    "grid_import_kwh",
    "grid_export_kwh",
    "wear_eur",
)


def _modules():
    opt = load_ems("optimizer")
    load_ems("assets")
    battery_mod = importlib.import_module(
        f"{integration_shim.PACKAGE}.ems.assets.battery"
    )
    pv_mod = importlib.import_module(f"{integration_shim.PACKAGE}.ems.assets.pv")
    cmp_mod = importlib.import_module(
        f"{integration_shim.PACKAGE}.ems.insight.self_consumption_compare"
    )
    return opt, battery_mod, pv_mod, cmp_mod


def build_problem(day: pd.DataFrame, params: BatteryParams, soc0_kwh: float):
    """Optimizer ``Problem`` of one day with the real prices, load and PV (as EmsLP)."""
    opt, battery_mod, pv_mod, _ = _modules()
    eta_c, eta_d = params.lp_efficiency("top")
    battery = battery_mod.BatterySpec(
        capacity_kwh=params.capacity_kwh,
        min_soc_frac=params.soc_min_frac,
        max_soc_frac=params.soc_max_frac,
        max_charge_kw=params.max_charge_kw,
        max_discharge_kw=params.max_discharge_kw,
        bands=(
            battery_mod.EfficiencyBand(
                max(params.max_charge_kw, params.max_discharge_kw), eta_c, eta_d
            ),
        ),
        standby_kw=0.0,
        wear_eur_per_dc_kwh=params.degradation_eur_kwh,
    )
    p_imp = day["import_eur_kwh_actual"].to_numpy(float)
    p_exp, _ = opt.clamp_exports(p_imp, day["export_eur_kwh_actual"].to_numpy(float))
    slope = TERMINAL_FRAC * float(np.median(p_imp)) * eta_d
    terminal = opt.TerminalValue(
        usable_kwh=battery.usable_kwh, breakpoints_kwh=(), slopes_eur_kwh=(slope,)
    )
    inverter = pv_mod.InverterSpec(
        max_ac_kw=params.inverter_ac_kw if params.inverter_ac_kw else 1e6,
        curtail_supported=params.inverter_ac_kw is not None,
    )
    return opt.Problem(
        steps=len(day),
        step_h=QUARTER_H,
        import_price=p_imp,
        export_price=p_exp,
        load_kwh=day["load_kwh"].to_numpy(float) + params.standby_kw * QUARTER_H,
        pv_kwh=day["pv_kwh"].to_numpy(float),
        battery=battery,
        inverter=inverter,
        soc0_kwh=soc0_kwh,
        terminal=terminal,
    )


def _soc_kwh(pct: float, params: BatteryParams) -> float:
    return min(
        max(pct / 100.0 * params.capacity_kwh, params.soc_min_kwh), params.soc_max_kwh
    )


def _end_value(problem, end_soc_kwh: float) -> float:
    lo = problem.battery.capacity_kwh * problem.battery.min_soc_frac
    return float(problem.terminal.value(end_soc_kwh - lo))


def _selfcons_quarters(problem, cmp_mod) -> np.ndarray:
    """Per-quarter operating cost of the baseline: differences of growing prefixes."""
    cum = [0.0]
    for k in range(1, problem.steps + 1):
        sub = replace(
            problem,
            steps=k,
            import_price=problem.import_price[:k],
            export_price=problem.export_price[:k],
            load_kwh=problem.load_kwh[:k],
            pv_kwh=problem.pv_kwh[:k],
        )
        r = cmp_mod.simulate_self_consumption(sub)
        cum.append(r.import_cost_eur - r.export_revenue_eur + r.wear_eur)
    return np.diff(cum)


def _day(day: pd.DataFrame, params: BatteryParams):
    """Quarter costs ``(actual, hindsight, selfcons)`` of one day, or None."""
    opt, _, _, cmp_mod = _modules()
    prices = day[["import_eur_kwh_actual", "export_eur_kwh_actual"]]
    if day[list(_NEEDED)].isna().any().any() or prices.isna().any().any():
        return None
    soc0 = _soc_kwh(float(day["battery_soc_pct"].iloc[0]), params)
    soc_end = _soc_kwh(float(day["battery_soc_pct"].iloc[-1]), params)
    problem = build_problem(day, params, soc0)
    try:
        sol = opt.build_and_solve(problem, time_limit_s=TIME_LIMIT_S)
    except (opt.SolveError, opt.SolveTimeout):
        return None
    p_imp = np.asarray(problem.import_price, float)
    p_exp = np.asarray(problem.export_price, float)
    eta_d = problem.battery.bands[-1].eta_discharge
    wear_rate = problem.battery.wear_eur_per_dc_kwh
    hind = (
        sol.import_kwh * p_imp
        - sol.export_kwh * p_exp
        + sol.discharge_ac_kwh / eta_d * wear_rate
    ).astype(float)
    hind[-1] -= _end_value(problem, float(sol.end_soc_kwh))
    actual = (
        day["grid_import_kwh"].to_numpy(float) * p_imp
        - day["grid_export_kwh"].to_numpy(float) * p_exp
        + day["wear_eur"].to_numpy(float)
    )
    actual[-1] -= _end_value(problem, soc_end)
    base = _selfcons_quarters(problem, cmp_mod)
    base[-1] -= _end_value(
        problem, cmp_mod.simulate_self_consumption(problem).end_soc_kwh
    )
    return actual, hind, base


def hindsight_audit(
    frame: pd.DataFrame,
    flows: pd.DataFrame,
    prices: pd.DataFrame,
    params: BatteryParams | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per-quarter and per-day tables (``QUARTER_COLUMNS`` / ``DAY_COLUMNS``)."""
    p = params or BatteryParams()
    data = pd.concat(
        [
            frame[["pv_kwh", "load_kwh", "battery_soc_pct"]],
            flows[["grid_import_kwh", "grid_export_kwh", "wear_eur"]],
            prices[["import_eur_kwh_actual", "export_eur_kwh_actual"]],
        ],
        axis=1,
    )
    days = pd.Index(data.index.tz_convert("Europe/Amsterdam").date, name="day")
    out = pd.DataFrame(np.nan, index=data.index, columns=list(COST_COLUMNS))
    out.insert(0, "status", "not_checked")
    out.insert(0, "day", days)
    for day_key in days.unique():
        sel = np.asarray(days == day_key)
        res = _day(data[sel], p)
        if res is None:
            continue
        actual, hind, base = res
        out.loc[sel, "actual_cost_eur"] = actual
        out.loc[sel, "hindsight_cost_eur"] = hind
        out.loc[sel, "selfcons_cost_eur"] = base
        out.loc[sel, "status"] = "checked"
    out["regret_vs_hindsight_eur"] = out["actual_cost_eur"] - out["hindsight_cost_eur"]
    out["gain_vs_selfcons_eur"] = out["selfcons_cost_eur"] - out["actual_cost_eur"]
    return out[list(QUARTER_COLUMNS)], daily_table(out)


def daily_table(quarters: pd.DataFrame) -> pd.DataFrame:
    """Sum the quarters per day; a day with any NaN quarter stays NaN (not zero)."""
    rows = {}
    for day, g in quarters.groupby("day", sort=True):
        ok = bool((g["status"] == "checked").all())
        rows[day] = {
            "status": "checked" if ok else "not_checked",
            "quarters": len(g),
            **{c: float(g[c].sum()) if ok else np.nan for c in COST_COLUMNS},
        }
    return pd.DataFrame.from_dict(rows, orient="index", columns=list(DAY_COLUMNS))


def hindsight_summary(days: pd.DataFrame) -> dict:
    """Counts and totals over the checked days only (no per-day values)."""
    ok = days[days["status"] == "checked"]

    def total(c):
        return round(float(ok[c].sum()), 6) if len(ok) else None

    return {
        "days_checked": len(ok),
        "days_not_checked": int(len(days) - len(ok)),
        "actual_cost_total_eur": total("actual_cost_eur"),
        "hindsight_cost_total_eur": total("hindsight_cost_eur"),
        "selfcons_cost_total_eur": total("selfcons_cost_eur"),
        "regret_total_eur": total("regret_vs_hindsight_eur"),
        "gain_total_eur": total("gain_vs_selfcons_eur"),
        "days_regret_below_tolerance": int(
            (ok["regret_vs_hindsight_eur"] < -REGRET_TOLERANCE_EUR).sum()
        ),
    }
