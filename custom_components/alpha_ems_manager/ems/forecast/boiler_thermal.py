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


def _fit_heat(quarters: list[Quarter], loss: float) -> tuple[float | None, int]:
    """Pooled electric kWh per K of rise over heat-pump episodes, and the count."""
    kwh_sum = rise_sum = 0.0
    episodes = 0
    ep_kwh = ep_rise = 0.0
    open_ep = False

    def close() -> None:
        nonlocal kwh_sum, rise_sum, episodes, ep_kwh, ep_rise, open_ep
        if open_ep and ep_rise >= MIN_EPISODE_RISE_C and ep_kwh > 0:
            kwh_sum += ep_kwh
            rise_sum += ep_rise
            episodes += 1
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
        open_ep = True
        ep_kwh += k1
        ep_rise += (t1 - t0) + loss * (t0 - BOILER_AMBIENT_C)
    close()
    if episodes < MIN_HEATING_EPISODES or rise_sum <= 0:
        return None, episodes
    return (
        _clamp(
            kwh_sum / rise_sum,
            BOILER_HEAT_KWH_EL_PER_K_MIN,
            BOILER_HEAT_KWH_EL_PER_K_MAX,
        ),
        episodes,
    )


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
        heat_confidence=round(min(1.0, episodes / (2 * MIN_HEATING_EPISODES)), 3),
        loss_confidence=round(min(1.0, stretches / (2 * MIN_IDLE_STRETCHES)), 3),
    )
