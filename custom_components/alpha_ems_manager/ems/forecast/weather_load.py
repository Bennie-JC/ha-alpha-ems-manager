"""Weather-driven house load series: learned daily signature x base profile.

Pure module (numpy, datetime, zoneinfo, ``.types`` and ``.weather_sigma``
only). The daily energy comes from the temperature signature, evaluated at
the forecast mean temperature of each local day; the learned base profile
spreads that energy over the day's quarters. P10/P90 come from the temperature sigma.

Names in the merged code that the later wiring maps onto these inputs:

- ``signature``: ``signature.SignatureModel`` (P-228). Its ``status`` is
  ``default``, ``partial`` or ``learned``; ``predict(temp_c)`` is the daily
  energy in kWh (this is the ``daily_kwh`` of the design). Only ``default`` is
  the default path; ``partial`` and ``learned`` use the fitted path.
- ``temps_c``: ``QuarterWeather.temperature_c`` (``weather.py``, the
  ``select_weather`` output, P-217/P-221), one value per quarter.
- ``sigma_k``: ``weather_sigma.sigma_k(lead_h)`` in K, evaluated per quarter
  at lead = quarter start minus ``issued_at``.
- ``profile``: ``learned_load_series`` (``ems_history``) as 96 kWh slots.

DST: slots are wall-clock quarters of the local day. A spring-forward day has
92 quarters (skipped slots absent). On a fall-back day (100 quarters) both
passes of the repeated hour use the weights of the same slots; on the fitted
path the weights are renormalised per full local day, so the day total is
preserved and the repeated hour carries twice its usual weight.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

import numpy as np

from .types import STEP_MINUTES, ForecastSeries
from .weather_sigma import sigma_k as _sigma_at_lead

SLOTS_PER_DAY = 96
Z_BAND = 1.28
MIN_SAMPLES = 48
_STEP = timedelta(minutes=STEP_MINUTES)

STATUS_OK = "ok"
STATUS_DEFAULT = "default_signature"
STATUS_FLAT = "flat_profile"


class LoadSignature(Protocol):
    """The two members used of ``signature.SignatureModel``."""

    @property
    def status(self) -> str: ...

    def predict(self, temp_c: float) -> float: ...


def _slot(local: datetime) -> int:
    return local.hour * 4 + local.minute // 15


def _day_slots(day: date, tz: ZoneInfo) -> list[int]:
    """Wall-clock slots of every real quarter of ``day`` (92, 96 or 100)."""
    begin = datetime.combine(day, time(), tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=tz).astimezone(UTC)
    slots: list[int] = []
    cur = begin
    while cur < end:
        slots.append(_slot(cur.astimezone(tz)))
        cur += _STEP
    return slots


def weather_load_series(
    signature: LoadSignature,
    profile: np.ndarray,
    temps_c: np.ndarray,
    sigma_k: np.ndarray,
    issued_at: datetime,
    start: datetime,
    tz: ZoneInfo,
    min_samples: int = MIN_SAMPLES,
    sigma_table: Sequence[tuple[float, float]] | None = None,
    weights: np.ndarray | None = None,
) -> tuple[ForecastSeries, str]:
    """House load per quarter from ``start``; returns the series and a status.

    ``profile`` is 96 kWh slots of the wall-clock local day (NaN = unfilled).
    Status: ``ok``, ``default_signature`` (profile used as is, no band) or
    ``flat_profile`` (equal weights, sparse or all-zero profile).

    ``sigma_table`` (lead hours, sigma K) replaces the ``sigma_k`` array: each
    quarter's sigma is then ``weather_sigma.sigma_k`` at lead = quarter start
    minus ``issued_at`` (never negative). ``None`` keeps ``sigma_k`` as given.

    ``weights`` (96 non-negative slots) replaces the profile-derived spreading
    weights of the non-default path; the daily energy is unchanged because each
    day is normalised by its own weight mass. ``None`` keeps the profile shape.
    """
    profile = np.asarray(profile, dtype=float)
    temps = np.asarray(temps_c, dtype=float)
    sigmas = np.asarray(sigma_k, dtype=float)
    if temps.ndim != 1 or temps.shape != sigmas.shape:
        raise ValueError("temps_c and sigma_k must be 1-D and of equal length")
    n = temps.shape[0]
    if n == 0:
        raise ValueError("temps_c must not be empty")
    if profile.shape != (SLOTS_PER_DAY,):
        raise ValueError(f"profile must have shape ({SLOTS_PER_DAY},)")
    if np.any(profile[~np.isnan(profile)] < 0):
        raise ValueError("profile must not contain negative values")

    if weights is not None:
        weights = np.asarray(weights, dtype=float)
        if weights.shape != (SLOTS_PER_DAY,):
            raise ValueError(f"weights must have shape ({SLOTS_PER_DAY},)")
        if not np.all(np.isfinite(weights)) or np.any(weights < 0):
            raise ValueError("weights must be finite and not negative")

    filled = ~np.isnan(profile)
    n_filled = int(filled.sum())
    default_path = signature.status == "default"
    if n_filled == 0 and default_path:
        raise ValueError("profile has no filled slot")
    clean = np.where(filled, profile, profile[filled].mean() if n_filled else 0.0)

    first = start.astimezone(UTC)
    locals_ = [(first + i * _STEP).astimezone(tz) for i in range(n)]
    slots = np.array([_slot(loc) for loc in locals_])

    if default_path:
        p50 = clean[slots]
        series = ForecastSeries(
            issued_at=issued_at,
            start=start,
            step_minutes=STEP_MINUTES,
            p10=tuple(float(v) for v in p50),
            p50=tuple(float(v) for v in p50),
            p90=tuple(float(v) for v in p50),
        )
        return series, STATUS_DEFAULT

    if sigma_table is not None:
        sigmas = np.array(
            [
                _sigma_at_lead(
                    max(0.0, (loc - issued_at).total_seconds() / 3600), sigma_table
                )
                for loc in locals_
            ]
        )
    if not np.all(np.isfinite(temps)) or not np.all(np.isfinite(sigmas)):
        raise ValueError("temps_c and sigma_k must be finite")
    if np.any(sigmas < 0):
        raise ValueError("sigma_k must not be negative")

    if weights is None:
        flat = n_filled < min_samples or n_filled == 0 or clean.sum() <= 0
        weights = np.ones(SLOTS_PER_DAY) if flat else clean
    else:
        flat = False

    days = [loc.date() for loc in locals_]
    p10 = np.zeros(n)
    p50 = np.zeros(n)
    p90 = np.zeros(n)
    for day in dict.fromkeys(days):
        idx = np.array([i for i, d in enumerate(days) if d == day])
        mass = float(weights[_day_slots(day, tz)].sum())
        w = weights[slots[idx]]
        if mass <= 0:
            flat = True
            mass = float(len(_day_slots(day, tz)))
            w = np.ones(len(idx))
        mean_t = float(temps[idx].mean())
        spread = Z_BAND * float(sigmas[idx].mean())
        mid = max(0.0, float(signature.predict(mean_t)))
        a = max(0.0, float(signature.predict(mean_t - spread)))
        b = max(0.0, float(signature.predict(mean_t + spread)))
        lo, hi = min(a, b, mid), max(a, b, mid)
        p10[idx] = lo * w / mass
        p50[idx] = mid * w / mass
        p90[idx] = hi * w / mass

    series = ForecastSeries(
        issued_at=issued_at,
        start=start,
        step_minutes=STEP_MINUTES,
        p10=tuple(float(v) for v in p10),
        p50=tuple(float(v) for v in p50),
        p90=tuple(float(v) for v in p90),
    )
    return series, STATUS_FLAT if flat else STATUS_OK
