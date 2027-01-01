"""Damped correction of the boiler draw profile and heat-up rate (pure).

Input is the stored plan-error history: per settled day, per quarter band of
the day, the planned and measured boiler energy (electric kWh). The relative
error of a band is ``(measured - planned) / planned``. Per day type and band
the recent relative errors are averaged (moving average over the newest
``WINDOW_DAYS`` days, each error first limited to ``SAMPLE_CAP`` so one odd day
cannot dominate), multiplied by ``GAIN`` (below 1) and clamped to
``MAX_CORRECTION``. Fewer than ``MIN_SAMPLES`` usable days gives zero.

The result is a fraction per band (draw) and one fraction for the heat-up rate
(the planned-energy weighted error over all bands and day types). A positive
fraction means the plan under-forecast the energy. Nothing here touches the
plan; the runner decides whether the correction is applied.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from .boiler_draw_profile import DAY_TYPE_WEEKEND, DAY_TYPE_WORKDAY, day_type_of

BANDS = 4
#: Newest days per day type and band in the moving average.
WINDOW_DAYS = 14
#: Usable days a band (or the heat-up rate) needs before it is corrected.
MIN_SAMPLES = 5
#: Share of the error that is fed back (below 1: damping).
GAIN = 0.5
#: Largest correction, as a fraction of the base value.
MAX_CORRECTION = 0.15
#: One day's relative error is limited to this before it is averaged.
SAMPLE_CAP = 0.5
#: Planned energy (kWh) below which a band is not a usable sample.
MIN_PLANNED_KWH = 0.05

DAY_TYPES = (DAY_TYPE_WORKDAY, DAY_TYPE_WEEKEND)
_ZERO = (0.0,) * BANDS


@dataclass(frozen=True)
class FeedbackCorrection:
    """Correction fractions and the sample counts behind them."""

    draw: Mapping[str, tuple[float, ...]]
    draw_samples: Mapping[str, tuple[int, ...]]
    heat: float
    heat_samples: int

    def summary(self) -> dict[str, Any]:
        return {
            "draw": {k: list(v) for k, v in self.draw.items()},
            "draw_samples": {k: list(v) for k, v in self.draw_samples.items()},
            "heat": self.heat,
            "heat_samples": self.heat_samples,
            "min_samples": MIN_SAMPLES,
            "gain": GAIN,
            "max_correction": MAX_CORRECTION,
        }


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _damp(mean_error: float) -> float:
    return round(max(-MAX_CORRECTION, min(MAX_CORRECTION, GAIN * mean_error)), 4)


def empty_correction() -> FeedbackCorrection:
    return FeedbackCorrection(
        dict.fromkeys(DAY_TYPES, _ZERO),
        dict.fromkeys(DAY_TYPES, (0,) * BANDS),
        0.0,
        0,
    )


def compute_correction(days: Mapping[str, Any] | None) -> FeedbackCorrection:
    """Correction from ``{iso_day: record}`` plan-error records; never raises."""
    if not isinstance(days, Mapping):
        return empty_correction()
    # samples[type][band] -> [(day, relative error)]; totals for the heat rate.
    samples: dict[str, list[list[tuple[date, float]]]] = {
        k: [[] for _ in range(BANDS)] for k in DAY_TYPES
    }
    weighted: list[tuple[date, float, float]] = []
    for key, record in days.items():
        try:
            day = date.fromisoformat(str(key))
        except ValueError:
            continue
        bands = record.get("bands") if isinstance(record, Mapping) else None
        if not isinstance(bands, list) or len(bands) != BANDS:
            continue
        kind = day_type_of(day)
        plan_sum = delta_sum = 0.0
        for i, band in enumerate(bands):
            if not isinstance(band, Mapping):
                continue
            plan, meas = _num(band.get("planned_kwh")), _num(band.get("measured_kwh"))
            if plan is None or meas is None or plan < MIN_PLANNED_KWH:
                continue
            err = max(-SAMPLE_CAP, min(SAMPLE_CAP, (meas - plan) / plan))
            samples[kind][i].append((day, err))
            plan_sum += plan
            delta_sum += err * plan
        if plan_sum > 0:
            weighted.append((day, delta_sum / plan_sum, plan_sum))
    draw: dict[str, tuple[float, ...]] = {}
    counts: dict[str, tuple[int, ...]] = {}
    for kind in DAY_TYPES:
        fractions, used = [], []
        for series in samples[kind]:
            recent = sorted(series)[-WINDOW_DAYS:]
            used.append(len(recent))
            if len(recent) < MIN_SAMPLES:
                fractions.append(0.0)
            else:
                fractions.append(_damp(sum(e for _, e in recent) / len(recent)))
        draw[kind] = tuple(fractions)
        counts[kind] = tuple(used)
    recent_days = sorted(weighted)[-WINDOW_DAYS:]
    heat = 0.0
    if len(recent_days) >= MIN_SAMPLES:
        heat = _damp(sum(e for _, e, _ in recent_days) / len(recent_days))
    return FeedbackCorrection(draw, counts, heat, len(recent_days))
