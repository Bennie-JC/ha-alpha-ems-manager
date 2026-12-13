"""Audit step 2: per-quarter decision and actual-flow reconstruction.

Input: the per-quarter frame of ``audit_loader`` (columns ``FRAME_COLUMNS``).
Output: a frame on the same index with ``FLOW_COLUMNS`` plus ``balance_residual_kwh``.

Reconstruction (AC side, kWh per quarter, ``battery_kwh`` > 0 = charge):

* ``grid_import_kwh`` / ``grid_export_kwh`` are taken from the statistics.
* ``battery_kwh`` is not measured in the snapshot: it is the balance remainder
  ``pv + import - export - load`` (the EV is part of ``load``).
* ``balance_residual_kwh`` is the data-quality figure: the part of that remainder
  the battery cannot take (a quarter with a NaN input stays NaN). The battery
  AC energy is clipped to ``max_charge_kw`` / ``max_discharge_kw``; what is
  left is the residual. ``balance_summary`` reports it per quarter and in total.

Decision rule: a plan setpoint from the diagnostics wins (``decision`` label in
``DECISIONS``, else the sign of ``target_w`` beyond ``SETPOINT_DEADBAND_W``;
positive = charge, negative = discharge, discharge with real grid export is
``export``). Without a setpoint the decision is derived from the sign of
``battery_kwh`` with ``DEADBAND_KWH`` and flagged ``decision_source == "derived"``.
A battery flow inside the deadband is ``idle`` (a documented simplification: very
small flows count as idle).

Losses and wear use ``BatteryParams``: ``charge_loss_kwh = charge_ac * (1 - eff)``
with the charge efficiency of the quarter's average AC power band; wear is
``degradation_eur_kwh`` per kWh DC discharged (``discharge_ac / eff``).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .battery import BatteryParams, band_efficiency

DECISIONS = ("charge", "discharge", "export", "idle")
DEADBAND_KWH = 0.02  # per quarter; battery flows below this are idle (documented)
SETPOINT_DEADBAND_W = 50.0  # |target_w| at or below this is idle
QUARTER_H = 0.25
FLOW_COLUMNS = (
    "decision",
    "decision_source",
    "grid_import_kwh",
    "grid_export_kwh",
    "battery_kwh",
    "charge_loss_kwh",
    "wear_eur",
    "balance_residual_kwh",
)


def _plan_decision(label, target_w):
    """Plan decision of one quarter, or None when diagnostics carry no setpoint."""
    if isinstance(label, str) and label.strip().lower() in DECISIONS:
        return label.strip().lower()
    if target_w is not None and not pd.isna(target_w):
        if abs(target_w) <= SETPOINT_DEADBAND_W:
            return "idle"
        return "charge" if target_w > 0 else "discharge"
    return None


def _classify(battery_kwh, grid_export_kwh):
    if battery_kwh > DEADBAND_KWH:
        return "charge"
    if battery_kwh < -DEADBAND_KWH:
        return "export" if grid_export_kwh > DEADBAND_KWH else "discharge"
    return "idle"


def reconstruct_flows(
    frame: pd.DataFrame, params: BatteryParams | None = None
) -> pd.DataFrame:
    """Per-quarter decision, actual flows, charge losses and wear (see module doc)."""
    p = params or BatteryParams()
    imp = frame["grid_import_kwh"].astype(float)
    exp = frame["grid_export_kwh"].astype(float)
    raw = frame["pv_kwh"].astype(float) + imp - exp - frame["load_kwh"].astype(float)
    batt = raw.clip(-p.max_discharge_kw * QUARTER_H, p.max_charge_kw * QUARTER_H)
    resid = raw - batt

    decisions, sources = [], []
    for ts, label, tgt in zip(
        frame.index, frame["decision"], frame["target_w"], strict=True
    ):
        b = batt[ts]
        plan = _plan_decision(label, tgt)
        if plan is not None:
            if plan == "discharge" and not pd.isna(b) and exp[ts] > DEADBAND_KWH:
                plan = "export"
            decisions.append(plan)
            sources.append("plan")
        elif pd.isna(b):
            decisions.append(None)
            sources.append(None)
        else:
            decisions.append(_classify(b, exp[ts]))
            sources.append("derived")

    charge = batt.clip(lower=0.0)
    discharge = (-batt).clip(lower=0.0)
    ch_eff = charge.map(
        lambda e: band_efficiency(p.charge_eff_bands, e / QUARTER_H) if e > 0 else 1.0
    )
    dis_eff = discharge.map(
        lambda e: (
            band_efficiency(p.discharge_eff_bands, e / QUARTER_H) if e > 0 else 1.0
        )
    )
    loss = (charge * (1.0 - ch_eff)).where(batt.notna())
    wear = (discharge / dis_eff * p.degradation_eur_kwh).where(batt.notna())
    out = pd.DataFrame(
        {
            "decision": decisions,
            "decision_source": sources,
            "grid_import_kwh": imp,
            "grid_export_kwh": exp,
            "battery_kwh": batt,
            "charge_loss_kwh": loss,
            "wear_eur": wear,
            "balance_residual_kwh": resid,
        },
        index=frame.index,
    )
    return out[list(FLOW_COLUMNS)]


def balance_summary(flows: pd.DataFrame) -> dict:
    """Aggregates only: residual total / worst quarter, counts and loss/wear totals."""
    resid = flows["balance_residual_kwh"]
    src = flows["decision_source"]
    return {
        "quarters": len(flows),
        "quarters_unbalanced": int((resid.abs() > DEADBAND_KWH).sum()),
        "quarters_without_balance": int(resid.isna().sum()),
        "residual_total_kwh": round(float(resid.sum()), 6),
        "residual_abs_total_kwh": round(float(np.abs(resid).sum()), 6),
        "residual_max_abs_kwh": round(float(resid.abs().max()), 6)
        if resid.notna().any()
        else 0.0,
        "decisions_plan": int((src == "plan").sum()),
        "decisions_derived": int((src == "derived").sum()),
        "charge_loss_total_kwh": round(float(flows["charge_loss_kwh"].sum()), 6),
        "wear_total_eur": round(float(flows["wear_eur"].sum()), 6),
        **{f"decision_{d}": int((flows["decision"] == d).sum()) for d in DECISIONS},
    }
