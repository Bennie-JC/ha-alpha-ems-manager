"""Sign-convention and unit detection from short history samples.

Pure functions, no Home Assistant import and no recorder access: callers pass
samples as ``(timestamp, value)`` pairs (``datetime`` or epoch seconds).

The grid sign is correlated with an independent signal, the PV surplus
(PV production minus house load: a surplus means export). The battery sign is
correlated with the SoC trend (SoC rising while charging). Detection never
defaults to ``certain``: it needs ``MIN_SAMPLES_CERTAIN`` aligned samples and
``|r| >= CERTAIN_CORRELATION``. The sign conventions are safety-critical, so
anything below ``certain`` stays flagged for confirmation.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import pairwise

from .confidence import Confidence, Source, discovered
from .profile import BatteryInfo, InstallationProfile

Timestamp = datetime | float | int
Sample = tuple[Timestamp, float]

IMPORT_POSITIVE = "import_positive"
EXPORT_POSITIVE = "export_positive"
CHARGE_POSITIVE = "charge_positive"
DISCHARGE_POSITIVE = "discharge_positive"

#: Minimum aligned samples for ``certain`` / ``likely``.
MIN_SAMPLES_CERTAIN = 24
MIN_SAMPLES_LIKELY = 8
#: Minimum ``|r|`` for ``certain`` / ``likely``.
CERTAIN_CORRELATION = 0.8
LIKELY_CORRELATION = 0.5
#: Largest gap (seconds) between two samples that are paired.
MAX_ALIGN_GAP_S = 300.0
#: Variation (relative to the larger magnitude) below which a series is flat.
FLAT_EPSILON = 1e-9

#: Unit -> (kind, factor to the base unit: W for power, kWh for energy).
UNIT_FACTORS: dict[str, tuple[str, float]] = {
    "W": ("power", 1.0),
    "kW": ("power", 1000.0),
    "MW": ("power", 1_000_000.0),
    "Wh": ("energy", 0.001),
    "kWh": ("energy", 1.0),
    "MWh": ("energy", 1000.0),
}

SOURCE = Source(kind="history")


@dataclass(frozen=True)
class SignResult:
    """``convention`` is ``None`` when nothing could be derived (flat/no data)."""

    convention: str | None
    confidence: Confidence
    correlation: float
    samples: int

    @property
    def needs_confirmation(self) -> bool:
        return self.confidence is not Confidence.CERTAIN


@dataclass(frozen=True)
class SignDetection:
    grid: SignResult | None = None
    battery: SignResult | None = None


@dataclass(frozen=True)
class UnitResult:
    factor: float | None
    kind: str | None
    unit: str | None
    changed: bool
    known: bool


def unit_factor(unit: str | None) -> float | None:
    """Factor to W (power units) or kWh (energy units); ``None`` if unknown."""
    entry = UNIT_FACTORS.get((unit or "").strip())
    return entry[1] if entry else None


def convert_samples(samples: Sequence[Sample], unit: str | None) -> list[Sample]:
    """Return the samples scaled to W / kWh (empty when the unit is unknown)."""
    factor = unit_factor(unit)
    if factor is None:
        return []
    return [(t, v * factor) for t, v in samples]


def detect_unit(units: Sequence[tuple[Timestamp, str | None]]) -> UnitResult:
    """Detect the unit from ``(timestamp, unit)`` observations.

    ``changed`` is true when the unit differs over time (a later unit is
    different from an earlier one); the newest unit is the one reported.
    """
    ordered = [u for _, u in sorted(units, key=lambda x: _ts(x[0]))]
    if not ordered:
        return UnitResult(None, None, None, False, False)
    latest = ordered[-1]
    changed = len(set(ordered)) > 1
    entry = UNIT_FACTORS.get((latest or "").strip())
    if entry is None:
        return UnitResult(None, None, latest, changed, False)
    return UnitResult(entry[1], entry[0], latest, changed, True)


def detect_grid_sign(
    grid: Sequence[Sample],
    pv: Sequence[Sample],
    load: Sequence[Sample],
) -> SignResult:
    """Grid sign from the correlation with the PV surplus (``pv - load``).

    All series must already be in the same unit (see ``convert_samples``).
    """
    surplus = _combine(pv, load, lambda p, h: p - h)
    pairs = _pair(grid, surplus)
    xs = [g for g, _ in pairs]
    ys = [s for _, s in pairs]
    return _classify(xs, ys, positive=EXPORT_POSITIVE, negative=IMPORT_POSITIVE)


def detect_battery_sign(power: Sequence[Sample], soc: Sequence[Sample]) -> SignResult:
    """Battery sign from the correlation of power with the SoC trend."""
    ordered = sorted(soc, key=lambda s: _ts(s[0]))
    trend: list[Sample] = []
    for (t0, s0), (t1, s1) in pairwise(ordered):
        dt = _ts(t1) - _ts(t0)
        if 0 < dt <= MAX_ALIGN_GAP_S * 4:
            trend.append((t1, (s1 - s0) / dt))
    pairs = _pair(power, trend)
    xs = [p for p, _ in pairs]
    ys = [d for _, d in pairs]
    return _classify(xs, ys, positive=CHARGE_POSITIVE, negative=DISCHARGE_POSITIVE)


def sign_candidates(
    *,
    grid: Sequence[Sample] | None,
    pv: Sequence[Sample] | None,
    load: Sequence[Sample] | None,
    battery_power: Sequence[Sample] | None = None,
    battery_soc: Sequence[Sample] | None = None,
) -> SignDetection:
    """Run the grid and battery detectors that have all their inputs.

    Gives the balance check a ``SignDetection`` to compare with; existing
    thresholds are unchanged.
    """
    grid_result = None
    if grid and pv and load:
        grid_result = detect_grid_sign(grid, pv, load)
    battery_result = None
    if battery_power and battery_soc:
        battery_result = detect_battery_sign(battery_power, battery_soc)
    return SignDetection(grid=grid_result, battery=battery_result)


def apply_sign_detection(
    profile: InstallationProfile, result: SignDetection
) -> InstallationProfile:
    """Return a new profile with the detected sign fields filled in.

    A detected value replaces the existing sign field when there is none or
    when the existing one is not more confident. Results without a value
    leave the field untouched. Fields below ``certain`` need confirmation.
    """
    grid_meter = profile.grid_meter
    if grid_meter is not None and result.grid is not None:
        new = _field(grid_meter.sign_convention, result.grid)
        if new is not None:
            grid_meter = replace(grid_meter, sign_convention=new)
    batteries = profile.batteries
    if result.battery is not None:
        batteries = tuple(_update_battery(b, result.battery) for b in profile.batteries)
    return replace(profile, grid_meter=grid_meter, batteries=batteries)


def _update_battery(battery: BatteryInfo, result: SignResult) -> BatteryInfo:
    new = _field(battery.sign_convention, result)
    return battery if new is None else replace(battery, sign_convention=new)


def _field(existing, result: SignResult):
    if result.convention is None:
        return None
    if existing is not None and existing.confidence.rank > result.confidence.rank:
        return None
    return discovered(
        result.convention,
        result.confidence,
        SOURCE,
        safety_critical=True,
        needs_confirmation=result.needs_confirmation,
    )


def _classify(
    xs: list[float], ys: list[float], *, positive: str, negative: str
) -> SignResult:
    n = len(xs)
    r = _pearson(xs, ys)
    if r is None:
        return SignResult(None, Confidence.UNCERTAIN, 0.0, n)
    strength = abs(r)
    if n >= MIN_SAMPLES_CERTAIN and strength >= CERTAIN_CORRELATION:
        confidence = Confidence.CERTAIN
    elif n >= MIN_SAMPLES_LIKELY and strength >= LIKELY_CORRELATION:
        confidence = Confidence.LIKELY
    else:
        confidence = Confidence.UNCERTAIN
    convention = positive if r > 0 else negative
    return SignResult(convention, confidence, r, n)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    scale_x = max((abs(x) for x in xs), default=0.0)
    scale_y = max((abs(y) for y in ys), default=0.0)
    if (
        sxx <= FLAT_EPSILON * max(scale_x, 1.0) ** 2
        or syy <= FLAT_EPSILON * max(scale_y, 1.0) ** 2
    ):
        return None
    r = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / math.sqrt(
        sxx * syy
    )
    return max(-1.0, min(1.0, r))


def _ts(t: Timestamp) -> float:
    return t.timestamp() if isinstance(t, datetime) else float(t)


def _nearest(times: list[float], values: list[float], t: float) -> float | None:
    if not times:
        return None
    i = bisect_left(times, t)
    best: tuple[float, float] | None = None
    for j in (i - 1, i):
        if 0 <= j < len(times):
            gap = abs(times[j] - t)
            if gap <= MAX_ALIGN_GAP_S and (best is None or gap < best[0]):
                best = (gap, values[j])
    return None if best is None else best[1]


def _pair(a: Sequence[Sample], b: Sequence[Sample]) -> list[tuple[float, float]]:
    return [pair for _, pair in _pair_with_time(a, b)]


def _combine(a: Sequence[Sample], b: Sequence[Sample], fn) -> list[Sample]:
    return [(t, fn(va, vb)) for t, (va, vb) in _pair_with_time(a, b)]


def _pair_with_time(
    a: Sequence[Sample], b: Sequence[Sample]
) -> list[tuple[float, tuple[float, float]]]:
    ob = sorted((_ts(t), v) for t, v in b)
    times = [t for t, _ in ob]
    values = [v for _, v in ob]
    out = []
    for t, v in sorted((_ts(t), v) for t, v in a):
        other = _nearest(times, values, t)
        if other is not None:
            out.append((t, (v, other)))
    return out
