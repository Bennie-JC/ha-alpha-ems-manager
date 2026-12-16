"""Tests for the pure learned battery model (synthetic numbers only)."""

from __future__ import annotations

import ast
import dataclasses
import math
import random
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import battery_learn as bl
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    CAPACITY_FRAC_RANGE,
    ROUND_TRIP_AC_RANGE,
    STANDBY_W_RANGE,
    BatteryEstimate,
    QuarterSample,
    estimate,
)

T0 = datetime(2030, 1, 1)
CONFIGURED = 10.0


def simulate(
    days: int = 30,
    rt: float = 0.88,
    standby_w: float = 40.0,
    cap_frac: float = 0.9,
    charge_ac: float = 0.8,
    discharge_ac: float = 0.62,
    noise: float = 0.0005,
    seed: int = 1,
    ec: float | None = None,
    ed: float | None = None,
) -> list[QuarterSample]:
    """Daily pattern: 30 idle, 10 charge, 30 idle, 10 discharge, 16 idle."""
    rng = random.Random(seed)
    cap = cap_frac * CONFIGURED
    s = math.sqrt(rt)
    ec = s if ec is None else ec
    ed = s if ed is None else ed
    soc = 0.5 * cap
    out = []
    for q in range(days * 96):
        k = q % 96
        ch = charge_ac if 30 <= k < 40 else 0.0
        dis = discharge_ac if 70 <= k < 80 else 0.0
        soc += ch * ec - dis / ed - standby_w / 1000 * 0.25
        soc = min(max(soc, 0.0), cap)
        reported = soc / cap * CONFIGURED + rng.gauss(0.0, noise)
        out.append(
            QuarterSample(
                T0 + timedelta(minutes=15 * q),
                0.25,
                reported,
                ch,
                dis,
                ch == 0 and dis == 0,
            )
        )
    return out


def test_recovers_known_model_within_five_percent():
    # An AC-side profile: the simulated 0.88 is the whole round trip.
    est = estimate(simulate(), CONFIGURED, inverter_efficiency=1.0)
    assert est.standby_w == pytest.approx(40.0, rel=0.05)
    assert est.round_trip == pytest.approx(0.88, rel=0.05)
    assert est.capacity_kwh == pytest.approx(9.0, rel=0.05)


def test_input_is_not_mutated_and_result_is_frozen():
    samples = simulate(days=8)
    before = list(samples)
    est = estimate(samples, CONFIGURED)
    assert samples == before
    with pytest.raises(AttributeError):
        est.standby_w = 1.0  # type: ignore[misc]


def test_range_constants_are_exported():
    assert STANDBY_W_RANGE == (0.0, 150.0)
    assert ROUND_TRIP_AC_RANGE == (0.70, 0.95)
    assert bl.CHARGE_EFF_RANGE == bl.DISCHARGE_EFF_RANGE == (0.83, 0.998)
    assert not hasattr(bl, "ROUND_TRIP_RANGE")
    assert bl.ROUND_TRIP_VISIBLE_RANGE == (0.70, 0.995)
    assert CAPACITY_FRAC_RANGE == (0.7, 1.05)


def test_thin_input_gives_all_none():
    assert estimate([], CONFIGURED) == BatteryEstimate(None, None, None)


def _active_prefix(samples, n):
    count = 0
    for i, s in enumerate(samples):
        count += not s.idle
        if count == n:
            return samples[: i + 1]
    raise AssertionError


def test_active_quarter_minimum():
    samples = simulate()
    below = estimate(_active_prefix(samples, bl.MIN_ACTIVE_QUARTERS - 1), CONFIGURED)
    at = estimate(_active_prefix(samples, bl.MIN_ACTIVE_QUARTERS), CONFIGURED)
    assert bl.MIN_ACTIVE_QUARTERS == 500
    assert below.round_trip is None
    assert below.standby_w is not None
    assert below.capacity_kwh is not None
    assert at.round_trip is not None


