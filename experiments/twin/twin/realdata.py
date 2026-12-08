"""Real NL day-ahead prices + real weather (committed offline snapshots) + synthetic load.

The snapshots are fetched once by ``scripts/fetch_prices.py`` / ``scripts/fetch_weather.py``;
nothing here touches the network. LOAD IS STILL SYNTHETIC until the owner's export arrives.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .calibration import apply_load
from .forecast import (
    PV_SHAPE_MIX, load_daily_mape, load_day_ahead_mape, load_forecast, pv_day_ahead_mape, pv_forecast,
    pv_issue_forecast, smooth_pv,
)
from .frame import DEFAULT_TZ, validate_frame
from .synthetic import generate_load

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@dataclass(frozen=True)
class PVParams:
    """PV model from irradiance. ASSUMPTION: all values are placeholders."""

    kwp: float = 5.0  # ASSUMPTION
    tilt_deg: float = 35.0  # ASSUMPTION (fixed by the weather snapshot's plane)
    azimuth_deg: float = 0.0  # south (Open-Meteo convention); fixed by the snapshot
    system_factor: float = 0.86  # ASSUMPTION inverter, wiring, soiling, mismatch
    temp_coeff_per_k: float = -0.0035  # ASSUMPTION crystalline silicon
    cell_rise_k_per_wm2: float = 0.03  # ASSUMPTION cell temp = ambient + 0.03 * GTI


def latest_snapshot(kind: str) -> Path:
    pattern = {"prices": "prices/nl_day_ahead_*.csv", "weather": "weather/debilt_*.csv"}[kind]
    files = sorted(DATA_DIR.glob(pattern))
    if not files:
        raise FileNotFoundError(f"no {kind} snapshot under {DATA_DIR}")
    return files[-1]


def load_price_snapshot(path, max_filled_quarters: int = 192) -> pd.Series:
    """Snapshot CSV ``timestamp_utc,price_eur_mwh`` -> ``spot_eur_kwh`` on a 15-min UTC grid.

    Each price is repeated over its own interval (hourly data -> 4 quarters, 900 s data
    unchanged). Gaps up to 2 h are covered by the repeat; longer holes in the source data
    (the committed snapshot misses local 2026-11-21) are filled with the value of the
    same quarter 24 h (then 48 h, 7 d) earlier; more than ``max_filled_quarters`` such
    quarters raise. The number filled is in ``series.attrs["filled_quarters"]``.
    """
    df = pd.read_csv(path)
    s = pd.Series(df["price_eur_mwh"].to_numpy(float) / 1000.0, index=pd.to_datetime(df["timestamp_utc"], utc=True))
    s = s[~s.index.duplicated(keep="last")].sort_index()
    last_len = s.index[-1] - s.index[-2]
    grid = pd.date_range(s.index[0], s.index[-1] + last_len - pd.Timedelta(minutes=15), freq="15min")
    out = s.reindex(grid).ffill(limit=7)
    missing = int(out.isna().sum())
    if missing > max_filled_quarters:
        raise ValueError(f"price snapshot has {missing} quarters in gaps > 2 h")
    for lag in (96, 192, 672):
        out = out.fillna(out.shift(lag))
    if out.isna().any():
        raise ValueError("price snapshot has holes that could not be filled")
    out.name = "spot_eur_kwh"
    out.attrs["filled_quarters"] = missing
    return out


def load_weather_snapshot(path) -> pd.DataFrame:
    """Snapshot CSV -> ``temp_c``, ``ghi_wm2``, ``gti_wm2`` on a 15-min UTC grid.

    Open-Meteo radiation is the mean over the PRECEDING hour, so it is centred on
    ``T - 30 min`` and linearly interpolated to quarters (energy preserving to first
    order); temperature is an instant value at ``T``.
    """
    df = pd.read_csv(path)
    t = pd.to_datetime(df["timestamp_utc"], utc=True)
    grid = pd.date_range(t.iloc[0] - pd.Timedelta(minutes=30), t.iloc[-1], freq="15min")

    def interp(values, index):
        s = pd.Series(values, index=index)
        return s.reindex(s.index.union(grid)).interpolate(method="time", limit_area="inside").reindex(grid)

    out = pd.DataFrame(
        {
            "temp_c": interp(df["temperature_2m"].to_numpy(float), t),
            "ghi_wm2": interp(df["shortwave_radiation"].to_numpy(float), t - pd.Timedelta(minutes=30)),
            "gti_wm2": interp(df["global_tilted_irradiance"].to_numpy(float), t - pd.Timedelta(minutes=30)),
        }
    )
    out[["ghi_wm2", "gti_wm2"]] = out[["ghi_wm2", "gti_wm2"]].clip(lower=0)
    return out.dropna()


def pv_from_irradiance(gti_wm2, temp_c, params: PVParams = PVParams()) -> np.ndarray:
    """AC PV power in kW: ``kWp * GTI/1000 * system_factor * (1 + g (Tcell - 25))``, clipped to [0, kWp]."""
    gti = np.asarray(gti_wm2, float)
    cell = np.asarray(temp_c, float) + params.cell_rise_k_per_wm2 * gti
    pv = params.kwp * gti / 1000.0 * params.system_factor * (1 + params.temp_coeff_per_k * (cell - 25.0))
    return np.clip(pv, 0.0, params.kwp)


def build_nl_real(
    prices_path=None,
    weather_path=None,
    pv: PVParams = PVParams(),
    seed: int = 42,
    annual_load_kwh: float = 3500.0,
    pv_bias: float = 0.0,
    pv_sigma_day: float = 0.25,
    pv_sigma_step: float = 0.10,
    pv_error_mode: str = "issue",
    pv_error_scale: float = 1.0,
    pv_shape_mix: float = PV_SHAPE_MIX,
    load_error_mode: str = "issue",
    load_error_scale: float = 1.0,
    load_lag_days: int = 2,
    tz: str = DEFAULT_TZ,
    calibration=None,
) -> pd.DataFrame:
    """Real prices + weather-based PV + synthetic load, with forecast columns."""
    spot = load_price_snapshot(prices_path or latest_snapshot("prices"))
    wx = load_weather_snapshot(weather_path or latest_snapshot("weather"))
    idx = spot.index.intersection(wx.index).tz_convert(tz)
    # whole local days only
    first = idx[0].normalize() if idx[0] == idx[0].normalize() else idx[0].normalize() + pd.Timedelta(days=1)
    last = (idx[-1] + pd.Timedelta(minutes=15)).normalize()
    idx = idx[(idx >= first) & (idx < last)]
    spot, wx = spot.reindex(idx), wx.reindex(idx)
    pv_kw = pv_from_irradiance(wx["gti_wm2"], wx["temp_c"], pv)
    temp = wx["temp_c"].to_numpy()
    load = generate_load(idx, temp, seed=seed, annual_load_kwh=annual_load_kwh)
    load = apply_load(idx, load, calibration, seed=seed)  # optional private calibration
    df = pd.DataFrame(
        {"load_kw": load, "pv_kw": pv_kw, "spot_eur_kwh": spot.to_numpy(), "temp_c": temp}, index=idx
    )
    quality = {}
    if pv_error_mode == "static":
        f, p10, p90 = pv_forecast(pv_kw, pv.kwp, seed, pv_bias, pv_sigma_day, pv_sigma_step)
    elif pv_error_mode == "issue":
        # columns = noise-free day-ahead shape; Info.forecasts draws the per-issue errors
        f, p10, p90 = pv_issue_forecast(pv_kw, smooth_pv(pv_kw), np.zeros(len(df)), np.full(len(df), 24.0), pv.kwp, 0.0, 0.0, pv_shape_mix)
        df.attrs["pv_forecast"] = {"seed": seed, "kwp": pv.kwp, "bias": pv_bias, "scale": pv_error_scale, "shape_mix": pv_shape_mix}
    else:
        raise ValueError("pv_error_mode must be 'issue' or 'static'")
    df["pv_forecast_kw"], df["pv_p10_kw"], df["pv_p90_kw"] = f, p10, p90
    df["load_forecast_kw"] = load_forecast(df["load_kw"], fallback_kw=annual_load_kwh / 8760.0, lag_days=load_lag_days)
    if load_error_mode == "issue":
        df.attrs["load_forecast"] = {"seed": seed, "scale": load_error_scale}
    elif load_error_mode != "static":
        raise ValueError("load_error_mode must be 'issue' or 'static'")
    df.attrs["forecast_quality"] = forecast_quality(df)
    df.index.name = "ts"
    return validate_frame(df)


def forecast_quality(df: pd.DataFrame) -> dict:
    """Day-ahead (issued 12:00 the day before) daily-energy MAPE of the PV and load forecasts."""
    q = {}
    pvm, lm = df.attrs.get("pv_forecast"), df.attrs.get("load_forecast")
    if pvm:
        q["pv_day_ahead_daily_mape_pct"] = pv_day_ahead_mape(
            df["pv_kw"], pvm["kwp"], pvm["seed"], pvm["bias"], pvm["scale"], pvm["shape_mix"]
        )
    if lm:
        q["load_day_ahead_daily_mape_pct"] = load_day_ahead_mape(df["load_kw"], df["load_forecast_kw"], lm["seed"], lm["scale"])
    else:
        q["load_day_ahead_daily_mape_pct"] = load_daily_mape(df["load_kw"], df["load_forecast_kw"])
    return {k: round(v, 1) for k, v in q.items()}
