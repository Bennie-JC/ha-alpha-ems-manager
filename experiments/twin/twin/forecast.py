"""Forecasts as they would be known at decision time.

* PV (ASSUMPTION, Solcast-like): actual PV x a seeded multiplicative error.
  Default ``lead`` mode: ``f = pv * exp(bias + s(L) * z_t)`` with ``L`` the hours between the
  decision and the target interval, ``s(L) = scale * (s_near + (s_far - s_near) * min(1, L/24h))``
  and ``z_t`` a fixed unit-variance seeded noise field (AR(1) per day rho 0.5 mixed with an
  intra-day AR(1) rho 0.9). P10/P90 are ``f * exp(-/+ 1.2816 * s(L))``. The simulator evaluates
  this per decision (``Info.forecasts``), so the error of a target grows the further ahead it is
  predicted. ``static`` mode (``--pv-error-mode static``) is the step-2 behaviour: one fixed
  forecast column with lead-independent error (sigma_day 0.25, sigma_step 0.10).
* Load: reimplementation of the integration's blended history forecast
  (const.py FORECAST_WINDOWS / FORECAST_WINDOW_WEIGHTS, forecast.py ``_blend_slot``):
  per quarter-hour slot and day type, mean over the last 7/30/90/180/365 days with
  weights 0.35/0.27/0.20/0.12/0.06; a window needs >= 2 observations of the slot,
  else it falls back to all day types; weights renormalise over usable windows.
  Differences: causal with a ``lag_days`` lag (default 2): the forecast of day D uses only days
  <= D - 2, so a decision made on day D-1 for day D never sees any actual of day D-1 (no
  hour of the decision day leaks); no same-day adaptation, and with too little history it falls back to the fixed ``fallback_kw`` (nominal mean load).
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


PV_S_NEAR = 0.10  # log-error sigma at lead 0
PV_S_FAR = 0.40  # log-error sigma from RAMP_H hours ahead (tuned: ~30 % day-ahead daily MAPE)
PV_RAMP_H = 24.0


def pv_noise(n: int, seed: int = 42) -> np.ndarray:
    """Fixed unit-variance noise field of the PV forecast error (daily + intra-day part)."""
    rng = np.random.default_rng(seed + 2000)
    z_day = np.repeat(_ar1(rng, n // 96 + 2, 0.5), 96)[:n]
    return 0.9 * z_day + np.sqrt(1 - 0.81) * _ar1(rng, n, 0.9)


def pv_error_sigma(lead_h, scale: float = 1.0, s_near: float = PV_S_NEAR, s_far: float = PV_S_FAR):
    return scale * (s_near + (s_far - s_near) * np.clip(np.asarray(lead_h, float) / PV_RAMP_H, 0.0, 1.0))


def pv_forecast_lead(pv, z, lead_h, kwp: float, bias: float = 0.0, scale: float = 1.0,
                     s_near: float = PV_S_NEAR, s_far: float = PV_S_FAR):
    """(forecast, p10, p90) for targets ``lead_h`` hours ahead; error grows with the lead."""
    sig = pv_error_sigma(lead_h, scale, s_near, s_far)
    f = np.minimum(np.asarray(pv, float) * np.exp(bias + sig * np.asarray(z, float)), kwp)
    return f, np.minimum(f * np.exp(-Z_P90 * sig), kwp), np.minimum(f * np.exp(Z_P90 * sig), kwp)


def pv_day_ahead_mape(pv: pd.Series, z, kwp: float, bias: float = 0.0, scale: float = 1.0,
                      issue_hour: float = 12.0, min_kwh: float = 1.0, **kw) -> float:
    """MAPE (%) of the daily PV energy forecast issued at ``issue_hour`` of the day before.

    Days with less than ``min_kwh`` actual energy are skipped (winter days make MAPE explode).
    """
    local = pv.index.tz_localize(None)
    day = local.normalize()
    hours = (local - day) / pd.Timedelta(hours=1)
    # lead of every target step measured from 12:00 on the previous local day
    lead = hours.to_numpy() + (24.0 - issue_hour)
    f, _, _ = pv_forecast_lead(pv.to_numpy(float), z, lead, kwp, bias, scale, **kw)
    act = pd.Series(pv.to_numpy(float) * 0.25, index=day).groupby(level=0).sum()
    fc = pd.Series(f * 0.25, index=day).groupby(level=0).sum()
    ok = act >= min_kwh
    return float(100 * ((fc[ok] - act[ok]).abs() / act[ok]).mean())


def pv_forecast(pv_kw, kwp: float, seed: int = 42, bias: float = 0.0, sigma_day: float = 0.25, sigma_step: float = 0.10):
    """LEGACY ``static`` mode: lead-independent error. Returns (forecast, p10, p90)."""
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


def load_daily_mape(load: pd.Series, forecast, min_kwh: float = 1.0) -> float:
    """MAPE (%) of the daily load energy of a forecast column vs the actual load."""
    day = load.index.tz_localize(None).normalize()
    act = pd.Series(load.to_numpy(float) * 0.25, index=day).groupby(level=0).sum()
    fc = pd.Series(np.asarray(forecast, float) * 0.25, index=day).groupby(level=0).sum()
    ok = act >= min_kwh
    return float(100 * ((fc[ok] - act[ok]).abs() / act[ok]).mean())


def load_forecast(load_kw: pd.Series, fallback_kw: float = 0.4, lag_days: int = 2) -> np.ndarray:
    """Blended history forecast per step (see module docstring); ``lag_days=1`` is the old,
    non-causal behaviour (day D uses all of day D-1)."""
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
    for d in range(lag_days, n_days):
        usable = np.flatnonzero(~np.isnan(mat[: d - lag_days + 1]).all(axis=1))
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
