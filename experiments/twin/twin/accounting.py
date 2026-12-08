"""Financial breakdown per strategy, per month and per season.

Everything is derived from the simulated per-quarter frame (``SimResult.steps``) so the
numbers reconcile with ``summary.json``: ``soc_adjusted_net_cost_eur`` equals the simulator's
``soc_adjusted_total_eur``. Allocation and attribution rules below are *approximations*.

Energy-flow allocation (per quarter, AC side, demand = load + standby):
  1. PV serves demand first; 2. remaining PV surplus charges the battery (``pv_to_battery``),
  the rest of the charge comes from the grid (``grid_to_battery``); 3. battery discharge serves
  the demand not covered by PV (``battery_to_load``), the rest is exported (``battery_to_grid``).
  The simulator never charges and discharges in the same quarter.

Losses: ``ac_charged - ac_discharged - dSoC x eta_d(top) + standby`` (kWh), i.e. conversion losses
plus standby draw; dSoC is valued in AC terms with the top-band discharge efficiency (the same
one used for the SoC adjustment). Valued at the import price of the quarter.

Degradation: ``degradation_eur_kwh`` is applied to DC energy *discharged* only (see README).

Missed vs perfect foresight (PF): ``missed_vs_pf_eur`` = SoC-adjusted net cost of the strategy minus
that of PF. The gap is split per quarter with simple counterfactual rules:
  (c) ``negative_price``: quarters with a negative export price: the strategy's cost (grid cost +
      degradation) minus PF's in those quarters;
  (a) ``arbitrage``: in all other quarters of a day on which PF grid-charges >= 0.5 kWh: the same
      cost difference;
  (b) ``self_consumption``: other days on which the strategy both exported and imported energy
      (PV given away while grid energy was bought later): the same cost difference;
  ``other``: everything else, including the difference in end-of-period SoC value and forecast
  or physics effects. For ``rbc_price_threshold`` it is large mainly because that strategy
  grid-charges on days where perfect foresight does not charge (plus the end-SoC difference).
  The buckets add up to ``missed_vs_pf_eur`` by construction.
Net-metering credit (2026 scenario) and fixed costs exist only in the annual figures.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .frame import DT_H

SEASONS = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
           6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}
PF_NAME = "perfect_foresight_lp"
NOBATT = "no_battery"
GRID_CHARGE_DAY_KWH = 0.5
BUCKETS = ("arbitrage", "self_consumption", "negative_price", "other")


def quarter_table(steps: pd.DataFrame, battery, standby_kw: float | None = None) -> pd.DataFrame:
    """Per-quarter energy and money columns for one simulated strategy."""
    standby_kw = steps.attrs.get("standby_kw", 0.0) if standby_kw is None else standby_kw
    n = len(steps)
    demand = steps["load_kw"].to_numpy() * DT_H + standby_kw * DT_H
    curtailed = steps["curtailed_kw"].to_numpy() * DT_H if "curtailed_kw" in steps else np.zeros(n)
    pv = steps["pv_kw"].to_numpy() * DT_H - curtailed  # PV that reached the AC side / the battery
    p = steps["battery_kw"].to_numpy()
    chg, dis = np.maximum(p, 0.0) * DT_H, np.maximum(-p, 0.0) * DT_H
    imp, exp = steps["import_kw"].to_numpy() * DT_H, steps["export_kw"].to_numpy() * DT_H
    p_imp, p_exp = steps["import_price"].to_numpy(), steps["export_price"].to_numpy()
    pv_to_load = np.minimum(pv, demand)
    pv_to_bat = np.minimum(chg, pv - pv_to_load)
    bat_to_load = np.minimum(dis, demand - pv_to_load)
    soc = steps["soc_kwh"].to_numpy()
    d_soc = np.diff(soc, prepend=battery.initial_soc_kwh)
    eta_d = battery.lp_efficiency("top")[1]
    standby = np.full(n, standby_kw * DT_H)
    loss = chg - dis - d_soc * eta_d + standby
    t = pd.DataFrame(
        {
            "import_kwh": imp, "export_kwh": exp,
            "import_cost_eur": imp * p_imp, "export_revenue_eur": exp * p_exp,
            "ac_charged_kwh": chg, "ac_discharged_kwh": dis, "standby_kwh": standby,
            "grid_to_battery_kwh": chg - pv_to_bat, "pv_to_battery_kwh": pv_to_bat,
            "battery_to_load_kwh": bat_to_load, "battery_to_grid_kwh": dis - bat_to_load,
            "curtailed_kwh": curtailed,
            "losses_kwh": loss, "losses_value_eur": loss * p_imp,
            "dc_discharged_kwh": steps["dc_discharged_kwh"].to_numpy(),
            "degradation_eur": steps["degradation_eur"].to_numpy(),
            "d_soc_kwh": d_soc,
            "neg_price": p_exp < 0,
        },
        index=steps.index,
    )
    t["grid_cost_eur"] = t["import_cost_eur"] - t["export_revenue_eur"]
    return t


def _soc_value(steps, battery) -> float:
    return float(steps["import_price"].mean()) * battery.lp_efficiency("top")[1]


def _sum_fields(g: pd.DataFrame) -> dict:
    cols = [c for c in g.columns if c not in ("neg_price", "d_soc_kwh", "soc_adjustment_eur")]
    return {c: float(g[c].sum()) for c in cols}


def _finish(f: dict, soc_adj: float, credit: float = 0.0, fixed: float = 0.0) -> dict:
    f["netting_credit_eur"], f["fixed_costs_eur"] = credit, fixed
    f["net_cost_eur"] = f["import_cost_eur"] - f["export_revenue_eur"] - credit + fixed + f["degradation_eur"]
    f["soc_adjustment_eur"] = soc_adj
    f["soc_adjusted_net_cost_eur"] = f["net_cost_eur"] + soc_adj
    return f


def _periods(index):
    return {"monthly": index.strftime("%Y-%m"), "seasonal": index.month.map(SEASONS)}


def build_accounting(results: dict, battery) -> dict:
    """``results``: name -> SimResult. Returns name -> {annual, monthly, seasonal}."""
    tables = {n: quarter_table(r.steps, battery) for n, r in results.items()}
    for n, r in results.items():
        t = tables[n]
        t["soc_adjustment_eur"] = -t["d_soc_kwh"] * _soc_value(r.steps, battery)
    base, pf = tables.get(NOBATT), tables.get(PF_NAME)
    # per-quarter bucket for the gap to PF
    out: dict = {}
    for n, r in results.items():
        t = tables[n]
        cost_q = t["grid_cost_eur"] + t["degradation_eur"]
        adj_q = cost_q + t["soc_adjustment_eur"]
        extra = {}
        if base is not None:
            extra["avoided_import_eur"] = base["import_cost_eur"] - t["import_cost_eur"]
            extra["net_savings_eur"] = (base["grid_cost_eur"] + base["soc_adjustment_eur"]) - adj_q
        if pf is not None:
            pf_adj = pf["grid_cost_eur"] + pf["degradation_eur"] + pf["soc_adjustment_eur"]
            extra["missed_vs_pf_eur"] = adj_q - pf_adj
            diff = cost_q - (pf["grid_cost_eur"] + pf["degradation_eur"])
            day = t.index.strftime("%Y-%m-%d")
            pf_grid_day = pf["grid_to_battery_kwh"].groupby(day).transform("sum") >= GRID_CHARGE_DAY_KWH
            both_day = (t["export_kwh"].groupby(day).transform("sum") > 0) & (t["import_kwh"].groupby(day).transform("sum") > 0)
            neg = t["neg_price"]
            b = pd.DataFrame(0.0, index=t.index, columns=BUCKETS)
            b["negative_price"] = diff.where(neg, 0.0)
            rest = ~neg
            b["arbitrage"] = diff.where(rest & pf_grid_day, 0.0)
            b["self_consumption"] = diff.where(rest & ~pf_grid_day & both_day, 0.0)
            b["other"] = extra["missed_vs_pf_eur"] - b[["arbitrage", "self_consumption", "negative_price"]].sum(axis=1)
            for k in BUCKETS:
                extra[f"missed_{k}_eur"] = b[k]
        tt = pd.concat([t, pd.DataFrame(extra)], axis=1)
        sm = r.summary
        annual = _finish(_sum_fields(tt), float(tt["soc_adjustment_eur"].sum()), sm["netting_credit_eur"], sm["fixed_costs_eur"])
        if base is not None:
            # annual savings use the simulator's totals (includes netting credit and fixed costs)
            annual["net_savings_eur"] = results[NOBATT].summary["soc_adjusted_total_eur"] - sm["soc_adjusted_total_eur"]
        entry = {"annual": annual}
        for kind, key in _periods(tt.index).items():
            entry[kind] = {str(k): _finish(_sum_fields(g), float(g["soc_adjustment_eur"].sum())) for k, g in tt.groupby(key)}
        out[n] = entry
    return out


def _fmt(x) -> str:
    return f"{x:.2f}"


def breakdown_markdown(acc: dict) -> str:
    """Compact markdown: one annual table, then monthly and seasonal net cost / savings / missed."""
    has_pf = any("missed_vs_pf_eur" in v["annual"] for v in acc.values())
    cols = [("import_kwh", "Import kWh"), ("import_cost_eur", "Import cost €"), ("avoided_import_eur", "Avoided import €"),
            ("export_kwh", "Export kWh"), ("export_revenue_eur", "Export rev. €"), ("losses_kwh", "Losses kWh"),
            ("losses_value_eur", "Losses €"), ("degradation_eur", "Degr. €"), ("soc_adjustment_eur", "SoC adj. €"),
            ("soc_adjusted_net_cost_eur", "Net cost (SoC-adj.) €"), ("net_savings_eur", "Net savings €")]
    flows = [("grid_to_battery_kwh", "Grid→bat kWh"), ("pv_to_battery_kwh", "PV→bat kWh"),
             ("battery_to_load_kwh", "Bat→load kWh"), ("battery_to_grid_kwh", "Bat→grid kWh"), ("curtailed_kwh", "Curtailed kWh")]
    miss = [("missed_vs_pf_eur", "Missed vs PF €")] + [(f"missed_{k}_eur", f"{k.replace('_', ' ')} €") for k in BUCKETS] if has_pf else []

    def table(fields):
        rows = ["| Strategy | " + " | ".join(h for _, h in fields) + " |", "|---|" + "---:|" * len(fields)]
        for n, v in acc.items():
            rows.append(f"| {n} | " + " | ".join(_fmt(v["annual"][k]) if k in v["annual"] else "" for k, _ in fields) + " |")
        return "\n".join(rows)

    def per_period(kind, field, title):
        keys = sorted({k for v in acc.values() for k in v[kind]})
        rows = [f"{title}", "", "| Strategy | " + " | ".join(keys) + " |", "|---|" + "---:|" * len(keys)]
        for n, v in acc.items():
            rows.append(f"| {n} | " + " | ".join(_fmt(v[kind][k][field]) if field in v[kind].get(k, {}) else "" for k in keys) + " |")
        return "\n".join(rows)

    parts = ["### Cost breakdown (annual)", "", table(cols), "", "Battery energy flows (allocation: PV to load, then PV to battery):", "", table(flows)]
    if miss:
        parts += ["", "Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):", "", table(miss)]
    for kind in ("seasonal", "monthly"):
        parts += ["", per_period(kind, "net_savings_eur", f"Net savings vs no_battery € per {kind[:-2] if kind == 'monthly' else 'season'}:")]
        if has_pf:
            parts += ["", per_period(kind, "missed_vs_pf_eur", f"Missed vs PF € per {kind[:-2] if kind == 'monthly' else 'season'}:")]
    return "\n".join(parts) + "\n"
