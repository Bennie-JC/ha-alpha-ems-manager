"""Forecasts as they would be known at decision time.

* PV and load forecast ERRORS (ASSUMPTION, Solcast-like): drawn INDEPENDENTLY per forecast
  issue. An issue is made every 6 h (00/06/12/18 UTC); a decision uses the latest issue at or
  before it, so a forecast never changes inside a 6 h block and never sees data after the issue.
  Per issue a seeded noise field is drawn (seed + stream + issue id; reproducible, independent
  between issues): one AR(1) value per target day (rho 0.5) mixed with an intra-day AR(1)
  (rho 0.9). ``f = base * exp(bias + s(L) * z)`` with ``L`` the hours from the issue to the target,
  ``s(L) = scale * (s_near + (s_far - s_near) * min(1, L/24h))``; P10/P90 = ``f * exp(-/+1.2816 s(L))``.
  PV additionally loses intra-day shape with lead: ``base = (1-a) * pv + a * pv_smooth`` with
  ``a = shape_mix * min(1, L/24h)`` and ``pv_smooth`` a 4 h centred moving average of the actual PV
  (clouds/timing are partly forgotten at long leads; ``shape_mix = 0`` switches this off).
  Flags: ``--pv-error-mode static`` / ``--load-error-mode static`` keep the older behaviour
  (step 2: one fixed forecast column per frame, lead-independent error / noise-free load forecast).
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

from functools import lru_cache

import numpy as np
import pandas as pd

from .frame import DEFAULT_TZ
from .synthetic import _ar1

WINDOWS = (7, 30, 90, 180, 365)
WEIGHTS = {7: 0.35, 30: 0.27, 90: 0.20, 180: 0.12, 365: 0.06}
MIN_OBS = 2
MIN_DAYS_FOR_DAY_TYPE = 2
Z_P90 = 1.2816


PV_S_NEAR, PV_S_FAR = 0.10, 0.40  # log-error sigma at lead 0 / from 24 h ahead (tuned, see README)
LOAD_S_NEAR, LOAD_S_FAR = 0.10, 0.35  # same for the load forecast
PV_SHAPE_MIX = 0.7  # share of the smoothed profile in the PV forecast at >= 24 h lead
RAMP_H = 24.0
ISSUE_STEPS = 24  # a new forecast issue every 6 h
H_ISSUE = 240  # steps (60 h) one issue covers
STREAM_PV, STREAM_LOAD = 1, 2
STREAM_PV_ARRAY = 100  # + array index: the array-specific part of the PV error
PV_ARRAY_CORR = 0.7  # share of the PV log-error variance common to all arrays (clouds hit both roofs)
_EPOCH = pd.Timestamp("2000-01-01", tz="UTC")


def error_sigma(lead_h, scale: float = 1.0, near: float = PV_S_NEAR, far: float = PV_S_FAR):
    return scale * (near + (far - near) * np.clip(np.asarray(lead_h, float) / RAMP_H, 0.0, 1.0))


pv_error_sigma = error_sigma


class IssueLayout:
    """Per-step bookkeeping of the 6-hourly forecast issues (absolute time based, so the
    same date gets the same issue noise whatever slice of the data is simulated)."""

    def __init__(self, index: pd.DatetimeIndex):
        steps = ((index.tz_convert("UTC") - _EPOCH) // pd.Timedelta(minutes=15)).to_numpy().astype(np.int64)
        self.steps = steps
        self.block = steps // ISSUE_STEPS
        self.offset = steps % ISSUE_STEPS  # steps since the issue time
        self.day = _day_ord(index)
        self.issue_day = _day_ord(index - pd.to_timedelta(self.offset * 15, unit="m"))


def _day_ord(index) -> np.ndarray:
    local = index.tz_localize(None).normalize()
    return ((local - pd.Timestamp("2000-01-01")) // pd.Timedelta(days=1)).to_numpy().astype(np.int64)


@lru_cache(maxsize=4096)
def _issue_noise(seed: int, stream: int, block: int):
    rng = np.random.default_rng([seed, stream, int(block)])
    return _ar1(rng, 6, 0.5), _ar1(rng, H_ISSUE, 0.9)


def issue_z(seed: int, stream: int, block: int, offset0: int, k, day_rel) -> np.ndarray:
    """Unit-variance noise of one issue for targets ``k`` steps after step ``offset0`` of it."""
    z_day, u = _issue_noise(seed, stream, int(block))
    j = offset0 + np.asarray(k)
    return 0.9 * z_day[np.clip(np.asarray(day_rel), 0, 5)] + np.sqrt(1 - 0.81) * u[np.clip(j, 0, H_ISSUE - 1)]


def smooth_pv(pv) -> np.ndarray:
    return pd.Series(np.asarray(pv, float)).rolling(17, center=True, min_periods=1).mean().to_numpy()


def pv_issue_forecast(pv, pv_smooth, z, lead_h, kwp: float, bias: float = 0.0, scale: float = 1.0,
                      shape_mix: float = PV_SHAPE_MIX, near: float = PV_S_NEAR, far: float = PV_S_FAR):
    """(forecast, p10, p90) of the PV power for targets ``lead_h`` hours after the issue."""
    lead = np.asarray(lead_h, float)
    sig = error_sigma(lead, scale, near, far)
    a = shape_mix * np.clip(lead / RAMP_H, 0.0, 1.0)
    base = (1 - a) * np.asarray(pv, float) + a * np.asarray(pv_smooth, float)
    f = np.minimum(base * np.exp(bias + sig * np.asarray(z, float)), kwp)
    return f, np.minimum(f * np.exp(-Z_P90 * sig), kwp), np.minimum(f * np.exp(Z_P90 * sig), kwp)


def pv_arrays_forecast(model: dict, pv_list, smooth_list, block: int, offset0: int, k, day_rel, lead_h, hours=None):
    """(forecast, p10, p90) summed over the PV arrays of ``model`` (``frame.attrs["pv_forecast"]``).

    Each array gets its own error: ``z_a = sqrt(rho) * z_common + sqrt(1 - rho) * z_own`` (unit
    variance, independent per issue like the single-array error and growing with the lead the same
    way). One array uses the common stream only, i.e. exactly the single-array forecast. An optional
    per-array, per-hour-of-day multiplicative correction (``model["bias_corr"][name]``, 24 values)
    is applied to the forecast and its quantiles; ``hours`` are the local hours of the targets.
    """
    arrays, rho = model["arrays"], float(model.get("array_corr", PV_ARRAY_CORR))
    z_common = issue_z(model["seed"], STREAM_PV, block, offset0, k, day_rel)
    corr = model.get("bias_corr") or {}
    tot = [0.0, 0.0, 0.0]
    for a, (arr, pv, sm) in enumerate(zip(arrays, pv_list, smooth_list)):
        if len(arrays) == 1:
            z = z_common
        else:
            z_own = issue_z(model["seed"], STREAM_PV_ARRAY + a, block, offset0, k, day_rel)
            z = np.sqrt(rho) * z_common + np.sqrt(1 - rho) * z_own
        parts = pv_issue_forecast(pv, sm, z, lead_h, arr["kwp"], model["bias"], model["scale"], model["shape_mix"])
        if arr["name"] in corr and hours is not None:
            f = np.asarray(corr[arr["name"]], float)[np.asarray(hours)]
            parts = tuple(np.minimum(p * f, arr["kwp"]) for p in parts)
        tot = [t + p for t, p in zip(tot, parts)]
    return tuple(tot)


def fit_hourly_bias_correction(actual, forecast, hours, min_samples: int = 20, lo: float = 0.5, hi: float = 2.0,
                               min_kw: float = 0.05) -> np.ndarray:
    """24 multipliers (per local hour of day) ``sum(actual) / sum(forecast)``, fitted from measured vs forecast PV.

    Only steps with ``forecast > min_kw`` count; an hour with fewer than ``min_samples`` such steps
    keeps 1.0, and factors are clipped to [lo, hi]. Fit on data from BEFORE the period it is applied to.
    """
    a, f, h = np.asarray(actual, float), np.asarray(forecast, float), np.asarray(hours)
    out = np.ones(24)
    for hour in range(24):
        sel = (h == hour) & (f > min_kw) & np.isfinite(a) & np.isfinite(f)
        if sel.sum() >= min_samples:
            out[hour] = float(np.clip(a[sel].sum() / f[sel].sum(), lo, hi))
    return out


def pv_arrays_day_ahead_mape(df: pd.DataFrame, model: dict) -> float:
    pv_list = [df[a["column"]].to_numpy(float) for a in model["arrays"]]
    sm_list = [smooth_pv(p) for p in pv_list]
    hours = df.index.tz_localize(None).hour.to_numpy()

    def make(sl, j, day_rel, block):
        return pv_arrays_forecast(
            model, [p[sl] for p in pv_list], [s[sl] for s in sm_list], block, 0, j, day_rel, j * 0.25, hours[sl]
        )[0]

    return _day_ahead_mape(df.index, df["pv_kw"].to_numpy(float), make)


def load_issue_forecast(base, z, lead_h, scale: float = 1.0, near: float = LOAD_S_NEAR, far: float = LOAD_S_FAR):
    sig = error_sigma(lead_h, scale, near, far)
    return np.asarray(base, float) * np.exp(sig * np.asarray(z, float))


def _day_ahead_mape(index, actual, make, min_kwh: float = 1.0, issue_hour: int = 12) -> float:
    """MAPE (%) of daily energy forecast by the issue at/after ``issue_hour`` local of the day
    before (rounded down to the 6 h issue grid). ``make(sl, j, day_rel, block)`` returns the
    forecast power for the target steps ``sl``. Days with < ``min_kwh`` actual are skipped."""
    lay = IssueLayout(index)
    local_days = index.tz_localize(None).normalize()
    errs = []
    for day in local_days.unique()[1:]:
        sl = np.flatnonzero(local_days == day)
        issue = (day - pd.Timedelta(days=1) + pd.Timedelta(hours=issue_hour)).tz_localize(index.tz)
        i_step = int((issue.tz_convert("UTC") - _EPOCH) // pd.Timedelta(minutes=15)) // ISSUE_STEPS * ISSUE_STEPS
        j = lay.steps[sl] - i_step
        issue_local = (_EPOCH + pd.Timedelta(minutes=15) * i_step).tz_convert(index.tz).tz_localize(None).normalize()
        issue_day = int((issue_local - pd.Timestamp("2000-01-01")) // pd.Timedelta(days=1))
        fc = make(sl, j, lay.day[sl] - issue_day, i_step // ISSUE_STEPS)
        act = float(np.asarray(actual)[sl].sum() * 0.25)
        if act >= min_kwh:
            errs.append(abs(float(fc.sum() * 0.25) - act) / act)
    return float(100 * np.mean(errs))


def pv_day_ahead_mape(pv: pd.Series, kwp: float, seed: int = 42, bias: float = 0.0, scale: float = 1.0,
                      shape_mix: float = PV_SHAPE_MIX, **kw) -> float:
    pv_a, sm = pv.to_numpy(float), smooth_pv(pv)

    def make(sl, j, day_rel, block):
        z = issue_z(seed, STREAM_PV, block, 0, j, day_rel)
        return pv_issue_forecast(pv_a[sl], sm[sl], z, j * 0.25, kwp, bias, scale, shape_mix, **kw)[0]

    return _day_ahead_mape(pv.index, pv_a, make)


def load_day_ahead_mape(load: pd.Series, base, seed: int = 42, scale: float = 1.0, **kw) -> float:
    act, base = load.to_numpy(float), np.asarray(base, float)

    def make(sl, j, day_rel, block):
        return load_issue_forecast(base[sl], issue_z(seed, STREAM_LOAD, block, 0, j, day_rel), j * 0.25, scale, **kw)

    return _day_ahead_mape(load.index, act, make)


def pv_forecast(pv_kw, kwp: float, seed: int = 42, bias: float = 0.0, sigma_day: float = 0.25, sigma_step: float = 0.10):
    """LEGACY ``static`` mode: one fixed, lead-independent error. Returns (forecast, p10, p90)."""
    rng = np.random.default_rng(seed + 2000)
    pv = np.asarray(pv_kw, float)
    n = len(pv)
    z_day = np.repeat(_ar1(rng, n // 96 + 2, 0.5), 96)[:n]
    err = bias + sigma_day * z_day + sigma_step * _ar1(rng, n, 0.9)
    f = np.minimum(pv * np.exp(err), kwp)
    sigma = float(np.hypot(sigma_day, sigma_step))
    return f, np.minimum(f * np.exp(-Z_P90 * sigma), kwp), np.minimum(f * np.exp(Z_P90 * sigma), kwp)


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


class IssuedForecasts:
    """Load forecasts issued by a real system: per local target day, several issues (issue time + 96
    quarter values in kWh). ``values`` picks, for a decision time, the latest issue at or before it
    (causal), per target quarter. Quarters without such an issue are NaN."""

    def __init__(self, issues: dict):
        """``issues``: ``{date: [(issued_at_utc Timestamp, 96 kWh values), ...]}``."""
        self._days = {}
        for day, items in issues.items():
            items = sorted(items, key=lambda it: it[0])
            ts = np.array([pd.Timestamp(t).tz_convert("UTC").value for t, _ in items], dtype=np.int64)
            mat = np.full((len(items), 96), np.nan)
            for k, (_, p) in enumerate(items):
                p = np.asarray(p, float)[:96]
                mat[k, : len(p)] = p
            self._days[(pd.Timestamp(day) - pd.Timestamp("2000-01-01")).days] = (ts, mat)
        self._index = None

    # frame.attrs is deep-copied by pandas on every slice; the object is read-only after bind(), share it
    def __deepcopy__(self, memo):
        return self

    def n_issues(self) -> int:
        return sum(len(t) for t, _ in self._days.values())

    def bind(self, index: pd.DatetimeIndex) -> "IssuedForecasts":
        """Precompute day ordinal and quarter-of-day of every step of ``index``."""
        index = index.tz_convert(DEFAULT_TZ)
        local = index
        self._day = _day_ord(index)
        self._q = ((index - local.normalize()) // pd.Timedelta(minutes=15)).to_numpy().astype(np.int64)
        self._index = index
        return self

    def values(self, decision_ts: pd.Timestamp, i: int, j: int) -> np.ndarray:
        """Forecast kWh per quarter for steps ``i:j`` of the bound index, as issued at ``decision_ts``."""
        t = pd.Timestamp(decision_ts).tz_convert("UTC").value
        out = np.full(j - i, np.nan)
        day, q = self._day[i:j], self._q[i:j]
        for d in np.unique(day):
            entry = self._days.get(int(d))
            if entry is None:
                continue
            ts, mat = entry
            k = int(np.searchsorted(ts, t, side="right")) - 1
            if k < 0:
                continue
            sel = (day == d) & (q < mat.shape[1])
            out[sel] = mat[k, q[sel]]
        return out
