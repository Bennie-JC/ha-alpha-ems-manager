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
from datetime import UTC, datetime, timedelta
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


#: Source label of a round trip learned from AC-side counters.
SOURCE_COUNTERS: Final = "counters"
#: Counter throughput (kWh) at which the counter round trip reaches its cap.
CONFIDENCE_FULL_KWH: Final = 20.0
#: A single short window never counts as a proven value.
CONFIDENCE_CAP: Final = 0.6


@dataclass(frozen=True, slots=True)
class CounterRoundTrip:
    """AC round trip from counters; ``value`` is ``None`` with a ``reason``."""

    value: float | None
    confidence: float
    reason: str


def ac_round_trip(
    samples: Sequence[CounterSample], verdict: CounterSide
) -> CounterRoundTrip:
    """AC round trip over the window: discharge / (charge - stored change).

    Only an ``ac`` verdict counts (the counters then include the inverter
    loss, so the inverter factor is 1.0). Otherwise, or when the net energy
    that went through the battery is too small or the ratio is not a
    plausible efficiency, there is no value; nothing is counted as zero.
    """
    if verdict.side != SIDE_AC:
        return CounterRoundTrip(None, 0.0, f"side_{verdict.side}")
    if len(samples) < 2:
        return CounterRoundTrip(None, 0.0, "window_too_short")
    first, last = samples[0], samples[-1]
    values = [
        _num(v)
        for v in (
            first.charge_kwh,
            last.charge_kwh,
            first.discharge_kwh,
            last.discharge_kwh,
            first.soc_kwh,
            last.soc_kwh,
        )
    ]
    if any(v is None for v in values):
        return CounterRoundTrip(None, 0.0, "non_numeric")
    c0, c1, d0, d1, s0, s1 = values  # type: ignore[misc]
    charge, discharge = c1 - c0, d1 - d0
    if charge < 0 or discharge < 0:
        return CounterRoundTrip(None, 0.0, "negative_delta")
    stored_in = charge - (s1 - s0)
    if discharge < MIN_THROUGHPUT_KWH / 2 or stored_in < MIN_THROUGHPUT_KWH / 2:
        return CounterRoundTrip(None, 0.0, "delta_too_small")
    ratio = discharge / stored_in
    if not 0.0 < ratio < 1.0:
        return CounterRoundTrip(None, 0.0, "implausible_ratio")
    confidence = CONFIDENCE_CAP * min(1.0, (charge + discharge) / CONFIDENCE_FULL_KWH)
    return CounterRoundTrip(ratio, round(confidence, 4), "from_ac_counters")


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


#: Reasons a quarter's counter delta cannot be used.
REASON_COUNTER_RESET = "counter_reset"
REASON_COUNTER_MISSING = "counter_missing"
#: A boundary reading older than this (seconds) counts as missing.
COUNTER_MAX_AGE_S = 300.0
_QUARTER = timedelta(minutes=15)


class QuarterCounterDelta:
    """Per-quarter delta of the cumulative battery charge and discharge counters.

    Keeps the last valid reading of every quarter, i.e. the reading just before
    the next boundary. A quarter's delta is its last reading minus the last
    reading of the quarter before. Fed by the coordinator with the readings it
    already takes; it never reads an entity itself.
    """

    def __init__(self, max_quarters: int = 48, max_age_s: float = COUNTER_MAX_AGE_S):
        self._last: dict[datetime, tuple[datetime, float, float]] = {}
        self._max = max_quarters
        self._max_age = timedelta(seconds=max_age_s)

    @staticmethod
    def _floor(moment: datetime) -> datetime:
        utc = moment.astimezone(UTC)
        return utc.replace(minute=utc.minute // 15 * 15, second=0, microsecond=0)

    def record(
        self, moment: datetime, charge_kwh: float | None, discharge_kwh: float | None
    ) -> None:
        """Store a reading; an unavailable counter (either ``None``) is skipped."""
        charge, discharge = _num(charge_kwh), _num(discharge_kwh)
        if charge is None or discharge is None:
            return
        self._last[self._floor(moment)] = (moment.astimezone(UTC), charge, discharge)
        for old in sorted(self._last)[: -self._max]:
            del self._last[old]

    def delta(self, start: datetime) -> tuple[float, float] | str:
        """Return ``(charge_kwh, discharge_kwh)`` of the quarter or a reason."""
        start = self._floor(start)
        before = self._last.get(start - _QUARTER)
        after = self._last.get(start)
        if (
            before is None
            or after is None
            or before[0] < start - self._max_age
            or after[0] < start + _QUARTER - self._max_age
        ):
            return REASON_COUNTER_MISSING
        charge, discharge = after[1] - before[1], after[2] - before[2]
        if charge < 0 or discharge < 0:
            return REASON_COUNTER_RESET
        return charge, discharge
