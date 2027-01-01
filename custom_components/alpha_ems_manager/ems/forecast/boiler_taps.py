"""Learn hot-water tap events from the boiler temperature series.

Pure functions, no Home Assistant imports and no storage. Input is a
chronological series of :class:`TapSample` (time, tank temperature, heating
power, legionella flag) and the learned standing loss of ``boiler_thermal``.

Between two consecutive samples the tank is expected to cool by standing loss
only. A drop beyond that (the *residual*) is a tap. Consecutive samples whose
residual is at least ``start_k`` form one event; the event's drop is the sum
of the residuals and must reach ``min_drop_k``, so sensor noise below the
threshold never yields an event. Samples go through ``BoilerTempFilter`` first
to reject single false readings.

An event ends at the first sample without a residual, a heating sample, a
legionella sample or a gap longer than ``max_gap_s``. Samples with heating
power or inside a legionella run never take part in an event, and the sample
pair across such a sample is not compared. Thermal energy is
``volume_l * 4.186 / 3600 * drop_k`` kWh_th. All thresholds are parameters,
because the real sensor resolution is unknown.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ...const import (
    BOILER_AMBIENT_C,
    BOILER_LOSS_PER_STEP,
    DEFAULT_BOILER_VOLUME_L,
)
from .boiler_power_levels import QUARTER_H, STANDBY_KW
from .boiler_temp_filter import BoilerTempFilter

#: A residual drop per step at or above this (K) starts or extends an event.
TAP_START_K = 0.5
#: An event needs at least this total drop (K).
TAP_MIN_DROP_K = 1.0
#: Samples further apart than this (s) are not compared.
TAP_MAX_GAP_S = 1800.0
#: Specific heat of water in kWh_th per litre and K.
WATER_KWH_PER_L_K = 4.186 / 3600.0

_QUARTER_S = QUARTER_H * 3600.0


@dataclass(frozen=True)
class TapSample:
    """One boiler reading: ``ts`` in seconds, ``temp_c`` and the context."""

    ts: float
    temp_c: float | None
    heating_kw: float | None = None
    legionella: bool = False


@dataclass(frozen=True)
class TapEvent:
    """A learned tap: start (``ts`` of the last sample before it), drop, energy."""

    start: float
    end: float
    drop_k: float
    kwh_th: float


def _finite(value: float | None) -> float | None:
    if value is None or isinstance(value, bool) or not math.isfinite(value):
        return None
    return float(value)


def _expected(t0: float, dt_s: float, loss: float) -> float:
    """Temperature after ``dt_s`` of standing loss only."""
    keep = (1.0 - loss) ** (dt_s / _QUARTER_S)
    return BOILER_AMBIENT_C + (t0 - BOILER_AMBIENT_C) * keep


def detect_taps(
    samples: Sequence[TapSample],
    loss_per_step: float | None = None,
    *,
    volume_l: float = DEFAULT_BOILER_VOLUME_L,
    start_k: float = TAP_START_K,
    min_drop_k: float = TAP_MIN_DROP_K,
    max_gap_s: float = TAP_MAX_GAP_S,
) -> list[TapEvent]:
    """Return the tap events found in ``samples`` (chronological)."""
    loss = _finite(loss_per_step)
    if loss is None or not 0.0 <= loss < 1.0:
        loss = BOILER_LOSS_PER_STEP
    flt = BoilerTempFilter()
    events: list[TapEvent] = []
    prev: tuple[float, float] | None = None  # (ts, filtered temp)
    start: float | None = None
    end = 0.0
    drop = 0.0

    def close() -> None:
        nonlocal start, drop
        if start is not None and drop >= min_drop_k:
            events.append(
                TapEvent(start, end, drop, volume_l * WATER_KWH_PER_L_K * drop)
            )
        start, drop = None, 0.0

    last_ts: float | None = None
    for s in samples:
        ts = _finite(s.ts)
        if ts is None or (last_ts is not None and ts <= last_ts):
            continue
        last_ts = ts
        heating = _finite(s.heating_kw)
        raw = _finite(s.temp_c)
        if (
            s.legionella
            or (heating is not None and heating > STANDBY_KW)
            or raw is None
        ):
            close()
            prev = None
            continue
        temp = flt.update(raw, stamp=ts)
        if temp is None:
            continue
        if prev is not None and ts - prev[0] <= max_gap_s:
            residual = _expected(prev[1], ts - prev[0], loss) - temp
            if residual >= start_k:
                if start is None:
                    start = prev[0]
                drop += residual
                end = ts
            else:
                close()
        else:
            close()
        prev = (ts, temp)
    close()
    return events
