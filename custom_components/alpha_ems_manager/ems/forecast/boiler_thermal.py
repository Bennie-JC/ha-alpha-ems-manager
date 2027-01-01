"""Learn the boiler's heat-up rate and standing loss from quarter data.

Pure functions, no Home Assistant imports. Input is one chronological series
of ``(kwh, temp_c)`` per quarter: the measured boiler energy of that quarter
and the stored water temperature (a point sample taken when the quarter was
finalised). ``None`` marks an unusable quarter (missing, partial, inside a
legionella run window); it also breaks any episode or idle stretch.

* Standing loss: over idle stretches (standby quarters, no tapping drop) the
  decay of ``T - BOILER_AMBIENT_C`` per quarter is fitted by least squares.
* Heat-up rate: over heating episodes (consecutive heat-pump quarters with a
  rising temperature) the pooled electric kWh per K of rise, with the standing
  loss added back to the observed rise.

* Heat-up rate per temperature band: the same episodes, pooled separately for
  episodes at or below ``BOILER_BAND_SPLIT_C`` and above it. An episode that
  crosses the split is ignored for the bands (it still counts in the single
  pooled value), because its kWh cannot be assigned to one band. The upper tank
  layer is what is measured, so the band values are rough and their confidence
  stays low.

Each value is ``None`` until its minimum counts are met, and is clamped to its
physical bounds. The result is a pure function of the series, so re-running it
over the same stored days gives the same values.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ...const import (
    BOILER_AMBIENT_C,
    BOILER_HEAT_KWH_EL_PER_K_MAX,
    BOILER_HEAT_KWH_EL_PER_K_MIN,
    BOILER_LOSS_PER_STEP,
    BOILER_LOSS_PER_STEP_MAX,
    BOILER_LOSS_PER_STEP_MIN,
)
from .boiler_power_levels import QUARTER_H, SPLIT_KW, STANDBY_KW
from .boiler_taps import WATER_KWH_PER_L_K

#: A quarter-to-quarter drop larger than this (K) is a tapping, not a loss.
TAP_DROP_C = 1.0
#: Idle: a temperature rise above this (K) between quarters is not standing loss.
IDLE_RISE_TOLERANCE_C = 0.3
#: Idle samples need at least this difference to the ambient (K).
MIN_IDLE_DELTA_C = 10.0
#: Quarters (transitions) an idle stretch needs to count.
MIN_IDLE_STRETCH_QUARTERS = 6
#: Idle stretches and transitions needed before the loss is reported.
MIN_IDLE_STRETCHES = 4
MIN_IDLE_TRANSITIONS = 40
#: A heating episode needs at least this total rise (K) to count.
MIN_EPISODE_RISE_C = 1.0
#: Heating episodes needed before the heat-up rate is reported.
MIN_HEATING_EPISODES = 6

#: Band split (C): episodes entirely at or below it are "low", entirely above "high".
BOILER_BAND_SPLIT_C = 55.0

Quarter = tuple[float | None, float | None]


@dataclass(frozen=True)
class BoilerThermal:
    """Learned values (``None`` until confident), counts and confidence 0..1."""

    heat_kwh_el_per_k: float | None
    loss_per_step: float | None
    heating_episodes: int
    idle_stretches: int
    idle_transitions: int
    heat_confidence: float
    loss_confidence: float


def _num(value: float | None) -> float | None:
    if value is None or isinstance(value, bool) or not math.isfinite(value):
        return None
    return float(value)


def _clean(series: Sequence[Quarter]) -> list[Quarter]:
    out: list[Quarter] = []
    for kwh, temp in series:
        k, t = _num(kwh), _num(temp)
        out.append((k if k is not None and k >= 0 else None, t))
    return out


def _clamp(value: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, value))


def _fit_loss(quarters: list[Quarter]) -> tuple[float | None, int, int]:
    """Loss per quarter, idle stretch count and transition count."""
    num = den = 0.0
    stretches = transitions = 0
    run = 0
    for i in range(1, len(quarters) + 1):
        ok = False
        if i < len(quarters):
            (_, t0), (k1, t1) = quarters[i - 1], quarters[i]
            if (
                t0 is not None
                and t1 is not None
                and k1 is not None
                and k1 / QUARTER_H <= STANDBY_KW
                and -TAP_DROP_C <= t1 - t0 <= IDLE_RISE_TOLERANCE_C
                and t0 - BOILER_AMBIENT_C >= MIN_IDLE_DELTA_C
            ):
                ok = True
                run += 1
                d0, d1 = t0 - BOILER_AMBIENT_C, t1 - BOILER_AMBIENT_C
                num += d0 * d1
                den += d0 * d0
        if not ok:
            if run >= MIN_IDLE_STRETCH_QUARTERS:
                stretches += 1
                transitions += run
            elif run:
                # Too short a stretch: take its samples back out.
                for j in range(i - run, i):
                    d0 = quarters[j - 1][1] - BOILER_AMBIENT_C
                    d1 = quarters[j][1] - BOILER_AMBIENT_C
                    num -= d0 * d1
                    den -= d0 * d0
            run = 0
    if stretches < MIN_IDLE_STRETCHES or transitions < MIN_IDLE_TRANSITIONS or den <= 0:
        return None, stretches, transitions
    loss = 1.0 - num / den
    return (
        _clamp(loss, BOILER_LOSS_PER_STEP_MIN, BOILER_LOSS_PER_STEP_MAX),
        (stretches),
        transitions,
    )


@dataclass(frozen=True)
class HeatupBand:
    """Heat-up value of one temperature band (``None`` below the minimum)."""

    heat_kwh_el_per_k: float | None
    episodes: int
    confidence: float


def _heat_episodes(
    quarters: list[Quarter], loss: float
) -> list[tuple[float, float, float, float]]:
    """Valid heat-pump episodes as ``(kwh, rise, start_temp, end_temp)``."""
    found: list[tuple[float, float, float, float]] = []
    ep_kwh = ep_rise = 0.0
    start = end = 0.0
    open_ep = False

    def close() -> None:
        nonlocal ep_kwh, ep_rise, open_ep
        if open_ep and ep_rise >= MIN_EPISODE_RISE_C and ep_kwh > 0:
            found.append((ep_kwh, ep_rise, start, end))
        ep_kwh = ep_rise = 0.0
        open_ep = False

    for i in range(1, len(quarters)):
        (_, t0), (k1, t1) = quarters[i - 1], quarters[i]
        kw = None if k1 is None else k1 / QUARTER_H
        usable = (
            t0 is not None
            and t1 is not None
            and kw is not None
            and STANDBY_KW < kw <= SPLIT_KW
            and t1 - t0 >= 0
        )
        if not usable:
            close()
            continue
        if not open_ep:
            start = t0
        open_ep = True
        end = t1
        ep_kwh += k1
        ep_rise += (t1 - t0) + loss * (t0 - BOILER_AMBIENT_C)
    close()
    return found


def _pool(episodes: list[tuple[float, float, float, float]]) -> float | None:
    """Pooled kWh per K, clamped; ``None`` below the episode minimum."""
    rise_sum = sum(e[1] for e in episodes)
    if len(episodes) < MIN_HEATING_EPISODES or rise_sum <= 0:
        return None
    return _clamp(
        sum(e[0] for e in episodes) / rise_sum,
        BOILER_HEAT_KWH_EL_PER_K_MIN,
        BOILER_HEAT_KWH_EL_PER_K_MAX,
    )


def _confidence(episodes: int) -> float:
    return round(min(1.0, episodes / (2 * MIN_HEATING_EPISODES)), 3)


def _fit_heat(quarters: list[Quarter], loss: float) -> tuple[float | None, int]:
    """Pooled electric kWh per K of rise over heat-pump episodes, and the count."""
    found = _heat_episodes(quarters, loss)
    return _pool(found), len(found)


def fit_heat_bands(
    series: Sequence[Quarter], loss: float | None = None
) -> dict[str, HeatupBand]:
    """Heat-up value per band, ``{"low": ..., "high": ...}``.

    ``low`` holds episodes with every temperature at or below
    ``BOILER_BAND_SPLIT_C``, ``high`` episodes that start above it. An episode
    that crosses the split is ignored. ``loss`` defaults to the fitted standing
    loss, else the default.
    """
    quarters = _clean(series)
    if loss is None:
        loss = _fit_loss(quarters)[0]
    if loss is None:
        loss = BOILER_LOSS_PER_STEP
    found = _heat_episodes(quarters, loss)
    low = [e for e in found if e[3] <= BOILER_BAND_SPLIT_C]
    high = [e for e in found if e[2] > BOILER_BAND_SPLIT_C]
    return {
        name: HeatupBand(_pool(eps), len(eps), _confidence(len(eps)))
        for name, eps in (("low", low), ("high", high))
    }


def learn_boiler_thermal(series: Sequence[Quarter]) -> BoilerThermal:
    """Heat-up rate and standing loss from the chronological quarter series."""
    quarters = _clean(series)
    loss, stretches, transitions = _fit_loss(quarters)
    heat, episodes = _fit_heat(quarters, BOILER_LOSS_PER_STEP if loss is None else loss)
    return BoilerThermal(
        heat_kwh_el_per_k=heat,
        loss_per_step=loss,
        heating_episodes=episodes,
        idle_stretches=stretches,
        idle_transitions=transitions,
        heat_confidence=_confidence(episodes),
        loss_confidence=round(min(1.0, stretches / (2 * MIN_IDLE_STRETCHES)), 3),
    )


#: Conservative bounds of the effective heating COP. The lower bound is the
#: resistive level; the cap stays below the generic heat-pump maximum because
#: the band data behind it is simulated research, not a measurement.
BAND_COP_MIN = 1.0
BAND_COP_MAX = 4.5


def band_cop(
    heat_kwh_el_per_k: float | None, volume_l: float, fallback: float
) -> float:
    """Effective COP of a water band from its learned heat-up value.

    ``heat capacity (kWh/K) / learned electric kWh per K``, bounded to
    [``BAND_COP_MIN``, ``BAND_COP_MAX``]. A missing, non-finite or non-positive
    value, or an unusable volume, gives ``fallback`` (the ambient COP), itself
    bounded. A hotter band learns a higher kWh per K, so a lower COP.
    """
    if (
        isinstance(heat_kwh_el_per_k, bool)
        or not isinstance(heat_kwh_el_per_k, (int, float))
        or not math.isfinite(heat_kwh_el_per_k)
        or heat_kwh_el_per_k <= 0
        or not math.isfinite(volume_l)
        or volume_l <= 0
    ):
        return _clamp(fallback, BAND_COP_MIN, BAND_COP_MAX)
    return _clamp(
        volume_l * WATER_KWH_PER_L_K / heat_kwh_el_per_k, BAND_COP_MIN, BAND_COP_MAX
    )


def apply_heat_correction(
    heat_kwh_el_per_k: float | None, fraction: float
) -> float | None:
    """Learned heat-up value scaled by ``1 + fraction``; ``None`` stays ``None``."""
    if heat_kwh_el_per_k is None or not fraction:
        return heat_kwh_el_per_k
    return heat_kwh_el_per_k * (1.0 + fraction)
