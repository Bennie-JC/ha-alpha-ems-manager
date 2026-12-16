"""Which side of the battery a cumulative energy counter measures (pure).

A battery charge/discharge counter counts either on the DC side (what enters
and leaves the cells, the same quantity as the SoC change) or on the AC side
(what crosses the inverter, the integral of the measured battery power). Over
a window of several hours the two hypotheses predict different net energy:

* DC: ``charge delta - discharge delta`` equals the SoC-derived energy change;
* AC: it equals the integrated AC battery flow instead.

The verdict is ``dc``, ``ac`` or ``undetermined`` with a reason. A counter
delta that is negative, non-numeric or larger than the battery can physically
move is rejected (verdict ``undetermined``); it is never counted as zero.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

SIDE_DC: Final = "dc"
SIDE_AC: Final = "ac"
SIDE_UNDETERMINED: Final = "undetermined"

#: One plausibility step is at least a quarter of an hour.
QUARTER_HOURS: Final = 0.25
#: Shortest window that gets a verdict. Counters tick in 0.1 kWh steps.
MIN_WINDOW_HOURS: Final = 3.0
#: Least counter throughput (charge + discharge) over the window.
MIN_THROUGHPUT_KWH: Final = 1.0
#: Match tolerance: the larger of an absolute floor and a share of throughput.
TOLERANCE_FLOOR_KWH: Final = 0.2
TOLERANCE_SHARE: Final = 0.03


@dataclass(frozen=True, slots=True)
class CounterSample:
    """One reading. Cumulative values; ``None`` when not readable."""

    hours: float  # monotonic time in hours
    charge_kwh: float | None
    discharge_kwh: float | None
    soc_kwh: float | None
    ac_charge_kwh: float | None
    ac_discharge_kwh: float | None


@dataclass(frozen=True, slots=True)
class CounterSide:
    side: str
    reason: str
    window_hours: float | None = None


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def delta_problem(
    previous: object, current: object, elapsed_hours: float, max_kw: float
) -> str | None:
    """Why a counter step is unusable, or ``None`` when it is plausible."""
    before, after = _num(previous), _num(current)
    if before is None or after is None:
        return "non_numeric"
    delta = after - before
    if delta < 0:
        return "negative_delta"
    if delta > max_kw * max(elapsed_hours, QUARTER_HOURS) + 1e-9:
        return "over_power_delta"
    return None


def _limit(value: float | None, fallback_kw: float) -> float:
    number = _num(value)
    return number if number is not None and number > 0 else fallback_kw


def classify_counter_side(
    samples: Sequence[CounterSample],
    max_charge_kw: float | None,
    max_discharge_kw: float | None,
    fallback_kw: float,
) -> CounterSide:
    """Classify the counters over the window the samples span.

    ``fallback_kw`` is the power limit used for a direction whose configured
    maximum is unset.
    """
    if len(samples) < 2:
        return CounterSide(SIDE_UNDETERMINED, "window_too_short")
    charge_limit = _limit(max_charge_kw, fallback_kw)
    discharge_limit = _limit(max_discharge_kw, fallback_kw)
    for prev, cur in pairwise(samples):
        elapsed = cur.hours - prev.hours
        problem = delta_problem(
            prev.charge_kwh, cur.charge_kwh, elapsed, charge_limit
        ) or delta_problem(
            prev.discharge_kwh, cur.discharge_kwh, elapsed, discharge_limit
        )
        if problem:
            return CounterSide(SIDE_UNDETERMINED, problem)
    first, last = samples[0], samples[-1]
    window = last.hours - first.hours
    if window < MIN_WINDOW_HOURS:
        return CounterSide(SIDE_UNDETERMINED, "window_too_short", window)
    charge = (last.charge_kwh or 0.0) - (first.charge_kwh or 0.0)
    discharge = (last.discharge_kwh or 0.0) - (first.discharge_kwh or 0.0)
    throughput = charge + discharge
    if throughput < MIN_THROUGHPUT_KWH:
        return CounterSide(SIDE_UNDETERMINED, "delta_too_small", window)
    soc_a, soc_b = _num(first.soc_kwh), _num(last.soc_kwh)
    if soc_a is None or soc_b is None:
        return CounterSide(SIDE_UNDETERMINED, "no_soc", window)
    ac = [
        _num(v)
        for v in (
            first.ac_charge_kwh,
            last.ac_charge_kwh,
            first.ac_discharge_kwh,
            last.ac_discharge_kwh,
        )
    ]
    if any(v is None for v in ac):
        return CounterSide(SIDE_UNDETERMINED, "no_balance", window)
    ac_net = (ac[1] - ac[0]) - (ac[3] - ac[2])  # type: ignore[operator]
    counter_net = charge - discharge
    tolerance = max(TOLERANCE_FLOOR_KWH, TOLERANCE_SHARE * throughput)
    dc_match = abs(counter_net - (soc_b - soc_a)) <= tolerance
    ac_match = abs(counter_net - ac_net) <= tolerance
    if dc_match and ac_match:
        return CounterSide(SIDE_UNDETERMINED, "ambiguous", window)
    if dc_match:
        return CounterSide(SIDE_DC, "matches_soc_energy", window)
    if ac_match:
        return CounterSide(SIDE_AC, "matches_ac_balance", window)
    return CounterSide(SIDE_UNDETERMINED, "no_match", window)


class CounterWindow:
    """Bounded in-memory sample window fed by the coordinator tick.

    Keeps one sample per ``min_gap_hours`` and integrates the AC battery flow
    (kW readings) between ticks; a gap above ``max_gap_hours`` adds nothing.
    """

    def __init__(
        self,
        max_samples: int = 48,
        min_gap_hours: float = QUARTER_HOURS,
        max_gap_hours: float = 0.1,
    ) -> None:
        self._samples: list[CounterSample] = []
        self._max = max_samples
        self._min_gap = min_gap_hours
        self._max_gap = max_gap_hours
        self._tick: float | None = None
        self._ac_charge = 0.0
        self._ac_discharge = 0.0

    @property
    def samples(self) -> list[CounterSample]:
        return list(self._samples)

    def record(
        self,
        hours: float,
        charge_kwh: float | None,
        discharge_kwh: float | None,
        soc_kwh: float | None,
        ac_charge_kw: float | None,
        ac_discharge_kw: float | None,
    ) -> None:
        previous, self._tick = self._tick, hours
        if previous is not None:
            gap = hours - previous
            if gap < 0:
                self._samples.clear()
            elif gap <= self._max_gap:
                self._ac_charge += max(_num(ac_charge_kw) or 0.0, 0.0) * gap
                self._ac_discharge += max(_num(ac_discharge_kw) or 0.0, 0.0) * gap
            else:
                # A silence: the integral is no longer continuous.
                self._samples.clear()
        if self._samples and hours - self._samples[-1].hours < self._min_gap:
            return
        self._samples.append(
            CounterSample(
                hours,
                charge_kwh,
                discharge_kwh,
                soc_kwh,
                self._ac_charge,
                self._ac_discharge,
            )
        )
        del self._samples[: -self._max]
