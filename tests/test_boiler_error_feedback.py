"""Damped plan-error feedback on the boiler draw profile and heat-up rate.

Synthetic data only. Mode: shadow (the runner reports the correction; the
planner input is only changed while ``BOILER_ERROR_FEEDBACK_APPLY`` is on).
"""

from __future__ import annotations

from datetime import UTC, date, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.forecast.boiler_draw_profile import (
    SOURCE_LEARNED,
    apply_band_correction,
    build_draw_profile,
)
from custom_components.alpha_ems_manager.ems.forecast.boiler_error_feedback import (
    GAIN,
    MAX_CORRECTION,
    MIN_SAMPLES,
    compute_correction,
)
from custom_components.alpha_ems_manager.ems.forecast.boiler_thermal import (
    apply_heat_correction,
)
from tests.test_boiler_draw_profile import (
    OPTIONS,
    _coord,
    _days,
    _use,
    _zone,  # noqa: F401  (autouse fixture)
)
from tests.test_ems_shadow_runner import NOW

# 2026-12-07 is a Monday: a run of consecutive days, workdays among them.
MONDAY = date(2026, 12, 7)


def _record(day: date, planned: float, measured: float) -> dict:
    band = {"n": 6, "planned_kwh": planned, "measured_kwh": measured}
    return {"day": day.isoformat(), "coverage": 1.0, "bands": [dict(band)] * 4}


def _history(n: int, planned: float, measured: float, start: date = MONDAY) -> dict:
    out = {}
    for i in range(n):
        day = start + timedelta(days=i)
        out[day.isoformat()] = _record(day, planned, measured)
    return out


def test_ac1_fewer_than_minimum_samples_gives_zero():
    days = _history(MIN_SAMPLES - 1, 1.0, 0.5)
    corr = compute_correction(days)
    assert all(not any(v) for v in corr.draw.values())
    assert corr.heat == 0.0
    assert compute_correction({}).heat == 0.0
    assert compute_correction(None).heat == 0.0
    assert compute_correction({"x": {"bands": "bad"}, "2026-12-01": 7}).heat == 0.0


def test_ac2_consistent_over_forecast_lowers_profile_within_clamp():
    # Only workdays (Mon-Fri, 5 days): the workday type reaches the minimum.
    corr = compute_correction(_history(MIN_SAMPLES, 1.0, 0.7))
    fractions = corr.draw["workday"]
    assert all(-MAX_CORRECTION <= f < 0 for f in fractions)
    assert fractions[0] == pytest.approx(-GAIN * 0.3, abs=1e-4)
    assert not any(corr.draw["weekend"])  # no weekend samples: zero
    base = build_draw_profile(_days(10), 7.3)
    lowered = apply_band_correction(base, fractions)
    assert base.source == SOURCE_LEARNED
    assert all(a <= b for a, b in zip(lowered.draw, base.draw, strict=True))
    assert sum(lowered.draw) < sum(base.draw)
    assert sum(lowered.draw) >= sum(base.draw) * (1 - MAX_CORRECTION) - 1e-9
    # A huge persistent error is still clamped.
    big = compute_correction(_history(MIN_SAMPLES, 1.0, 9.0))
    assert max(big.draw["workday"]) == MAX_CORRECTION
    assert big.heat == MAX_CORRECTION


def test_ac4_single_outlier_day_stays_below_the_bound():
    days = _history(MIN_SAMPLES, 1.0, 1.0)
    odd = MONDAY + timedelta(days=2)
    days[odd.isoformat()] = _record(odd, 1.0, 40.0)
    corr = compute_correction(days)
    assert 0 < max(corr.draw["workday"]) < MAX_CORRECTION
    assert 0 < corr.heat < MAX_CORRECTION
    # Awkward values: 0.37 planned, 3.11 measured.
    days[odd.isoformat()] = _record(odd, 0.37, 3.11)
    assert max(compute_correction(days).draw["workday"]) < MAX_CORRECTION


def test_zero_correction_returns_inputs_unchanged():
    base = build_draw_profile(_days(10), 7.3)
    assert apply_band_correction(base, (0.0, 0.0, 0.0, 0.0)) is base
    assert apply_heat_correction(0.5, 0.0) == 0.5
    assert apply_heat_correction(None, 0.1) is None
    assert apply_heat_correction(0.5, -0.1) == pytest.approx(0.45)


