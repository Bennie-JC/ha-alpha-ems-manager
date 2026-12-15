"""Synthetic quarter-hour house-load series for forecast acceptance tests.

Test-only helper. Everything is generated from a seeded numpy generator; no
real installation data is used or derived. Parts of a day's load:

* base: ``base_kwh`` times a weekly factor (Monday = index 0), spread over the
  day with a fixed double-peak profile;
* heating: ``heat_slope_kwh_per_k`` times the heating degree-days
  ``max(0, t_heat_c - mean temperature)``, spread flat over the day;
* boiler: ``boiler_kwh`` per day in the 02:00-04:00 window (optional);
* noise: multiplicative per-quarter Gaussian noise of ``noise_frac`` (keep it a
  realistic few percent, e.g. 0.03, so acceptance does not pass trivially).

Temperatures are a seeded sinusoid (period 60 days, mean 12 C, amplitude 8 C)
plus daily noise, so both heating (< ``t_heat_c``) and non-heating days occur.
A flat no-temperature variant is ``heat_slope_kwh_per_k=0``; see ``make_flat``.
"""

from __future__ import annotations

import numpy as np

QUARTERS_PER_DAY = 96
DEFAULT_WEEKLY_FACTORS = (1.0, 1.0, 1.0, 1.0, 1.05, 1.15, 1.1)
OUTLIER_SCALE = 1.8


def _base_profile() -> np.ndarray:
    hours = (np.arange(QUARTERS_PER_DAY) + 0.5) / 4.0
    shape = (
        0.4
        + np.exp(-0.5 * ((hours - 7.5) / 1.5) ** 2)
        + 1.4 * np.exp(-0.5 * ((hours - 19.0) / 2.5) ** 2)
    )
    return shape / shape.sum()


def make_series(
    days: int,
    seed: int,
    base_kwh: float = 10.0,
    weekly_factors=DEFAULT_WEEKLY_FACTORS,
    heat_slope_kwh_per_k: float = 0.9,
    t_heat_c: float = 16.0,
    boiler_kwh: float = 0.0,
    noise_frac: float = 0.03,
    outlier_week: int | None = None,
):
    """Return ``(load_kwh, daily_temp_c, quarter_temp_c)``.

    ``load_kwh`` and ``quarter_temp_c`` have ``days * 96`` entries,
    ``daily_temp_c`` has ``days``. ``outlier_week`` is the zero-based index of
    the first day of the outlier week; days ``outlier_week .. +6`` are scaled
    by ``OUTLIER_SCALE``, all other days equal the series without it.
    """
    if days < 1:
        raise ValueError("days must be >= 1")
    factors = np.asarray(weekly_factors, dtype=float)
    if factors.shape != (7,):
        raise ValueError("weekly_factors needs seven entries")
    rng = np.random.default_rng(seed)
    day_idx = np.arange(days)
    # All random draws happen unconditionally so the outlier option never
    # shifts the random stream of the other days.
    daily_temp = (
        12.0
        + 8.0 * np.sin(2 * np.pi * day_idx / 60.0 + rng.uniform(0, 2 * np.pi))
        + rng.normal(0.0, 1.5, days)
    )
    hours = (np.arange(QUARTERS_PER_DAY) + 0.5) / 4.0
    diurnal = 2.0 * np.sin(2 * np.pi * (hours - 9.0) / 24.0)
    quarter_temp = (daily_temp[:, None] + diurnal[None, :]).reshape(-1)
    noise = rng.normal(0.0, noise_frac, (days, QUARTERS_PER_DAY))

    hdd = np.maximum(0.0, t_heat_c - daily_temp)
    base_day = base_kwh * factors[day_idx % 7]
    load = base_day[:, None] * _base_profile()[None, :]
    load = load + (heat_slope_kwh_per_k * hdd / QUARTERS_PER_DAY)[:, None]
    if boiler_kwh:
        boiler = np.zeros(QUARTERS_PER_DAY)
        boiler[8:16] = boiler_kwh / 8.0
        load = load + boiler[None, :]
    load = load * (1.0 + noise)
    if outlier_week is not None:
        load[outlier_week : outlier_week + 7] *= OUTLIER_SCALE
    return np.maximum(load, 0.0).reshape(-1), daily_temp, quarter_temp


def make_flat(days: int, seed: int, **kwargs):
    """Series with no temperature dependence (zero heating slope)."""
    kwargs["heat_slope_kwh_per_k"] = 0.0
    return make_series(days, seed, **kwargs)
