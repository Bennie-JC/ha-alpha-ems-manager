"""Forecasts as they would be known at decision time.

* PV: actual PV x a seeded multiplicative error (ASSUMPTION, Solcast-like day-ahead):
  ``f = exp(bias + sigma_day * z_day + sigma_step * u_t)`` with a daily AR(1) component
  (rho 0.5) and an intra-day AR(1) component (rho 0.9); P10/P90 are
  ``f * exp(-/+ 1.2816 * sigma_total)``. The error does not depend on lead time.
* Load: reimplementation of the integration's blended history forecast
  (const.py FORECAST_WINDOWS / FORECAST_WINDOW_WEIGHTS, forecast.py ``_blend_slot``):
  per quarter-hour slot and day type, mean over the last 7/30/90/180/365 days with
  weights 0.35/0.27/0.20/0.12/0.06; a window needs >= 2 observations of the slot,
  else it falls back to all day types; weights renormalise over usable windows.
  Differences: the forecast of a day uses only days strictly before it (no same-day
  adaptation), and with too little history it falls back to the fixed ``fallback_kw`` (nominal mean load).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .synthetic import _ar1

WINDOWS = (7, 30, 90, 180, 365)
WEIGHTS = {7: 0.35, 30: 0.27, 90: 0.20, 180: 0.12, 365: 0.06}
MIN_OBS = 2
MIN_DAYS_FOR_DAY_TYPE = 2
Z_P90 = 1.2816


def pv_forecast(pv_kw, kwp: float, seed: int = 42, bias: float = 0.0, sigma_day: float = 0.25, sigma_step: float = 0.10):
    """Return (forecast, p10, p90) arrays for the actual PV series."""
    rng = np.random.default_rng(seed + 2000)
    pv = np.asarray(pv_kw, float)
    n = len(pv)
    per_day = 96
    z_day = np.repeat(_ar1(rng, n // per_day + 2, 0.5), per_day)[:n]
    err = bias + sigma_day * z_day + sigma_step * _ar1(rng, n, 0.9)
    f = np.minimum(pv * np.exp(err), kwp)
    sigma = float(np.hypot(sigma_day, sigma_step))
    p10 = np.minimum(f * np.exp(-Z_P90 * sigma), kwp)
    p90 = np.minimum(f * np.exp(Z_P90 * sigma), kwp)
    return f, p10, p90


def load_forecast(load_kw: pd.Series, fallback_kw: float = 0.4) -> np.ndarray:
    """Blended history forecast per step (see module docstring)."""
    idx = load_kw.index
    local = idx.tz_localize(None)
    day = (local.normalize() - local.normalize()[0]).days.to_numpy()
    slot = (local.hour.to_numpy() * 4 + local.minute.to_numpy() // 15).astype(int)
    n_days = int(day.max()) + 1
    mat = np.full((n_days, 96), np.nan)
    sums = np.zeros((n_days, 96))
    cnt = np.zeros((n_days, 96))
    np.add.at(sums, (day, slot), load_kw.to_numpy(float))
    np.add.at(cnt, (day, slot), 1)
    mat[cnt > 0] = sums[cnt > 0] / cnt[cnt > 0]
    weekend = np.zeros(n_days, bool)
    weekend[day] = local.day_of_week.to_numpy() >= 5
    fallback = fallback_kw  # a fixed parameter (e.g. nominal annual load / 8760), not data

    fc = np.full((n_days, 96), fallback)
    for d in range(1, n_days):
        usable = np.flatnonzero(~np.isnan(mat[:d]).all(axis=1))
        if len(usable) == 0:
            continue
        pooled = int((weekend[usable] == weekend[d]).sum()) < MIN_DAYS_FOR_DAY_TYPE
        total = np.zeros(96)
        wsum = np.zeros(96)
        for w in WINDOWS:
            inside = usable[usable >= d - w]
            mean, ok = _slot_mean(mat[inside])
            if not pooled:
                typed = inside[weekend[inside] == weekend[d]]
                mean_t, ok_t = _slot_mean(mat[typed])
                mean, ok = np.where(ok_t, mean_t, mean), ok | ok_t
            total[ok] += WEIGHTS[w] * mean[ok]
            wsum[ok] += WEIGHTS[w]
        fc[d] = np.where(wsum > 0, total / np.where(wsum > 0, wsum, 1), fallback)
    return fc[day, slot]


def _slot_mean(rows: np.ndarray):
    """Per-slot mean over ``rows`` and a mask of slots with >= MIN_OBS observations."""
    n_obs = (~np.isnan(rows)).sum(axis=0)
    ok = n_obs >= MIN_OBS
    return np.where(ok, np.nansum(rows, axis=0) / np.maximum(n_obs, 1), 0.0), ok
