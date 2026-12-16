"""Pure COP learner: slope and level of the linear COP curve per mode.

COP is not measurable without a heat meter. Only the daily airco electricity
against a weather-driven demand proxy (degree-days) is observable, so the
``DEFAULT_COP_*`` prior stays and only level ``c0`` and slope ``c1`` move.
Heating and cooling use disjoint day sets and are fitted independently.
No Home Assistant imports.

Evidence gate and stored shape
------------------------------
``gate_cop`` decides per mode whether the fitted COP may replace the prior.
Rows are bucketed in ``BIN_WIDTH_C`` bins by outdoor temperature. A bin is
*covered* with at least ``GATE_MIN_BIN_DAYS`` distinct days (thinner bins are
ignored, not penalised). A mode passes with a contiguous run of at least
``GATE_MIN_RUN_BINS`` covered bins (8 K); gaps break the run.

The result is stored as ``thermal["cop"]``, one shape for writer and reader::

    {
        "heating": {"status": "learned" | "last_trusted" | "default",
                    "c0": float, "c1": float,
                    "last_trusted_day": "YYYY-MM-DD", "age_days": int},
        "cooling": {... same ...},
        "status": "learned" | "partial" | "default",
    }

``c0``/``c1`` are the effective parameters (learned when the mode passed,
else the prior). ``status`` is ``learned`` when both modes passed, ``partial``
when exactly one passed and ``default`` when neither did. Readers must use
the per-mode ``status`` and treat anything else as ``default``.
``last_trusted`` is a mode that failed the gate but keeps its earlier learned
``c0``/``c1`` (same day stamp, growing ``age_days``) until the expiry; it does
not count as passed in the overall ``status``. ``last_trusted_day`` and
``age_days`` exist only on ``learned`` and ``last_trusted`` entries; stored
entries without them still load.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from .thermal import DEFAULT_COP_COOLING, DEFAULT_COP_HEATING, CopParams

# Thermal kWh demanded per degree-day. The absolute COP level is only
# identified relative to this documented convention; shrinkage keeps ``c0``
# near the prior when data is thin.
THERMAL_FACTOR_KWH_PER_DEGREE_DAY = 1.0
HEAT_BASE_C = 18.0
COOL_BASE_C = 24.0
MIN_DEGREE_DAYS = 1.0
MIN_ELECTRICITY_KWH = 0.5
BIN_WIDTH_C = 2.0
MIN_BIN_DAYS = 3
MIN_BINS = 3
SHRINK_K = 20.0  # days
GATE_MIN_BIN_DAYS = 10
GATE_MIN_RUN_BINS = 4  # contiguous covered bins, i.e. a span of 8 K
# A kept (last trusted) COP is dropped for the prior after this many days.
COP_LAST_TRUSTED_MAX_AGE_DAYS = 90

CopResult = dict[str, Any]


@dataclass(frozen=True, slots=True)
class CopSample:
    """One local calendar day of airco electricity and outdoor temperature."""

    day: date
    mean_temp_c: float
    electricity_kwh: float


def _fit_mode(
    days: Sequence[tuple[float, float]], prior: CopParams, *, heating: bool
) -> CopParams:
    """Fit one mode from ``(mean_temp_c, observed_cop)`` pairs."""
    bins: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for temp, cop in days:
        bins[math.floor(temp / BIN_WIDTH_C)].append((temp, cop))
    usable = [rows for rows in bins.values() if len(rows) >= MIN_BIN_DAYS]
    if len(usable) < MIN_BINS:
        return prior
    n = sum(len(rows) for rows in usable)
    weights = [float(len(rows)) for rows in usable]
    xs = [sum(t for t, _ in rows) / len(rows) for rows in usable]
    ys = [sum(c for _, c in rows) / len(rows) for rows in usable]
    w_sum = sum(weights)
    x_mean = sum(w * x for w, x in zip(weights, xs, strict=True)) / w_sum
    y_mean = sum(w * y for w, y in zip(weights, ys, strict=True)) / w_sum
    sxx = sum(w * (x - x_mean) ** 2 for w, x in zip(weights, xs, strict=True))
    if sxx <= 0.0:
        return prior
    sxy = sum(
        w * (x - x_mean) * (y - y_mean) for w, x, y in zip(weights, xs, ys, strict=True)
    )
    raw_c1 = sxy / sxx
    raw_c0 = y_mean - raw_c1 * x_mean
    shrink = n / (n + SHRINK_K)
    c0 = shrink * raw_c0 + (1.0 - shrink) * prior.c0
    c1 = shrink * raw_c1 + (1.0 - shrink) * prior.c1
    c1 = max(c1, 0.0) if heating else min(c1, 0.0)
    return CopParams(c0=c0, c1=c1)


def _split_days(
    samples: Sequence[CopSample],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Split samples into ``(temp, observed_cop)`` pairs per mode."""
    heat_days: list[tuple[float, float]] = []
    cool_days: list[tuple[float, float]] = []
    for sample in samples:
        if sample.electricity_kwh < MIN_ELECTRICITY_KWH:
            continue
        hdd = HEAT_BASE_C - sample.mean_temp_c
        cdd = sample.mean_temp_c - COOL_BASE_C
        if hdd >= MIN_DEGREE_DAYS:
            cop = THERMAL_FACTOR_KWH_PER_DEGREE_DAY * hdd / sample.electricity_kwh
            heat_days.append((sample.mean_temp_c, cop))
        elif cdd >= MIN_DEGREE_DAYS:
            cop = THERMAL_FACTOR_KWH_PER_DEGREE_DAY * cdd / sample.electricity_kwh
            cool_days.append((sample.mean_temp_c, cop))
    return heat_days, cool_days