def test_weekend_history_corrects_only_the_weekend_profile():
    sat = date(2026, 12, 5)
    days = {}
    for week in range(MIN_SAMPLES):
        for d in (sat + timedelta(days=7 * week), sat + timedelta(days=7 * week + 1)):
            days[d.isoformat()] = _record(d, 1.0, 0.6)
    corr = compute_correction(days)
    assert not any(corr.draw["workday"])
    assert all(f < 0 for f in corr.draw["weekend"])


# --- through the real call site ------------------------------------------


def _coord_with(days):
    coord = _coord()
    coord.boiler_plan_error_store = SimpleNamespace(days=days)
    return coord


def _draw(coord, monkeypatch):
    _use(monkeypatch, _days(10))
    state, inputs = ems_runner._boiler_build(coord, OPTIONS, 96, NOW)
    assert state == ems_runner.BOILER_STATE_ACTIVE
    return inputs


def test_ac3_shadow_reports_the_correction_and_leaves_the_plan_input(monkeypatch):
    base = _draw(_coord_with({}), monkeypatch)
    empty = ems_runner.boiler_draw_profile_summary()["error_feedback"]
    assert empty["mode"] == "shadow" and empty["applied"] is False
    assert empty["heat_samples"] == 0 and empty["heat"] == 0.0
    history = _history(MIN_SAMPLES, 1.0, 0.7)
    shadow = _draw(_coord_with(history), monkeypatch)
    summary = ems_runner.boiler_draw_profile_summary()["error_feedback"]
    assert summary["applied"] is False
    assert summary["heat_samples"] == MIN_SAMPLES and summary["heat"] < 0
    assert any(v < 0 for v in summary["draw"]["workday"])
    assert shadow.draw_kwh_th == base.draw_kwh_th
    assert shadow.heat_kwh_el_per_k == base.heat_kwh_el_per_k


def test_applied_lowers_draw_per_step_and_heat_rate(monkeypatch):
    coord = _coord_with(_history(MIN_SAMPLES, 1.0, 0.7))
    coord.ems_learned.extra["boiler_thermal"] = {"heat_kwh_el_per_k": 0.08}
    base = _draw(coord, monkeypatch)
    monkeypatch.setattr(ems_runner, "BOILER_ERROR_FEEDBACK_APPLY", True)
    fed = _draw(coord, monkeypatch)
    summary = ems_runner.boiler_draw_profile_summary()["error_feedback"]
    assert summary["mode"] == "applied" and summary["applied"] is True
    assert sum(fed.draw_kwh_th) < sum(base.draw_kwh_th)
    assert sum(fed.draw_kwh_th) >= sum(base.draw_kwh_th) * (1 - MAX_CORRECTION) - 1e-9
    if base.heat_kwh_el_per_k is not None:
        assert fed.heat_kwh_el_per_k < base.heat_kwh_el_per_k


def test_applied_without_samples_is_identical(monkeypatch):
    base = _draw(_coord_with({}), monkeypatch)
    monkeypatch.setattr(ems_runner, "BOILER_ERROR_FEEDBACK_APPLY", True)
    same = _draw(_coord_with(_history(MIN_SAMPLES - 1, 1.0, 0.1)), monkeypatch)
    assert same.draw_kwh_th == base.draw_kwh_th
    assert same.heat_kwh_el_per_k == base.heat_kwh_el_per_k


def test_applied_day_type_is_taken_per_step_across_midnight(monkeypatch):
    # Only weekend history: a plan from Friday 22:00 is corrected on the
    # Saturday steps and not on the Friday ones.
    from datetime import datetime

    sat = date(2026, 12, 5)
    days = {}
    for week in range(MIN_SAMPLES):
        for d in (sat + timedelta(days=7 * week), sat + timedelta(days=7 * week + 1)):
            days[d.isoformat()] = _record(d, 1.0, 0.6)
    dt_util.set_default_time_zone(UTC)
    friday = datetime(2026, 12, 25, 22, 0, tzinfo=UTC)  # a Friday
    coord = _coord_with(days)
    _use(monkeypatch, _days(10))
    base = ems_runner._boiler_build(coord, OPTIONS, 44, friday)[1]
    monkeypatch.setattr(ems_runner, "BOILER_ERROR_FEEDBACK_APPLY", True)
    fed = ems_runner._boiler_build(coord, OPTIONS, 44, friday)[1]
    assert fed.draw_kwh_th[:8] == base.draw_kwh_th[:8]  # Friday 22:00-24:00
    assert all(
        f <= b for f, b in zip(fed.draw_kwh_th[8:], base.draw_kwh_th[8:], strict=True)
    )
    assert sum(fed.draw_kwh_th[8:]) < sum(base.draw_kwh_th[8:])
