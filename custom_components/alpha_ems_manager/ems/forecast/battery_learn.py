"""Pure battery model learner: standby loss, round trip and usable capacity.

Works on quarter samples. ``soc_kwh`` is the stored energy at the END of the
quarter. Every field of the result is ``None`` when its evidence minimum is not
met; the caller then keeps the configured value. No Home Assistant imports.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

STANDBY_W_RANGE = (0.0, 150.0)
#: Accepted *visible* battery round trip (``eta_b``, open interval). The visible
#: part never reaches 1.0 (cell and DC losses remain); the lower end leaves room
#: for lead-acid and AC-measured setups. A raw solution at or beyond either bound
#: is a measurement fault: confidence 0, reason ``at_bound``.
#: Source: public datasheets (LFP visible round trip 0.95-0.99, lead-acid
#: 0.78-0.88) and one field analysis that found about 0.98 on the battery side.
ROUND_TRIP_VISIBLE_RANGE = (0.70, 0.995)
#: Accepted *composed* AC round trip ``eta_i**2 * eta_b`` (open interval); only
#: this range decides acceptance of the composed value. The lower bound covers
#: lead-acid on a known hybrid; the upper bound sits just above
#: ``0.976**2 * 0.99 = 0.943`` (best public inverter datasheet, 97.6 % per
#: conversion, with a 0.99 battery). Outside: confidence 0, ``ac_out_of_range``.
ROUND_TRIP_AC_RANGE = (0.70, 0.95)
#: Reasons for a rejected learned value (``BatteryEstimate.rejected_reason``).
REJECTED_AT_BOUND = "at_bound"
REJECTED_AC_OUT_OF_RANGE = "ac_out_of_range"
# Why one 7-day window did not count (``window_reject_reasons`` keys).
WINDOW_REJECT_FEW_ACTIVE = "few_active_quarters"
WINDOW_REJECT_SMALL_SWING = "small_soc_swing"
WINDOW_REJECT_NO_SOLUTION = "no_solution"
WINDOW_REJECT_OUT_OF_BOUNDS = "out_of_bounds"
#: Without any inverter information (profile source ``default``) a visible value
#: below this is taken as measured on the AC side: ``eta_i`` is then 1.0.
AC_SIDE_VISIBLE_BELOW = 0.90
PROFILE_SOURCE_DEFAULT = "default"
#: Conservative generic inverter efficiency per conversion when none is given.
DEFAULT_INVERTER_EFFICIENCY = 0.95
# Loss accounting (every loss is counted exactly once):
#   eta_b    learned visible battery part, standby excluded (the raw solve);
#   eta_i    inverter efficiency per conversion, applied twice (charge, discharge);
#   standby  the separate -P_sb*dt term of the SoC equation, never folded in;
#   round_trip = eta_i**2 * eta_b   (AC to AC);  per direction eta_i*sqrt(eta_b)
#   == sqrt(round_trip), which is what the planner bridge builds.
# The inverter's own idle consumption stays in the learned house load (the
# residual), so nothing adds it again.
CAPACITY_FRAC_RANGE = (0.7, 1.05)
#: Provisional limits for learning a capacity when none is configured: the
#: relative spread (max - min over median) of the per-swing estimates, and the
#: share of the 0..100 % SoC range the used swings must cover.
CAPACITY_MAX_SPREAD_FRAC = 0.15
CAPACITY_MIN_COVERAGE_SOC_DELTA = 0.3
#: A swing shorter than this SoC fraction is too noisy to give a capacity.
_MIN_CAPACITY_SWING_FRAC = 0.1
# One-way (charge or discharge) AC<->stored efficiency bounds.
# One-way clamps: wide enough that sqrt of ``ROUND_TRIP_AC_RANGE`` (0.837 to
# 0.975) is never clamped.
CHARGE_EFF_RANGE = (0.83, 0.998)
DISCHARGE_EFF_RANGE = (0.83, 0.998)

MIN_IDLE_QUARTERS = 200
MIN_ACTIVE_QUARTERS = 500
MIN_SPAN_DAYS = 7
MIN_SWINGS = 5
SWING_MIN_FRACTION = 0.5

_MIN_SPAN = timedelta(days=MIN_SPAN_DAYS)
_FALLBACK_ROUND_TRIP = 0.9
# The charge/discharge split needs the SoC scale anchored on the configured
# capacity: the learned capacity must lie this close to it (relative).
_SPLIT_SCALE_TOLERANCE = 0.05
_MIN_SPLIT_KWH = 20.0
_SAT_FRACTION = 0.005
_SPLIT_CONFIDENCE_FACTOR = 0.5
_CONFIDENCE_SPAN_DAYS = 4 * MIN_SPAN_DAYS
_CONFIDENCE_EVIDENCE_FACTOR = 3

# Windowed round-trip estimate: each closed window is solved on its own, so one
# bad window is dropped instead of discarding the whole history.
# Length of one window.
WINDOW_DAYS = 7
# Fewer active (charging or discharging) quarters than this in a window is too
# little evidence (a full week of daily cycling has well above this).
MIN_WINDOW_ACTIVE_QUARTERS = 100
# A window whose stored energy (max - min of ``soc_kwh``) moves less than this
# is the least stable one and is dropped.
MIN_WINDOW_SWING_KWH = 2.0
# Only the newest windows count, so the estimate follows slow ageing.
MAX_WINDOWS = 8
# Fewer valid windows than this gives no round trip (None), never a guess.
MIN_VALID_WINDOWS = 4
# Spread (max - min of the valid windows) at which the spread part of the
# confidence reaches zero.
_WINDOW_SPREAD_LIMIT = 0.10


@dataclass(frozen=True)
class QuarterSample:
    start: datetime
    dt_h: float
    soc_kwh: float
    charge_ac_kwh: float
    discharge_ac_kwh: float
    idle: bool


@dataclass(frozen=True)
class BatteryEstimate:
    standby_w: float | None
    round_trip: float | None
    capacity_kwh: float | None
    charge_eff: float | None = None
    discharge_eff: float | None = None
    # 0..1 per learned field; only fields that have a value are present.
    confidence: Mapping[str, float] = field(default_factory=dict)
    # Unclamped round-trip solution, for diagnostics; may lie outside the range.
    round_trip_raw: float | None = None
    # Provenance of ``capacity_kwh`` when it was learned without a configured one.
    capacity_source: str | None = None
    capacity_confidence: str | None = None
    # Which day set fed this estimate (optional: absent in data stored earlier).
    days_used: int | None = None
    days_skipped: int | None = None
    mixed_meter_devices: bool | None = None
    source_match: str | None = None
    legacy_days_used: int | None = None
    # Loss accounting: round_trip = inverter_efficiency**2 * round_trip_visible.
    # Optional: absent in data stored earlier.
    round_trip_visible: float | None = None
    inverter_efficiency: float | None = None
    # Why the learned round trip is not used: None, ``at_bound`` (visible value
    # outside its range) or ``ac_out_of_range`` (composed value outside its range).
    # Optional: absent in data stored earlier.
    rejected_reason: str | None = None
    # Windowed estimate only (``estimate_windowed``): valid windows that fed the
    # median and windows skipped (too little evidence or outside the bounds).
    windows_valid: int | None = None
    windows_skipped: int | None = None
    # The last proven round trip, kept across rejected runs: ``{"value_pct",
    # "confidence", "day"}`` (ISO date). ``None`` until a result was trusted;
    # old stored sections have none.
    last_trusted: dict[str, Any] | None = None
    # How many windows were rejected per reason. Optional: absent in data
    # stored earlier.
    window_reject_reasons: Mapping[str, int] | None = None
    # Where the inverter factor came from when learned from AC-side counters
    # (``counters``); ``None`` otherwise. Optional: absent in data stored earlier.
    inverter_source: str | None = None


def _clamp(value: float, bounds: tuple[float, float]) -> float:
    return min(max(value, bounds[0]), bounds[1])


def _finite(*values: float) -> bool:
    try:
        return all(math.isfinite(v) for v in values)
    except TypeError:
        return False


def _clean(samples: Iterable[QuarterSample]) -> list[QuarterSample]:
    """Drop non-finite, dt_h <= 0 and non-monotonic samples (never raises)."""
    out: list[QuarterSample] = []
    for s in samples:
        try:
            if not _finite(s.dt_h, s.soc_kwh, s.charge_ac_kwh, s.discharge_ac_kwh):
                continue
            if s.dt_h <= 0 or s.charge_ac_kwh < 0 or s.discharge_ac_kwh < 0:
                continue
            if out and not s.start > out[-1].start:
                continue
        except (AttributeError, TypeError):
            continue
        out.append(s)
    return out


def _segments(samples: Sequence[QuarterSample]) -> list[list[QuarterSample]]:
    """Split into runs of gapless consecutive quarters."""
    segs: list[list[QuarterSample]] = []
    for s in samples:
        if segs:
            prev = segs[-1][-1]
            if abs((s.start - prev.start).total_seconds() / 3600.0 - s.dt_h) < 1e-9:
                segs[-1].append(s)
                continue
        segs.append([s])
    return segs


def _span(used: list[QuarterSample]) -> timedelta:
    if not used:
        return timedelta(0)
    return used[-1].start + timedelta(hours=used[-1].dt_h) - used[0].start


def _standby(segs: list[list[QuarterSample]]) -> float | None:
    rates: list[float] = []
    used: set[datetime] = set()
    for seg in segs:
        for prev, cur in pairwise(seg):
            if not (prev.idle and cur.idle):
                continue
            used.add(prev.start)
            used.add(cur.start)
            drop = prev.soc_kwh - cur.soc_kwh
            if drop >= 0:
                rates.append(drop / cur.dt_h * 1000.0)
    if len(used) < MIN_IDLE_QUARTERS or not rates:
        return None
    idle = sorted(
        (s for seg in segs for s in seg if s.start in used), key=lambda s: s.start
    )
    if _span(idle) < _MIN_SPAN:
        return None
    return statistics.median(rates)


def _round_trip_raw(
    segs: list[list[QuarterSample]],
    standby_w: float | None,
    scale: float,
    min_active: int = MIN_ACTIVE_QUARTERS,
    min_span: timedelta = _MIN_SPAN,
) -> float | None:
    """The unclamped round-trip solution (None when the evidence is thin)."""
    active = [s for seg in segs for s in seg if not s.idle]
    if len(active) < min_active or _span(active) < min_span:
        return None
    charge = discharge = delta = 0.0
    loss_kw = (standby_w or 0.0) / 1000.0
    for seg in segs:
        for s in seg[1:]:
            charge += s.charge_ac_kwh
            discharge += s.discharge_ac_kwh
            delta += s.dt_h * loss_kw
        delta += (seg[-1].soc_kwh - seg[0].soc_kwh) * scale
    if charge <= 0 or discharge <= 0:
        return None
    # charge*s - discharge/s = delta (stored energy gained, standby added back),
    # with s = sqrt(round trip): solve s^2*charge - s*delta - discharge = 0.
    s = (delta + math.sqrt(delta * delta + 4.0 * charge * discharge)) / (2.0 * charge)
    return s * s


def _round_trip(
    segs: list[list[QuarterSample]], standby_w: float | None, scale: float
) -> float | None:
    raw = _round_trip_raw(segs, standby_w, scale)
    return None if raw is None else _clamp(raw, ROUND_TRIP_VISIBLE_RANGE)


def _capacity(
    segs: list[list[QuarterSample]],
    configured: float,
    round_trip: float | None,
    standby_w: float | None,
) -> float | None:
    s_eff = math.sqrt(round_trip if round_trip else _FALLBACK_ROUND_TRIP)
    loss_kw = (standby_w or 0.0) / 1000.0
    estimates: list[float] = []

    def close(
        direction: int, start_soc: float, last: QuarterSample, flow: float, hours: float
    ):
        if direction == 0:
            return
        swing = (last.soc_kwh - start_soc) * direction
        if swing / configured < SWING_MIN_FRACTION:
            return
        loss = loss_kw * hours
        moved = flow * s_eff - loss if direction > 0 else flow / s_eff + loss
        if moved > 0:
            estimates.append(configured * moved / swing)

    for seg in segs:
        direction, start_soc, flow, hours = 0, seg[0].soc_kwh, 0.0, 0.0
        for prev, s in pairwise(seg):
            d = 1 if s.charge_ac_kwh > 0 else -1 if s.discharge_ac_kwh > 0 else 0
            if d and direction and d != direction:
                close(direction, start_soc, prev, flow, hours)
                direction, start_soc, flow, hours = 0, prev.soc_kwh, 0.0, 0.0
            if d:
                if not direction:
                    direction, start_soc = d, prev.soc_kwh
                flow += s.charge_ac_kwh if d > 0 else s.discharge_ac_kwh
            if direction:
                hours += s.dt_h
        close(direction, start_soc, seg[-1], flow, hours)
    if len(estimates) < MIN_SWINGS:
        return None
    return _clamp(
        statistics.median(estimates),
        (CAPACITY_FRAC_RANGE[0] * configured, CAPACITY_FRAC_RANGE[1] * configured),
    )


@dataclass(frozen=True)
class CapacityLearn:
    capacity_kwh: float
    spread_frac: float
    coverage_soc_delta: float
    swings: int


def learn_capacity(samples: Iterable[QuarterSample]) -> CapacityLearn | None:
    """Capacity from counter energy over SoC change, with no configured value.

    ``soc_kwh`` of the samples must be the SoC as a fraction (0..1). A value is
    returned only when at least ``MIN_SWINGS`` one-direction swings agree within
    ``CAPACITY_MAX_SPREAD_FRAC`` and together cover at least
    ``CAPACITY_MIN_COVERAGE_SOC_DELTA`` of the SoC range; else ``None``.
    """
    segs = _segments(_clean(samples))
    s_eff = math.sqrt(_FALLBACK_ROUND_TRIP)
    estimates: list[float] = []
    lo = hi = None

    def close(direction: int, start: float, last: float, flow: float) -> None:
        nonlocal lo, hi
        swing = (last - start) * direction
        if direction == 0 or swing < _MIN_CAPACITY_SWING_FRAC:
            return
        moved = flow * s_eff if direction > 0 else flow / s_eff
        if moved <= 0:
            return
        estimates.append(moved / swing)
        low, high = min(start, last), max(start, last)
        lo = low if lo is None else min(lo, low)
        hi = high if hi is None else max(hi, high)

    for seg in segs:
        direction, start, flow = 0, seg[0].soc_kwh, 0.0
        for prev, s in pairwise(seg):
            d = 1 if s.charge_ac_kwh > 0 else -1 if s.discharge_ac_kwh > 0 else 0
            if d and direction and d != direction:
                close(direction, start, prev.soc_kwh, flow)
                direction, start, flow = 0, prev.soc_kwh, 0.0
            if d:
                if not direction:
                    direction, start = d, prev.soc_kwh
                flow += s.charge_ac_kwh if d > 0 else s.discharge_ac_kwh
        close(direction, start, seg[-1].soc_kwh, flow)
    if len(estimates) < MIN_SWINGS or lo is None or hi is None:
        return None
    median = statistics.median(estimates)
    if median <= 0:
        return None
    spread = (max(estimates) - min(estimates)) / median
    coverage = hi - lo
    if spread > CAPACITY_MAX_SPREAD_FRAC or coverage < CAPACITY_MIN_COVERAGE_SOC_DELTA:
        return None
    return CapacityLearn(
        round(median, 3), round(spread, 4), round(coverage, 4), len(estimates)
    )


def _split_eff(
    segs: list[list[QuarterSample]], standby_w: float | None, configured: float
):
    """Return (charge_eff, discharge_eff) or None when not identifiable."""
    loss_kw = (standby_w or 0.0) / 1000.0
    ch_in = ch_stored = dis_out = dis_drawn = 0.0
    for seg in segs:
        for prev, s in pairwise(seg):
            if not (
                _SAT_FRACTION * configured
                < min(prev.soc_kwh, s.soc_kwh)
                <= max(prev.soc_kwh, s.soc_kwh)
                < (1.0 - _SAT_FRACTION) * configured
            ):
                continue  # at a SoC limit the stored change is clipped
            delta = s.soc_kwh - prev.soc_kwh
            if s.charge_ac_kwh > 0 and s.discharge_ac_kwh == 0:
                ch_in += s.charge_ac_kwh
                ch_stored += delta + loss_kw * s.dt_h
            elif s.discharge_ac_kwh > 0 and s.charge_ac_kwh == 0:
                dis_out += s.discharge_ac_kwh
                dis_drawn += -delta - loss_kw * s.dt_h
    if min(ch_in, dis_out) < _MIN_SPLIT_KWH or ch_stored <= 0 or dis_drawn <= 0:
        return None
    return ch_stored / ch_in, dis_out / dis_drawn


def _confidence(count: int, minimum: int, spans: timedelta) -> float:
    """Grows with sample count (to 3x the minimum) and span (to 4x the minimum)."""
    n_part = min(1.0, count / (_CONFIDENCE_EVIDENCE_FACTOR * minimum))
    s_part = min(1.0, spans / timedelta(days=_CONFIDENCE_SPAN_DAYS))
    return round(max(0.0, min(1.0, n_part * s_part)), 4)


def estimate(
    samples: Iterable[QuarterSample],
    configured_capacity_kwh: float,
    inverter_efficiency: float | None = None,
    inverter_profile_source: str = PROFILE_SOURCE_DEFAULT,
) -> BatteryEstimate:
    """Learn the battery model; a field is None when its evidence is too thin.

    ``soc_kwh`` is a fraction of the configured capacity, so energies derived
    from SoC differences are scaled by capacity / configured (``scale``). The
    three estimates depend on each other through that scale, so refine it a
    few times starting from 1.

    ``inverter_efficiency`` (``eta_i``, per conversion) defaults to
    ``DEFAULT_INVERTER_EFFICIENCY``; 1.0 is allowed for AC-side learned flows.
    ``inverter_profile_source`` is where ``eta_i`` came from: only ``default``
    (nothing known about the inverter) lets a visible value below
    ``AC_SIDE_VISIBLE_BELOW`` be reclassified as AC-side measured (``eta_i`` 1.0).
    """
    eta_i = (
        DEFAULT_INVERTER_EFFICIENCY
        if inverter_efficiency is None or not _finite(inverter_efficiency)
        else _clamp(inverter_efficiency, (0.5, 1.0))
    )
    segs = _segments(_clean(samples))
    raw_standby = _standby(segs)
    usable = _finite(configured_capacity_kwh) and configured_capacity_kwh > 0
    scale = 1.0
    standby: float | None = None
    visible: float | None = None
    round_trip_raw: float | None = None
    capacity: float | None = None
    for _ in range(3):
        standby = (
            None
            if raw_standby is None
            else _clamp(raw_standby * scale, STANDBY_W_RANGE)
        )
        round_trip_raw = _round_trip_raw(segs, standby, scale)
        visible = (
            None
            if round_trip_raw is None
            else _clamp(round_trip_raw, ROUND_TRIP_VISIBLE_RANGE)
        )
        if not usable:
            break
        capacity = _capacity(segs, configured_capacity_kwh, visible, standby)
        if capacity is None:
            break
        scale = capacity / configured_capacity_kwh
    at_bound = (
        round_trip_raw is not None
        and not ROUND_TRIP_VISIBLE_RANGE[0]
        < round_trip_raw
        < ROUND_TRIP_VISIBLE_RANGE[1]
    )
    if (
        inverter_profile_source == PROFILE_SOURCE_DEFAULT
        and visible is not None
        and not at_bound
        and visible < AC_SIDE_VISIBLE_BELOW
    ):
        eta_i = 1.0
    round_trip = None if visible is None else eta_i * eta_i * visible
    rejected_reason = (
        REJECTED_AT_BOUND
        if at_bound
        else REJECTED_AC_OUT_OF_RANGE
        if round_trip is not None
        and not ROUND_TRIP_AC_RANGE[0] < round_trip < ROUND_TRIP_AC_RANGE[1]
        else None
    )
    charge_eff = discharge_eff = None
    confidence: dict[str, float] = {}
    clean = [s for seg in segs for s in seg]
    idle = [s for s in clean if s.idle]
    active = [s for s in clean if not s.idle]
    if standby is not None:
        confidence["standby_w"] = _confidence(len(idle), MIN_IDLE_QUARTERS, _span(idle))
    if round_trip is not None:
        base = _confidence(len(active), MIN_ACTIVE_QUARTERS, _span(active))
        # A rejected solution is implausible, not a measurement.
        rejected = rejected_reason is not None
        confidence["round_trip"] = 0.0 if rejected else base
        root = math.sqrt(round_trip)
        split = None
        anchored = (
            capacity is not None
            and usable
            and abs(capacity / configured_capacity_kwh - 1.0) <= _SPLIT_SCALE_TOLERANCE
        )
        if anchored:
            split = _split_eff(segs, standby, configured_capacity_kwh)
        if split is not None and _finite(*split):
            charge_eff = _clamp(split[0] * eta_i, CHARGE_EFF_RANGE)
            discharge_eff = _clamp(split[1] * eta_i, DISCHARGE_EFF_RANGE)
            # An anchored split stays trusted at a visible bound, not outside
            # the AC range.
            conf = 0.0 if rejected_reason == REJECTED_AC_OUT_OF_RANGE else base
        else:
            charge_eff = _clamp(root, CHARGE_EFF_RANGE)
            discharge_eff = _clamp(root, DISCHARGE_EFF_RANGE)
            conf = 0.0 if rejected else base * _SPLIT_CONFIDENCE_FACTOR
        confidence["charge_eff"] = confidence["discharge_eff"] = round(conf, 4)
    if capacity is not None:
        confidence["capacity_kwh"] = _confidence(
            len(active), MIN_ACTIVE_QUARTERS, _span(clean)
        )
    return BatteryEstimate(
        standby,
        round_trip,
        capacity,
        charge_eff,
        discharge_eff,
        confidence,
        round_trip_raw,
        round_trip_visible=visible,
        inverter_efficiency=None if visible is None else eta_i,
        rejected_reason=rejected_reason,
    )


def _window_raw(window: list[QuarterSample]) -> float | None:
    """Unclamped visible round trip of one window; None when evidence is thin."""
    return _window_raw_checked(window)[0]


def _window_raw_checked(
    window: list[QuarterSample],
) -> tuple[float | None, str | None]:
    """The window's raw visible round trip, or None with the reason it has none."""
    active = sum(1 for s in window if not s.idle)
    if active < MIN_WINDOW_ACTIVE_QUARTERS:
        return None, WINDOW_REJECT_FEW_ACTIVE
    socs = [s.soc_kwh for s in window]
    if max(socs) - min(socs) < MIN_WINDOW_SWING_KWH:
        return None, WINDOW_REJECT_SMALL_SWING
    segs = _segments(window)
    standby = _standby(segs)
    if standby is not None:
        standby = _clamp(standby, STANDBY_W_RANGE)
    raw = _round_trip_raw(segs, standby, 1.0, MIN_WINDOW_ACTIVE_QUARTERS, timedelta(0))
    return raw, None if raw is not None else WINDOW_REJECT_NO_SOLUTION


