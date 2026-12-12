"""Remaining outage duration as P50/P90 hours (pure, no Home Assistant).

Unknown end: a lognormal distribution fitted to a median and a 90th
percentile, conditioned on the time the outage has already lasted, so the
remaining P50/P90 grow as the outage drags on. Announced end: the announced
remaining time with a fixed P90 factor. Sliding end (announced end already
passed): the unknown model from the elapsed time. The default distribution
is an unconfirmed assumption, so every parameter is injectable.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import exp, log
from statistics import NormalDist
from typing import Any

from ..emergency_reserve.duration import backup_hours
from .const import (
    CONF_OUTAGE_DURATION_P50_HOURS,
    CONF_OUTAGE_DURATION_P90_HOURS,
    DEFAULTS,
)

ANNOUNCED_P90_FACTOR = 1.25
_NORMAL = NormalDist()
_Z90 = _NORMAL.inv_cdf(0.9)
_MAX_CDF = 1.0 - 1e-15


@dataclass(frozen=True, slots=True)
class OutageDuration:
    """Remaining outage duration in hours."""

    p50_hours: float
    p90_hours: float
    source: str  # "unknown", "announced" or "sliding"


def _remaining_quantile(q: float, elapsed: float, mu: float, sigma: float) -> float:
    """Return the q-quantile of the remaining time given ``elapsed`` hours."""
    unconditional = exp(mu + sigma * _NORMAL.inv_cdf(q))
    if elapsed <= 0:
        return unconditional
    f_elapsed = _NORMAL.cdf((log(elapsed) - mu) / sigma)
    target = min(f_elapsed + q * (1.0 - f_elapsed), _MAX_CDF)
    conditional = exp(mu + sigma * _NORMAL.inv_cdf(target)) - elapsed
    # The raw conditional quantile dips slightly right after the start; floor
    # it at the unconditional one so it never shrinks as the outage lasts.
    return max(conditional, unconditional)


def _unknown(
    elapsed_hours: float, p50: float, p90: float, source: str
) -> OutageDuration:
    p50 = max(float(p50), 1e-6)
    p90 = max(float(p90), p50)
    mu = log(p50)
    sigma = max(log(p90 / p50) / _Z90, 1e-6)
    elapsed = max(0.0, float(elapsed_hours))
    r50 = _remaining_quantile(0.5, elapsed, mu, sigma)
    r90 = _remaining_quantile(0.9, elapsed, mu, sigma)
    return OutageDuration(r50, max(r90, r50), source)


def remaining_duration(
    elapsed_hours: float,
    announced_remaining_hours: float | None = None,
    *,
    p50_hours: float | None = None,
    p90_hours: float | None = None,
    announced_p90_factor: float = ANNOUNCED_P90_FACTOR,
    defaults: Mapping[str, Any] = DEFAULTS,
) -> OutageDuration:
    """Return the remaining P50/P90 hours of an outage.

    ``announced_remaining_hours`` is None when no end time is announced; zero
    or negative means the announced end has already passed (sliding end).
    """
    p50 = defaults[CONF_OUTAGE_DURATION_P50_HOURS] if p50_hours is None else p50_hours
    p90 = defaults[CONF_OUTAGE_DURATION_P90_HOURS] if p90_hours is None else p90_hours
    if announced_remaining_hours is None:
        return _unknown(elapsed_hours, p50, p90, "unknown")
    if announced_remaining_hours <= 0:
        return _unknown(elapsed_hours, p50, p90, "sliding")
    remaining = float(announced_remaining_hours)
    return OutageDuration(
        remaining, remaining * max(1.0, announced_p90_factor), "announced"
    )


def hours_covered(usable_kwh: float, load_kw: float | None) -> float | None:
    """Return the hours ``usable_kwh`` carries ``load_kw`` (None if no load)."""
    return backup_hours(
        soc_frac=1.0,
        capacity_kwh=usable_kwh,
        physical_floor_frac=0.0,
        backup_load_kw=load_kw,
        discharge_efficiency=1.0,
        has_backup=True,
    )