def fit_cop(
    samples: Sequence[CopSample],
    prior_heat: CopParams = DEFAULT_COP_HEATING,
    prior_cool: CopParams = DEFAULT_COP_COOLING,
) -> tuple[CopParams, CopParams]:
    """Return ``(heating, cooling)`` params learned from daily samples.

    A mode with too little usable data returns its prior unchanged. The
    returned slopes satisfy the sign rules of ``cop_heating`` / ``cop_cooling``.
    """
    heat_days, cool_days = _split_days(samples)
    return (
        _fit_mode(heat_days, prior_heat, heating=True),
        _fit_mode(cool_days, prior_cool, heating=False),
    )


def _passes(temps: Sequence[float]) -> bool:
    """Evidence rule: a contiguous run of covered bins spanning enough K."""
    counts: dict[int, int] = defaultdict(int)
    for temp in temps:
        counts[math.floor(temp / BIN_WIDTH_C)] += 1
    covered = {b for b, n in counts.items() if n >= GATE_MIN_BIN_DAYS}
    best = 0
    for b in covered:
        if b - 1 in covered:
            continue  # not the start of a run
        run = 1
        while b + run in covered:
            run += 1
        best = max(best, run)
    return best >= GATE_MIN_RUN_BINS


def _previous_trusted(
    previous: Any, key: str, today: date
) -> tuple[float, float, date] | None:
    """The mode's previously trusted ``(c0, c1, day)``, or ``None``.

    Accepts ``learned`` and ``last_trusted`` entries. Old stored entries have
    no ``last_trusted_day``: they count as trusted today, which starts their
    expiry clock. A malformed, future-dated or expired entry gives ``None``.
    """
    entry = previous.get(key) if isinstance(previous, dict) else None
    if not isinstance(entry, dict) or entry.get("status") not in (
        "learned",
        "last_trusted",
    ):
        return None
    c0, c1 = entry.get("c0"), entry.get("c1")
    for value in (c0, c1):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value):
            return None
    raw = entry.get("last_trusted_day")
    if raw is None:
        day = today
    else:
        try:
            day = date.fromisoformat(str(raw))
        except ValueError:
            return None
    if not 0 <= (today - day).days <= COP_LAST_TRUSTED_MAX_AGE_DAYS:
        return None
    return float(c0), float(c1), day


def gate_cop(
    samples: Sequence[CopSample],
    fitted: tuple[CopParams, CopParams],
    prior: tuple[CopParams, CopParams],
    previous: Any = None,
    today: date | None = None,
) -> CopResult:
    """Gate the fitted ``(heating, cooling)`` COP on temperature coverage.

    One sample is one day, so a bin's day count is its sample count. A mode
    that fails keeps its previously trusted parameters (status
    ``last_trusted``) until ``COP_LAST_TRUSTED_MAX_AGE_DAYS`` have passed;
    without a usable previous value it gets its prior. See the module
    docstring for the result shape.
    """
    today = today or date.today()
    heat_days, cool_days = _split_days(samples)
    out: CopResult = {}
    passed = 0
    for key, days, fit, base in (
        ("heating", heat_days, fitted[0], prior[0]),
        ("cooling", cool_days, fitted[1], prior[1]),
    ):
        ok = _passes([t for t, _ in days])
        passed += ok
        if ok:
            out[key] = {
                "status": "learned",
                "c0": float(fit.c0),
                "c1": float(fit.c1),
                "last_trusted_day": today.isoformat(),
                "age_days": 0,
            }
            continue
        kept = _previous_trusted(previous, key, today)
        if kept is None:
            out[key] = {"status": "default", "c0": float(base.c0), "c1": float(base.c1)}
        else:
            c0, c1, day = kept
            out[key] = {
                "status": "last_trusted",
                "c0": c0,
                "c1": c1,
                "last_trusted_day": day.isoformat(),
                "age_days": (today - day).days,
            }
    out["status"] = ("default", "partial", "learned")[passed]
    return out