def _keep_idle(samples, n, days):
    """Keep n idle quarters (half at the start, half at the end of the window)."""
    window = samples[: days * 96]
    idle_idx = [i for i, s in enumerate(window) if s.idle]
    keep = set(idle_idx[: n // 2]) | set(idle_idx[-(n - n // 2) :])
    return [
        s if (i in keep or not s.idle) else replace(s, idle=False)
        for i, s in enumerate(window)
    ]


def test_idle_quarter_minimum():
    samples = simulate()
    at = estimate(_keep_idle(samples, 200, 7), CONFIGURED)
    below = estimate(_keep_idle(samples, 199, 7), CONFIGURED)
    assert at.standby_w == pytest.approx(40.0, rel=0.05)
    assert below.standby_w is None


def test_span_minimum_for_standby_and_round_trip():
    samples = simulate()
    assert estimate(_keep_idle(samples, 200, 6), CONFIGURED).standby_w is None
    short = samples[: 6 * 96]
    assert estimate(short, CONFIGURED).round_trip is None
    assert estimate(short, CONFIGURED).standby_w is None
    week = estimate(samples[: 7 * 96], CONFIGURED)
    assert week.standby_w is not None
    # 7 days hold only 140 active quarters: round trip needs the count as well
    assert week.round_trip is None


def test_swing_minimum():
    # a swing is a >= 50 point charge or discharge run; 4 days give 4 of each
    samples = simulate(days=30)

    def swings(days):
        return estimate(samples[: days * 96], CONFIGURED).capacity_kwh

    assert bl.MIN_SWINGS == 5
    assert swings(2) is None  # 2 charge + 2 discharge swings
    assert swings(3) is not None  # 6 swings (clamped or not, it is estimated)
    only_charge = [replace(s, discharge_ac_kwh=0.0) for s in samples[: 3 * 96]]
    assert estimate(only_charge, CONFIGURED).capacity_kwh is None


@pytest.mark.parametrize(
    ("kwargs", "field", "bound"),
    [
        ({"standby_w": 400.0}, "standby_w", STANDBY_W_RANGE[1]),
        (
            {"rt": 1.3, "discharge_ac": 0.7},
            "round_trip_visible",
            bl.ROUND_TRIP_VISIBLE_RANGE[1],
        ),
        (
            {"cap_frac": 0.4, "charge_ac": 0.35, "discharge_ac": 0.28},
            "capacity_kwh",
            CAPACITY_FRAC_RANGE[0] * CONFIGURED,
        ),
        ({"cap_frac": 1.4}, "capacity_kwh", CAPACITY_FRAC_RANGE[1] * CONFIGURED),
    ],
)
def test_out_of_range_truth_is_clamped(kwargs, field, bound):
    est = estimate(simulate(**kwargs), CONFIGURED, inverter_efficiency=1.0)
    assert getattr(est, field) == pytest.approx(bound)


def test_dropped_quarter_is_not_a_consecutive_pair():
    # 400 flat idle quarters; one quarter is dropped after the 200th, where the
    # SoC jumps by 5 kWh. Pairing across the gap would show up as a huge loss.
    samples = []
    for i in range(400):
        soc = 8.0 if i < 200 else 3.0
        start = T0 + timedelta(minutes=15 * (i + (1 if i >= 200 else 0)))
        samples.append(QuarterSample(start, 0.25, soc, 0.0, 0.0, True))
    segs = bl._segments(bl._clean(samples))
    assert [len(seg) for seg in segs] == [200, 200]
    # make the span long enough by stretching every quarter by the same factor
    stretched = [
        replace(s, start=T0 + (s.start - T0) * 40, dt_h=0.25 * 40) for s in samples
    ]
    est = bl._standby(bl._segments(bl._clean(stretched)))
    assert est == 0.0


def test_gap_does_not_bias_standby_estimate():
    samples = simulate(days=8)
    # drop a whole charge quarter's neighbour region: remove one idle quarter
    gapped = samples[:50] + samples[51:]
    est = estimate(gapped, CONFIGURED)
    assert est.standby_w == pytest.approx(40.0, rel=0.05)


def test_bad_samples_are_skipped_without_raising():
    samples = simulate(days=8)
    clean = estimate(samples, CONFIGURED)
    bad = [
        replace(samples[10], soc_kwh=float("nan")),
        replace(samples[11], dt_h=0.0),
        replace(samples[12], dt_h=-0.25),
        replace(samples[13], charge_ac_kwh=float("inf")),
        replace(samples[5]),  # out of order (earlier than its predecessor)
    ]
    mixed = samples[:20] + bad + samples[20:]
    assert estimate(mixed, CONFIGURED) == clean


@pytest.mark.parametrize("configured", [0.0, -1.0, float("nan")])
def test_invalid_configured_capacity_gives_no_capacity(configured):
    assert estimate(simulate(days=8), configured).capacity_kwh is None


def test_module_imports_nothing_from_homeassistant():
    tree = ast.parse(Path(bl.__file__).read_text())
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(("." * node.level) + (node.module or ""))
    assert names
    assert not [n for n in names if n.split(".")[0] == "homeassistant"]


def test_split_efficiencies_recovered_within_one_percent():
    est = estimate(
        simulate(cap_frac=1.0, ec=0.95, ed=0.88 / 0.95),
        CONFIGURED,
        inverter_efficiency=1.0,
    )
    assert est.charge_eff == pytest.approx(0.95, abs=0.01)
    assert est.discharge_eff == pytest.approx(0.88 / 0.95, abs=0.01)
    assert est.round_trip == pytest.approx(0.88, abs=0.01)
    for key in ("standby_w", "round_trip", "capacity_kwh", "charge_eff"):
        assert 0.0 < est.confidence[key] <= 1.0


def test_unidentifiable_split_falls_back_to_sqrt_with_lower_confidence():
    split = estimate(simulate(cap_frac=1.0), CONFIGURED)
    off = estimate(simulate(cap_frac=0.8), CONFIGURED)  # scale not anchored
    assert off.charge_eff == pytest.approx(math.sqrt(off.round_trip))
    assert off.discharge_eff == pytest.approx(math.sqrt(off.round_trip))
    assert off.confidence["charge_eff"] == pytest.approx(
        0.5 * off.confidence["round_trip"]
    )
    assert split.confidence["charge_eff"] == split.confidence["round_trip"]


def test_new_fields_none_below_evidence_minimum():
    samples = simulate(cap_frac=1.0, ec=0.95, ed=0.92)
    below = estimate(_active_prefix(samples, bl.MIN_ACTIVE_QUARTERS - 1), CONFIGURED)
    assert below.charge_eff is None and below.discharge_eff is None
    assert "round_trip" not in below.confidence
    assert "charge_eff" not in below.confidence
    idle_only = [
        replace(s, charge_ac_kwh=0.0, discharge_ac_kwh=0.0, idle=True) for s in samples
    ]
    est = estimate(idle_only, CONFIGURED)
    assert est.charge_eff is None and est.discharge_eff is None
    assert estimate([], CONFIGURED).confidence == {}


def test_outputs_within_bounds_and_confidence_in_unit_range():
    est = estimate(simulate(cap_frac=1.0, ec=0.999, ed=0.80), CONFIGURED)
    assert bl.CHARGE_EFF_RANGE[0] <= est.charge_eff <= bl.CHARGE_EFF_RANGE[1]
    assert bl.DISCHARGE_EFF_RANGE[0] <= est.discharge_eff <= bl.DISCHARGE_EFF_RANGE[1]
    assert all(0.0 <= v <= 1.0 for v in est.confidence.values())


def test_nan_inf_input_gives_none_new_fields():
    samples = [
        replace(s, soc_kwh=float("nan"), charge_ac_kwh=float("inf"))
        for s in simulate(cap_frac=1.0)
    ]
    est = estimate(samples, CONFIGURED)
    assert est == BatteryEstimate(None, None, None)


def test_old_stored_dict_loads_with_defaults():
    old = {"standby_w": 40.0, "round_trip": 0.88, "capacity_kwh": 9.0}
    est = BatteryEstimate(**old)
    assert est.charge_eff is None and est.confidence == {}
    new = dataclasses.asdict(estimate(simulate(cap_frac=1.0), CONFIGURED))
    assert BatteryEstimate(**new).confidence == new["confidence"]


def test_round_trip_above_visible_bound_is_not_learned():
    est = estimate(
        simulate(rt=1.3, discharge_ac=0.7), CONFIGURED, inverter_efficiency=1.0
    )
    assert est.confidence["round_trip"] == 0.0
    assert est.round_trip_raw > bl.ROUND_TRIP_VISIBLE_RANGE[1]
    assert est.round_trip_visible == pytest.approx(bl.ROUND_TRIP_VISIBLE_RANGE[1])
    assert est.rejected_reason == bl.REJECTED_AT_BOUND


def test_round_trip_below_visible_bound_is_not_learned(monkeypatch):
    # The simulator cannot reach a raw value this low (SoC clipping), so pin it.
    monkeypatch.setattr(bl, "_round_trip_raw", lambda *_: 0.5)
    est = estimate(simulate(), CONFIGURED, inverter_efficiency=1.0)
    assert est.confidence["round_trip"] == 0.0
    assert est.round_trip_visible == pytest.approx(bl.ROUND_TRIP_VISIBLE_RANGE[0])
    assert est.rejected_reason == bl.REJECTED_AT_BOUND


def _visible_for(ac: float, eta_i: float) -> float:
    """The visible value that composes to exactly ``ac`` with ``eta_i`` twice."""
    v = ac / (eta_i * eta_i)
    while eta_i * eta_i * v > ac:
        v = math.nextafter(v, 0.0)
    while eta_i * eta_i * v < ac:
        v = math.nextafter(v, 2.0)
    return v


def _estimate_with_visible(monkeypatch, visible, eta_i, source):
    monkeypatch.setattr(bl, "_round_trip_raw", lambda *_: visible)
    return estimate(simulate(), CONFIGURED, eta_i, inverter_profile_source=source)


@pytest.mark.parametrize(
    ("ac", "eta_i", "accepted"),
    [
        (0.70, 0.9, False),
        (0.7001, 0.9, True),
        (0.9499, 0.98, True),
        (0.95, 0.98, False),
    ],
)
def test_composed_ac_range_is_an_open_interval(monkeypatch, ac, eta_i, accepted):
    visible = _visible_for(ac, eta_i)
    est = _estimate_with_visible(monkeypatch, visible, eta_i, "registry")
    assert est.round_trip == ac
    if accepted:
        assert est.rejected_reason is None
        assert est.confidence["round_trip"] > 0.0
        assert est.confidence["charge_eff"] > 0.0
        # The one-way split is never clamped for an accepted AC value.
        assert est.charge_eff == pytest.approx(math.sqrt(ac))
        assert est.discharge_eff == pytest.approx(math.sqrt(ac))
    else:
        assert est.rejected_reason == bl.REJECTED_AC_OUT_OF_RANGE
        assert est.confidence["round_trip"] == 0.0
        assert est.confidence["charge_eff"] == est.confidence["discharge_eff"] == 0.0


def test_one_way_clamp_never_cuts_an_accepted_ac_value():
    for ac in (0.7001, 0.9499):
        root = math.sqrt(ac)
        assert bl.CHARGE_EFF_RANGE[0] < root < bl.CHARGE_EFF_RANGE[1]
        assert bl.DISCHARGE_EFF_RANGE[0] < root < bl.DISCHARGE_EFF_RANGE[1]


@pytest.mark.parametrize("visible", [0.995, 0.69])
def test_visible_outside_its_range_is_at_bound(monkeypatch, visible):
    est = _estimate_with_visible(monkeypatch, visible, 0.968, "registry")
    assert est.rejected_reason == bl.REJECTED_AT_BOUND
    assert est.confidence["round_trip"] == 0.0


def test_low_visible_is_reclassified_only_for_the_default_source(monkeypatch):
    est = _estimate_with_visible(monkeypatch, 0.8999, 0.95, "default")
    assert est.inverter_efficiency == 1.0
    assert est.round_trip == pytest.approx(0.8999)
    assert est.rejected_reason is None and est.confidence["round_trip"] > 0.0
    # Known inverter: the real eta_i is used even below 0.90.
    est = _estimate_with_visible(monkeypatch, 0.8999, 0.968, "voltage_class")
    assert est.inverter_efficiency == 0.968
    assert est.round_trip == pytest.approx(0.968**2 * 0.8999)
    assert est.round_trip == pytest.approx(0.843, abs=0.001)
    assert est.rejected_reason is None and est.confidence["round_trip"] > 0.0
    # At 0.90 and above nothing is reclassified, also for the default source.
    est = _estimate_with_visible(monkeypatch, 0.90, 0.95, "default")
    assert est.inverter_efficiency == 0.95


def test_visible_below_its_range_is_not_reclassified_to_hide_the_fault(monkeypatch):
    est = _estimate_with_visible(monkeypatch, 0.69, 0.95, "default")
    assert est.rejected_reason == bl.REJECTED_AT_BOUND  # not reclassified, not hidden
    assert est.inverter_efficiency == 0.95


def test_estimate_without_the_reason_field_loads_with_none():
    est = BatteryEstimate(
        **{"standby_w": 40.0, "round_trip": 0.88, "capacity_kwh": 9.0}
    )
    assert est.rejected_reason is None


def test_bound_without_split_zeroes_one_way_confidence():
    est = estimate(simulate(rt=1.3, discharge_ac=0.7, cap_frac=0.8), CONFIGURED)
    assert est.confidence["charge_eff"] == 0.0
    assert est.confidence["discharge_eff"] == 0.0


def test_bound_with_anchored_split_keeps_one_way_confidence():
    est = estimate(simulate(cap_frac=1.0, ec=1.0, ed=1.0, discharge_ac=0.8), CONFIGURED)
    assert est.confidence["round_trip"] == 0.0
    assert est.confidence["charge_eff"] > 0.0
    assert est.confidence["discharge_eff"] > 0.0


def test_inside_range_round_trip_keeps_confidence_and_raw():
    est = estimate(simulate(), CONFIGURED, inverter_efficiency=1.0)
    assert est.confidence["round_trip"] > 0.0
    assert est.round_trip_raw == pytest.approx(est.round_trip)
    assert est.round_trip_raw == pytest.approx(est.round_trip_visible)


def _weeks(rts, **kw):
    out = []
    for w, rt in enumerate(rts):
        week = simulate(
            days=7, rt=rt, seed=w + 1, cap_frac=1.0, discharge_ac=0.8 * rt - 0.03, **kw
        )
        shift = timedelta(days=7 * w)
        out += [replace(s, start=s.start + shift) for s in week]
    return out


def test_windowed_stable_weeks_recover_round_trip():
    est = bl.estimate_windowed(_weeks([0.9] * 6), CONFIGURED)
    assert est.windows_valid == 6 and est.windows_skipped == 0
    assert est.round_trip_visible == pytest.approx(0.9, abs=0.03)
    assert est.round_trip == pytest.approx(0.95**2 * est.round_trip_visible)
    assert 0.0 < est.confidence["round_trip"] <= 1.0


def test_windowed_skips_and_counts_thin_windows():
    samples = _weeks([0.9] * 6)
    # Make the oldest week almost idle (below the active-quarter minimum).
    samples = [
        replace(s, charge_ac_kwh=0.0, discharge_ac_kwh=0.0, idle=True)
        if s.start < T0 + timedelta(days=7) and s.start.hour % 3
        else s
        for s in samples
    ]
    est = bl.estimate_windowed(samples, CONFIGURED)
    assert est.windows_skipped == 1 and est.windows_valid == 5


def test_windowed_skips_small_swing_window():
    samples = _weeks([0.9] * 6)
    flat = [
        replace(s, soc_kwh=5.0 + 0.1 * (s.start.minute % 2))
        if s.start < T0 + timedelta(days=7)
        else s
        for s in samples
    ]
    est = bl.estimate_windowed(flat, CONFIGURED)
    assert est.windows_skipped == 1 and est.windows_valid == 5


def test_windowed_counts_reject_reasons_per_window():
    est = bl.estimate_windowed(_weeks([0.5] + [0.9] * 5), CONFIGURED)
    assert est.window_reject_reasons == {bl.WINDOW_REJECT_OUT_OF_BOUNDS: 1}
    assert est.windows_valid == 5 and est.windows_skipped == 1
    clean = bl.estimate_windowed(_weeks([0.9] * 6), CONFIGURED)
    assert clean.window_reject_reasons == {}


def test_windowed_too_few_windows_still_reports_reasons():
    est = bl.estimate_windowed(_weeks([0.5] * 4 + [0.9] * 2), CONFIGURED)
    assert est.round_trip is None
    assert est.windows_valid == 2
    assert est.window_reject_reasons == {bl.WINDOW_REJECT_OUT_OF_BOUNDS: 4}


def test_merge_windowed_replaces_only_round_trip_fields():
    full = bl.estimate(simulate(days=30), CONFIGURED)
    win = bl.estimate_windowed(_weeks([0.9] * 6), CONFIGURED)
    merged = bl.merge_windowed(full, win)
    assert (merged.standby_w, merged.capacity_kwh) == (
        full.standby_w,
        full.capacity_kwh,
    )
    assert merged.confidence["standby_w"] == full.confidence["standby_w"]
    assert merged.confidence["capacity_kwh"] == full.confidence["capacity_kwh"]
    for name in ("round_trip", "round_trip_raw", "round_trip_visible"):
        assert getattr(merged, name) == getattr(win, name)
    assert merged.confidence["round_trip"] == win.confidence["round_trip"]
    assert merged.rejected_reason == win.rejected_reason
    assert merged.windows_valid == 6 and merged.windows_skipped == 0
    assert merged.charge_eff == pytest.approx(math.sqrt(win.round_trip), abs=0.05)


def test_merge_windowed_without_windowed_round_trip_never_falls_back():
    full = bl.estimate(simulate(days=30), CONFIGURED)
    assert full.round_trip is not None
    win = bl.estimate_windowed(_weeks([0.9] * 2), CONFIGURED)
    merged = bl.merge_windowed(full, win)
    assert merged.round_trip is None and merged.round_trip_raw is None
    assert merged.round_trip_visible is None and merged.rejected_reason is None
    assert merged.charge_eff is None and merged.discharge_eff is None
    assert merged.confidence["round_trip"] == 0.0
    assert merged.standby_w == full.standby_w


def test_windowed_out_of_bounds_window_skipped_rest_stay():
    # 0.5 round trip solves below the visible range.
    est = bl.estimate_windowed(_weeks([0.5] + [0.9] * 5), CONFIGURED)
    assert est.windows_skipped == 1 and est.windows_valid == 5
    assert est.round_trip_visible == pytest.approx(0.9, abs=0.03)


def test_windowed_outlier_week_moves_median_less_than_outlier_shift():
    base = bl.estimate_windowed(_weeks([0.9] * 7), CONFIGURED)
    out = bl.estimate_windowed(_weeks([0.9] * 3 + [0.75] + [0.9] * 3), CONFIGURED)
    assert out.windows_valid == 7
    shift = abs(0.9 - 0.75)
    assert abs(out.round_trip_visible - base.round_trip_visible) < shift / 3
    assert out.confidence["round_trip"] < base.confidence["round_trip"]


def test_windowed_too_few_valid_windows_gives_none():
    est = bl.estimate_windowed(_weeks([0.9] * (bl.MIN_VALID_WINDOWS - 1)), CONFIGURED)
    assert est.round_trip is None and est.round_trip_visible is None
    assert est.windows_valid == bl.MIN_VALID_WINDOWS - 1
    assert bl.estimate_windowed([], CONFIGURED).round_trip is None
    assert bl.estimate_windowed(_weeks([0.9] * 6), 0.0).round_trip is None


@pytest.mark.parametrize("seed", range(5))
def test_windowed_median_within_range_of_valid_windows(seed):
    rng = random.Random(seed)
    rts = [rng.uniform(0.8, 0.95) for _ in range(10)]
    est = bl.estimate_windowed(_weeks(rts), CONFIGURED)
    assert est.windows_valid + est.windows_skipped == bl.MAX_WINDOWS
    singles = [
        bl.estimate_windowed(_weeks([r] * bl.MIN_VALID_WINDOWS), CONFIGURED)
        for r in rts[-bl.MAX_WINDOWS :]
    ]
    lo = min(s.round_trip_visible for s in singles)
    hi = max(s.round_trip_visible for s in singles)
    assert lo - 0.01 <= est.round_trip_visible <= hi + 0.01
