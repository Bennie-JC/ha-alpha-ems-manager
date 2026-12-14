"""Power-profile features and shape scores for appliance recognition.

Pure: no Home Assistant or recorder imports. The caller injects the history
as a series of ``(timestamp, watts)`` samples; a gap is ``None`` and is never
treated as zero (it is skipped, and it ends a running "on" period).

The result is one extra signal for the function classifier, not a verdict:
a bounded score (0..1) per shape plus the best matching shape. Too little
history returns ``None`` (no signal), never a negative one.

All weights and thresholds below are UNCALIBRATED first guesses. They are
named constants so a later calibration is a one-line change.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from statistics import median


class Shape(StrEnum):
    """Power shapes a device can show."""

    CYCLIC_PROGRAMME = "cyclic_programme"
    LONG_CONSTANT_CHARGE = "long_constant_charge"
    THERMOSTAT_DUTY_CYCLE = "thermostat_duty_cycle"
    ALWAYS_ON_STANDBY = "always_on_standby"


@dataclass(frozen=True, slots=True)
class PowerSample:
    """One power reading; ``watts`` is ``None`` for a gap."""

    timestamp: datetime
    watts: float | None


@dataclass(frozen=True, slots=True)
class PowerFeatures:
    """Features extracted from the valid samples."""

    peak_w: float
    standby_w: float
    duty_cycle: float
    cycle_count: int
    median_cycle_s: float | None
    # Coefficient of variation of the power inside "on" periods (None if never on).
    on_variation: float | None
    # Share of the 24 hours of the day that contain "on" samples (0..1).
    active_hours_share: float


@dataclass(frozen=True, slots=True)
class PowerProfileSignal:
    """Bounded scores per shape and the matched shape (None if no match)."""

    scores: dict[Shape, float]
    matched: Shape | None
    features: PowerFeatures


# --- Uncalibrated constants -------------------------------------------------
MIN_VALID_SAMPLES = 48
MIN_SPAN_S = 24 * 3600.0
# A sample is "on" above standby + this share of the (peak - standby) range.
ON_RANGE_SHARE = 0.05
ON_MIN_DELTA_W = 5.0
STANDBY_PERCENTILE = 0.1
# Below this score no shape is reported as matched.
MIN_MATCH_SCORE = 0.5

STANDBY_MAX_PEAK_W = 150.0
CHARGE_MIN_CYCLE_S = 3600.0
CHARGE_MAX_VARIATION = 0.15
CYCLIC_MIN_CYCLE_S = 1800.0
CYCLIC_MAX_CYCLE_S = 4 * 3600.0
CYCLIC_MIN_VARIATION = 0.3
THERMOSTAT_MIN_CYCLE_S = 120.0
THERMOSTAT_MAX_CYCLE_S = 1800.0
THERMOSTAT_MIN_CYCLES = 8
THERMOSTAT_MIN_DUTY = 0.1
THERMOSTAT_MAX_DUTY = 0.8

# Weights per shape; each row sums to 1.
W_STANDBY = (0.7, 0.3)  # low peak, stable level
W_CHARGE = (0.4, 0.4, 0.2)  # long cycle, constant level, few cycles
W_THERMOSTAT = (0.35, 0.35, 0.3)  # cycle length, cycle count, duty band
W_CYCLIC = (0.4, 0.4, 0.2)  # cycle length, varying level, low duty


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def _in_band(x: float, lo: float, hi: float) -> float:
    """1 inside [lo, hi], falling linearly to 0 at half of lo / twice hi."""
    if lo <= x <= hi:
        return 1.0
    if x < lo:
        return _clip((x - lo / 2) / (lo / 2))
    return _clip(1.0 - (x - hi) / hi)


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def extract_features(samples: Iterable[PowerSample]) -> PowerFeatures | None:
    """Extract features, or ``None`` when the history is too short."""
    ordered = sorted(samples, key=lambda s: s.timestamp)
    valid = [s for s in ordered if s.watts is not None]
    if len(valid) < MIN_VALID_SAMPLES:
        return None
    if (valid[-1].timestamp - valid[0].timestamp).total_seconds() < MIN_SPAN_S:
        return None
    values = sorted(s.watts for s in valid if s.watts is not None)
    peak = values[-1]
    standby = _percentile(values, STANDBY_PERCENTILE)
    threshold = standby + max(ON_RANGE_SHARE * (peak - standby), ON_MIN_DELTA_W)

    on_count = 0
    on_values: list[float] = []
    hours: set[int] = set()
    runs: list[float] = []
    run_start: datetime | None = None
    run_end: datetime | None = None
    for s in ordered:
        if s.watts is None:
            # A gap is unknown: it neither counts nor ends a running period.
            continue
        if s.watts > threshold:
            on_count += 1
            on_values.append(s.watts)
            hours.add(s.timestamp.hour)
            if run_start is None:
                run_start = s.timestamp
            run_end = s.timestamp
        elif run_start is not None and run_end is not None:
            runs.append((run_end - run_start).total_seconds())
            run_start = run_end = None
    if run_start is not None and run_end is not None:
        runs.append((run_end - run_start).total_seconds())

    variation: float | None = None
    if on_values:
        mean = sum(on_values) / len(on_values)
        if mean > 0:
            var = sum((v - mean) ** 2 for v in on_values) / len(on_values)
            variation = var**0.5 / mean
    return PowerFeatures(
        peak_w=peak,
        standby_w=standby,
        duty_cycle=on_count / len(valid),
        cycle_count=len(runs),
        median_cycle_s=float(median(runs)) if runs else None,
        on_variation=variation,
        active_hours_share=len(hours) / 24,
    )


def score_features(f: PowerFeatures) -> dict[Shape, float]:
    """Score every shape in 0..1 (uncalibrated)."""
    cyc = f.median_cycle_s
    var = f.on_variation
    standby_level = (
        _clip(1 - (f.peak_w - f.standby_w) / max(f.peak_w, 1.0)) if f.peak_w else 1.0
    )
    standby = (
        W_STANDBY[0] * _clip(1 - f.peak_w / STANDBY_MAX_PEAK_W)
        + W_STANDBY[1] * standby_level
    )
    if cyc is None or var is None:
        # Never "on": only the stand-by shape can apply.
        zero = 0.0
        return {
            Shape.CYCLIC_PROGRAMME: zero,
            Shape.LONG_CONSTANT_CHARGE: zero,
            Shape.THERMOSTAT_DUTY_CYCLE: zero,
            Shape.ALWAYS_ON_STANDBY: _clip(standby),
        }
    charge = (
        W_CHARGE[0] * _clip(cyc / CHARGE_MIN_CYCLE_S)
        + W_CHARGE[1] * _clip(1 - var / CHARGE_MAX_VARIATION / 2)
        + W_CHARGE[2] * (1.0 if f.cycle_count <= 3 else 0.0)
    )
    thermostat = (
        W_THERMOSTAT[0] * _in_band(cyc, THERMOSTAT_MIN_CYCLE_S, THERMOSTAT_MAX_CYCLE_S)
        + W_THERMOSTAT[1] * _clip(f.cycle_count / THERMOSTAT_MIN_CYCLES)
        + W_THERMOSTAT[2]
        * _in_band(f.duty_cycle, THERMOSTAT_MIN_DUTY, THERMOSTAT_MAX_DUTY)
    )
    cyclic = (
        W_CYCLIC[0] * _in_band(cyc, CYCLIC_MIN_CYCLE_S, CYCLIC_MAX_CYCLE_S)
        + W_CYCLIC[1] * _clip(var / CYCLIC_MIN_VARIATION)
        + W_CYCLIC[2] * _clip(1 - f.duty_cycle / THERMOSTAT_MAX_DUTY)
    )
    if f.peak_w <= STANDBY_MAX_PEAK_W:
        # A device that never leaves the stand-by band is not a programme.
        charge = cyclic = thermostat = 0.0
    return {
        Shape.CYCLIC_PROGRAMME: _clip(cyclic),
        Shape.LONG_CONSTANT_CHARGE: _clip(charge),
        Shape.THERMOSTAT_DUTY_CYCLE: _clip(thermostat),
        Shape.ALWAYS_ON_STANDBY: _clip(standby),
    }


def score_power_profile(samples: Iterable[PowerSample]) -> PowerProfileSignal | None:
    """Score a power history against the known shapes.

    Returns ``None`` (no signal) when the history is too short. The matched
    shape is the highest score (ties: declaration order of ``Shape``), or
    ``None`` when no score reaches ``MIN_MATCH_SCORE``.
    """
    features = extract_features(samples)
    if features is None:
        return None
    scores = score_features(features)
    best = max(Shape, key=lambda s: scores[s])
    matched = best if scores[best] >= MIN_MATCH_SCORE else None
    return PowerProfileSignal(scores=scores, matched=matched, features=features)
