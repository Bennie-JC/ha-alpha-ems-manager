"""Deterministic synthetic year of load, PV, temperature and NL-like quarter-hour prices.

All numbers are illustrative (ASSUMPTION), calibrated only to be plausible:
~3500 kWh/yr household, ~900 kWh/kWp PV yield, day-ahead prices with an evening
peak, a solar dip that goes negative on sunny summer middays and day-to-day
"wind" variation. Same seed -> identical frame.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .frame import DEFAULT_TZ, DT_H, validate_frame

LAT_DEG = 52.1
LON_DEG = 5.1


def _gauss(h, mu, sigma):
    return np.exp(-0.5 * ((h - mu) / sigma) ** 2)


def _ar1(rng, n, phi):
    """Unit-variance AR(1) noise."""
    e = rng.standard_normal(n) * np.sqrt(1 - phi**2)
    out = np.empty(n)
    out[0] = rng.standard_normal()
    for i in range(1, n):
        out[i] = phi * out[i - 1] + e[i]
    return out


def _daily_shape(hour, weekend):
    wd = 0.22 + 0.30 * _gauss(hour, 7.5, 1.0) + 0.85 * _gauss(hour, 19.0, 1.7) + 0.15 * _gauss(hour, 12.5, 1.5)
    we = 0.25 + 0.35 * _gauss(hour, 9.5, 1.5) + 0.45 * _gauss(hour, 13.0, 1.3) + 0.85 * _gauss(hour, 19.0, 1.9)
    return np.where(weekend, we, wd)


def generate_load(
    idx: pd.DatetimeIndex,
    temp_c: np.ndarray,
    seed: int = 42,
    annual_load_kwh: float = 3500.0,
    heating_kw_per_k: float = 0.012,
    heating_base_c: float = 16.0,
) -> np.ndarray:
    """Synthetic household load on ``idx`` with a temperature-dependent component.

    Base profile as in :func:`generate` (weekday/weekend, noise, spikes) plus a heating
    term ``heating_kw_per_k * max(0, heating_base_c - temp)`` shaped towards morning and
    evening (ASSUMPTION: electric heating/hot water share, ~15-20 % of the annual
    energy at De Bilt temperatures). Scaled so the mean equals ``annual_load_kwh``/8760 h.
    Still SYNTHETIC: replace with the owner's export when available.
    """
    rng = np.random.default_rng(seed + 1000)
    n = len(idx)
    local = idx.tz_localize(None)
    hour = local.hour.to_numpy() + local.minute.to_numpy() / 60.0
    weekend = local.day_of_week.to_numpy() >= 5
    base = _daily_shape(hour, weekend) * np.exp(0.25 * _ar1(rng, n, 0.7))
    base = base + (rng.random(n) < 0.02) * rng.uniform(0.5, 2.0, n)
    heat_shape = 0.5 + _gauss(hour, 7.0, 2.0) + _gauss(hour, 19.0, 2.5)
    heat = heating_kw_per_k * np.clip(heating_base_c - np.asarray(temp_c), 0, None) * heat_shape
    load = base + heat
    return load * (annual_load_kwh * len(idx) * DT_H / 8760.0 / (load.sum() * DT_H))


def generate(
    year: int = 2025,
    seed: int = 42,
    kwp: float = 5.0,
    annual_load_kwh: float = 3500.0,
    pv_yield_kwh_per_kwp: float = 900.0,
    tz: str = DEFAULT_TZ,
) -> pd.DataFrame:
    """One full calendar year of 15-minute data (see module docstring)."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", freq="15min", tz=tz, inclusive="left")
    n = len(idx)
    local = idx.tz_localize(None)
    hour = local.hour.to_numpy() + local.minute.to_numpy() / 60.0
    doy = local.day_of_year.to_numpy()
    weekend = local.day_of_week.to_numpy() >= 5
    day = (local.normalize() - local.normalize()[0]).days.to_numpy()
    n_days = int(day.max()) + 1
    winter = np.cos(2 * np.pi * (doy - 15) / 365.0)  # +1 mid January, -1 mid July
    summer01 = (1 - winter) / 2

    # Weather: a slow daily state plus fast intra-day noise.
    z_day = _ar1(rng, n_days, 0.6)
    wind_day = _ar1(rng, n_days, 0.5)
    k_day = np.clip(0.55 + 0.22 * z_day + 0.10 * summer01[np.searchsorted(day, np.arange(n_days))], 0.1, 1.0)
    k_step = k_day[day]
    cloud = np.clip(k_step + 0.15 * (1.3 - k_step) * _ar1(rng, n, 0.9), 0.05, 1.0)

    # Household load.
    load = _daily_shape(hour, weekend) * (1 + 0.25 * winter)
    load = load * np.exp(0.25 * _ar1(rng, n, 0.7)) + (rng.random(n) < 0.02) * rng.uniform(0.5, 2.0, n)
    load *= annual_load_kwh / (load.sum() * DT_H)

    # PV: clear-sky approximation (solar elevation) x cloudiness, scaled to the yield.
    utc = idx.tz_convert("UTC")
    solar_time = utc.hour.to_numpy() + utc.minute.to_numpy() / 60.0 + LON_DEG / 15.0
    decl = np.radians(23.44) * np.sin(2 * np.pi * (doy - 81) / 365.0)
    hour_angle = np.radians(15.0 * (solar_time - 12.0))
    lat = np.radians(LAT_DEG)
    sin_el = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(hour_angle)
    sun = np.clip(sin_el, 0.0, None)
    pv_raw = sun**1.2 * cloud
    pv = np.minimum(pv_raw * (pv_yield_kwh_per_kwp * kwp / (pv_raw.sum() * DT_H)), kwp)

    # Day-ahead price (EUR/kWh).
    base = (0.085 + 0.030 * winter) * np.exp(-0.30 * wind_day[day])
    shape = (
        -0.025 * _gauss(hour, 3.5, 2.5)
        + 0.025 * _gauss(hour, 8.0, 1.2)
        + (0.05 + 0.04 * winter) * _gauss(hour, 18.5, 1.7)
    )
    sun_national = sun**0.8 * np.clip(k_step + 0.05 * rng.standard_normal(n_days)[day], 0.05, 1.0)
    dip = (0.02 + 0.09 * summer01) * sun_national
    hourly_noise = np.repeat(rng.standard_normal(n // 4 + 1), 4)[:n]
    spot = base + shape - dip - 0.01 * weekend - 0.015 * weekend * sun_national
    spot += 0.010 * hourly_noise + 0.006 * rng.standard_normal(n)
    spot = np.clip(spot, -0.4, 0.8)

    temp = (
        10.0
        - 8.0 * winter
        + 3.0 * np.sin(2 * np.pi * (hour - 9.0) / 24.0)
        + 2.0 * z_day[day]
    )

    df = pd.DataFrame(
        {"load_kw": load, "pv_kw": pv, "spot_eur_kwh": spot, "temp_c": temp}, index=idx
    )
    df.index.name = "ts"
    return validate_frame(df)



SUN_WEEK_START = "2026-06-05"  # a Friday
SUN_WEEK_DAYS = 7
SUN_YIELD_KWH_PER_KWP = 5.0  # clear-sky day (invented, generic)
SUN_DARK_FACTOR = 0.1  # last day: PV scaled to this share of a sunny day


def generate_sun_week(seed: int = 42, kwp: float = 5.0) -> pd.DataFrame:
    """Synthetic week: warm-up Friday, negative-price weekend, 3 sunny days, 1 dark day.

    Every number is invented (ASSUMPTION, no calibration, no file is read). The
    realised series use ``default_rng(seed)`` for small day-level variation only;
    forecast noise is drawn later from the ``issue_z`` streams, so it is independent
    of the realised data.
    """
    from .forecast import PV_SHAPE_MIX, pv_issue_forecast, smooth_pv

    idx = pd.date_range(
        SUN_WEEK_START, periods=SUN_WEEK_DAYS * 96, freq="15min", tz=DEFAULT_TZ
    )
    hour = idx.hour.to_numpy() + idx.minute.to_numpy() / 60
    dow = idx.day_of_week.to_numpy()  # Friday 4 ... Thursday 3
    weekend = dow >= 5
    day = (
        idx.tz_localize(None).normalize() - idx.tz_localize(None).normalize()[0]
    ).days.to_numpy()
    rng = np.random.default_rng(seed)

    # PV: half-sine 06:00-21:00 at the clear-sky day yield; sunny days a bit brighter
    shape = np.where((hour >= 6) & (hour < 21), np.sin(np.pi * (hour - 6) / 15), 0.0)
    shape = np.clip(shape, 0.0, None)
    shape *= SUN_YIELD_KWH_PER_KWP * kwp / (shape[:96].sum() * DT_H)
    day_factor = 1.0 + np.clip(np.abs(rng.normal(0.0, 0.03, SUN_WEEK_DAYS)), 0.0, 0.1)
    day_factor[-1] = SUN_DARK_FACTOR
    pv = shape * day_factor[day]

    # load: expected profile (the load forecast base) times a small day-level factor
    evening = (hour >= 18) & (hour < 21)
    load_base = (0.4 + 1.2 * evening) * np.where(weekend, 1.1, 1.0)
    load = load_base * (1.0 + 0.05 * rng.standard_normal(SUN_WEEK_DAYS))[day]

    # spot EUR/kWh before tariff: night 0.10, evening 0.22, midday 0.02 (weekend -0.08)
    midday = (hour >= 11) & (hour < 16)
    spot = np.where(evening, 0.22, 0.10)
    spot = np.where(midday, np.where(weekend, -0.08, 0.02), spot)
    spot = spot + rng.uniform(-0.005, 0.005, len(idx))

    df = pd.DataFrame({"load_kw": load, "pv_kw": pv, "spot_eur_kwh": spot}, index=idx)
    f, p10, p90 = pv_issue_forecast(
        pv,
        smooth_pv(pv),
        np.zeros(len(df)),
        np.full(len(df), 24.0),
        kwp,
        0.0,
        0.0,
        PV_SHAPE_MIX,
    )
    df["pv_forecast_kw"], df["pv_p10_kw"], df["pv_p90_kw"] = f, p10, p90
    df["load_forecast_kw"] = load_base
    # issue model: Info.forecasts draws the per-issue errors (causal, lead-growing)
    df.attrs["pv_forecast"] = {
        "seed": seed,
        "kwp": kwp,
        "bias": 0.0,
        "scale": 1.0,
        "shape_mix": PV_SHAPE_MIX,
    }
    df.attrs["load_forecast"] = {"seed": seed, "scale": 1.0}
    df.attrs["calibration"] = "none"
    df.index.name = "ts"
    return validate_frame(df)
