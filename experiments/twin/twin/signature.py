"""Heating / cooling energy signature: daily load vs daily mean outdoor temperature.

    load = base + h * max(0, Tb_h - T) + c * max(0, T - Tb_c)        (kWh/day, T in degC)

Balance temperatures are found by grid search; base, h, c by least squares with h, c >= 0 (a negative
coefficient is dropped and the model refitted). Only aggregates are returned.
"""

from __future__ import annotations

import numpy as np

MIN_DAYS = 8
TB_H_GRID = np.arange(6.0, 20.5, 0.5)
TB_C_GRID = np.arange(14.0, 28.5, 0.5)


def _design(t, tb_h, tb_c, use_h=True, use_c=True):
    cols = [np.ones_like(t)]
    if use_h:
        cols.append(np.maximum(0.0, tb_h - t))
    if use_c:
        cols.append(np.maximum(0.0, t - tb_c))
    return np.column_stack(cols)


def _fit(t, y, tb_h, tb_c):
    use_h = use_c = True
    while True:
        x = _design(t, tb_h, tb_c, use_h, use_c)
        beta = np.linalg.lstsq(x, y, rcond=None)[0]
        coef = dict(zip(["base"] + (["h"] if use_h else []) + (["c"] if use_c else []), beta))
        if use_h and coef["h"] < 0:
            use_h = False
        elif use_c and coef["c"] < 0:
            use_c = False
        else:
            break
    return x, beta, {"base": coef["base"], "h": coef.get("h", 0.0), "c": coef.get("c", 0.0)}


def _mape(y, pred) -> float:
    return float(np.mean(np.abs(pred - y) / y) * 100)


def fit_signature(temp_c, load_kwh_day, subset=None, forecast_kwh_day=None) -> dict:
    """Fit on daily mean temperature and daily energy. Returns coefficients, R2, days, in-sample MAPE and the
    leave-one-out MAPE at the chosen balance temperatures."""
    t, y = np.asarray(temp_c, float), np.asarray(load_kwh_day, float)
    sub = np.ones(len(y), bool) if subset is None else np.asarray(subset, bool)
    fc = np.full(len(y), np.nan) if forecast_kwh_day is None else np.asarray(forecast_kwh_day, float)
    ok = np.isfinite(t) & np.isfinite(y) & (y > 0)
    t, y, sub, fc = t[ok], y[ok], sub[ok], fc[ok]
    sub = sub & np.isfinite(fc) if forecast_kwh_day is not None else sub
    if len(y) < MIN_DAYS:
        return {"days": int(len(y)), "note": "too few days for a fit"}
    best = None
    for tb_h in TB_H_GRID:
        for tb_c in TB_C_GRID:
            if tb_c < tb_h:
                continue
            x, beta, coef = _fit(t, y, tb_h, tb_c)
            sse = float(np.sum((_design(t, tb_h, tb_c) @ np.array([coef["base"], coef["h"], coef["c"]]) - y) ** 2))
            if best is None or sse < best[0] - 1e-12:
                best = (sse, tb_h, tb_c, coef)
    sse, tb_h, tb_c, coef = best
    full = _design(t, tb_h, tb_c)
    beta = np.array([coef["base"], coef["h"], coef["c"]])
    pred = full @ beta
    sst = float(np.sum((y - y.mean()) ** 2))
    active = [0] + ([1] if coef["h"] > 0 else []) + ([2] if coef["c"] > 0 else [])
    xa = full[:, active]
    hat = np.einsum("ij,jk,ik->i", xa, np.linalg.pinv(xa.T @ xa), xa)
    loo = y - (y - pred) / np.maximum(1 - hat, 1e-6)  # leave-one-out prediction at fixed Tb
    out = {
        "days": int(len(y)), "base_kwh_day": round(coef["base"], 3), "heating_kwh_per_k_day": round(coef["h"], 3),
        "cooling_kwh_per_k_day": round(coef["c"], 3), "tb_heating_c": float(tb_h), "tb_cooling_c": float(tb_c),
        "r2": round(1 - sse / sst, 4) if sst > 0 else None, "resid_mape_pct": round(_mape(y, pred), 2),
        "loo_mape_pct": round(_mape(y, loo), 2),
    }
    if subset is not None and sub.any():
        # the same mask (days kept after the NaN/zero filter, with a forecast) for both numbers
        out["shared_days"] = int(sub.sum())
        out["loo_mape_pct_on_shared_days"] = round(_mape(y[sub], loo[sub]), 2)
        if forecast_kwh_day is not None:
            out["integration_forecast_mape_pct"] = round(_mape(y[sub], fc[sub]), 2)
    return out