def estimate_windowed(
    samples: Iterable[QuarterSample],
    capacity_kwh: float,
    inverter_efficiency: float | None = None,
) -> BatteryEstimate:
    """Round trip as the median over the newest closed windows of ``WINDOW_DAYS``.

    Windows end at the last sample, so the newest one is complete. Only the
    newest ``MAX_WINDOWS`` are looked at. A window with too little evidence
    (``MIN_WINDOW_ACTIVE_QUARTERS``, ``MIN_WINDOW_SWING_KWH``) or a visible
    solution outside ``ROUND_TRIP_VISIBLE_RANGE`` is skipped and counted in
    ``windows_skipped``. With fewer than ``MIN_VALID_WINDOWS`` valid windows the
    round trip is None. ``capacity_kwh`` (the configured capacity, which scales
    ``soc_kwh``) must be positive; it is not re-learned here. Pure; not wired in.
    """
    eta_i = (
        DEFAULT_INVERTER_EFFICIENCY
        if inverter_efficiency is None or not _finite(inverter_efficiency)
        else _clamp(inverter_efficiency, (0.5, 1.0))
    )
    clean = _clean(samples)
    if not clean or not (_finite(capacity_kwh) and capacity_kwh > 0):
        return BatteryEstimate(None, None, None)
    width = timedelta(days=WINDOW_DAYS)
    end = clean[-1].start + timedelta(hours=clean[-1].dt_h)
    first = clean[0].start
    values: list[float] = []
    skipped = 0
    reasons: dict[str, int] = {}
    for k in range(MAX_WINDOWS):
        hi = end - k * width
        lo = hi - width
        if lo < first:
            break
        raw, reason = _window_raw_checked([s for s in clean if lo <= s.start < hi])
        if raw is not None and not (
            ROUND_TRIP_VISIBLE_RANGE[0] < raw < ROUND_TRIP_VISIBLE_RANGE[1]
        ):
            reason = WINDOW_REJECT_OUT_OF_BOUNDS
        if raw is not None and reason is None:
            values.append(raw)
        else:
            skipped += 1
            key = reason or WINDOW_REJECT_NO_SOLUTION
            reasons[key] = reasons.get(key, 0) + 1
    if len(values) < MIN_VALID_WINDOWS:
        return BatteryEstimate(
            None,
            None,
            None,
            windows_skipped=skipped,
            windows_valid=len(values),
            window_reject_reasons=reasons,
        )
    visible = statistics.median(values)
    round_trip = eta_i * eta_i * visible
    rejected = (
        REJECTED_AC_OUT_OF_RANGE
        if not ROUND_TRIP_AC_RANGE[0] < round_trip < ROUND_TRIP_AC_RANGE[1]
        else None
    )
    spread = max(values) - min(values)
    conf = min(1.0, len(values) / MAX_WINDOWS) * max(
        0.0, 1.0 - spread / _WINDOW_SPREAD_LIMIT
    )
    conf = 0.0 if rejected else round(conf, 4)
    return BatteryEstimate(
        None,
        round_trip,
        None,
        confidence={"round_trip": conf},
        round_trip_raw=visible,
        round_trip_visible=visible,
        inverter_efficiency=eta_i,
        rejected_reason=rejected,
        windows_skipped=skipped,
        windows_valid=len(values),
        window_reject_reasons=reasons,
    )


def merge_windowed(full: BatteryEstimate, windowed: BatteryEstimate) -> BatteryEstimate:
    """``full`` with only its round-trip fields taken from ``windowed``.

    Standby, capacity and their confidences stay those of ``full``. A windowed
    result without a round trip clears the round-trip fields (confidence 0); the
    whole-history value is never used as a fallback. The charge/discharge split
    is derived from the windowed round trip, with the unanchored confidence.
    """
    conf = {
        k: v
        for k, v in full.confidence.items()
        if k not in ("round_trip", "charge_eff", "discharge_eff")
    }
    round_trip = windowed.round_trip
    charge_eff = discharge_eff = None
    rt_conf = 0.0
    if round_trip is not None:
        rt_conf = float(windowed.confidence.get("round_trip", 0.0))
        root = math.sqrt(round_trip)
        charge_eff = _clamp(root, CHARGE_EFF_RANGE)
        discharge_eff = _clamp(root, DISCHARGE_EFF_RANGE)
        split_conf = round(rt_conf * _SPLIT_CONFIDENCE_FACTOR, 4)
        conf["charge_eff"] = conf["discharge_eff"] = split_conf
    conf["round_trip"] = rt_conf
    return replace(
        full,
        round_trip=round_trip,
        round_trip_raw=windowed.round_trip_raw,
        round_trip_visible=windowed.round_trip_visible,
        inverter_efficiency=windowed.inverter_efficiency,
        rejected_reason=windowed.rejected_reason,
        charge_eff=charge_eff,
        discharge_eff=discharge_eff,
        confidence=conf,
        windows_skipped=windowed.windows_skipped,
        windows_valid=windowed.windows_valid,
        window_reject_reasons=windowed.window_reject_reasons,
    )
