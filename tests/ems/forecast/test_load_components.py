"""Tests for the heating component fit."""

from __future__ import annotations

import json
import math
from datetime import date, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.forecast.load_components import (
    BOILER_MODELLED,
    BOILER_NO_ROLE,
    BOILER_OK,
    HEATING_NO_SLOPE,
    HEATING_OK,
    HEATING_TOO_FEW_DAYS,
    boiler_profile,
    fit_heating,
    heating_energy_kwh,
)
from custom_components.alpha_ems_manager.ems.forecast.signature_features import (
    DailyRow,
)
from custom_components.alpha_ems_manager.ems.forecast.signature_roles import BaseDay
from tests.ems.forecast.synth_load import make_series


def _day(i: int, temp: float, kwh: float | None) -> BaseDay:
    row = DailyRow(
        date(2026, 1, 1) + timedelta(days=i),
        kwh or 0.0,
        temp,
        max(15.0 - temp, 0.0),
        0.0,
    )
    return BaseDay(row, kwh)


def _linear(n: int, slope: float) -> list[BaseDay]:
    return [
        _day(i, t, 8.0 + slope * max(0.0, 16.0 - t))
        for i, t in ((i, -2.0 + i * 0.7) for i in range(n))
    ]


def test_heating_energy_zero_at_and_above_balance() -> None:
    assert heating_energy_kwh(0.9, 16.0) == 0.0
    assert heating_energy_kwh(0.9, 25.0) == 0.0
    assert math.isclose(heating_energy_kwh(0.9, 6.0), 9.0)


def test_exact_slope_recovered() -> None:
    out = fit_heating(_linear(30, 0.9))
    assert out["status"] == HEATING_OK
    assert math.isclose(out["slope_kwh_per_k"], 0.9, rel_tol=1e-9)
    assert out["t_heat"] == 16.0 and out["days"] == 30


def test_slope_never_negative() -> None:
    out = fit_heating(_linear(30, -0.5))
    assert out["status"] == HEATING_NO_SLOPE
    assert out["slope_kwh_per_k"] == 0.0


def test_too_few_clean_days() -> None:
    out = fit_heating(_linear(13, 0.9))
    assert out["status"] == HEATING_TOO_FEW_DAYS
    assert out["slope_kwh_per_k"] == 0.0 and out["days"] == 13


def test_unclean_days_not_counted() -> None:
    days = _linear(13, 0.9)
    days.append(_day(40, 5.0, None))
    days.append(_day(41, float("nan"), 9.0))
    days.append(_day(42, 5.0, float("inf")))
    out = fit_heating(days)
    assert out["status"] == HEATING_TOO_FEW_DAYS and out["days"] == 13
    days.append(_day(43, 0.0, 8.0 + 0.9 * 16.0))
    assert fit_heating(days)["status"] == HEATING_OK


def test_too_few_heating_days_gives_no_slope() -> None:
    days = [_day(i, 20.0 + i * 0.3, 8.0) for i in range(20)]
    days[0] = _day(0, 10.0, 12.0)
    assert fit_heating(days)["status"] == HEATING_NO_SLOPE


def test_synth_heating_series_within_ten_percent() -> None:
    n = 40
    load, temps, _ = make_series(n, seed=5, heat_slope_kwh_per_k=0.9)
    per_day = load.reshape(n, 96).sum(axis=1)
    days = [_day(i, float(temps[i]), float(per_day[i])) for i in range(n)]
    out = fit_heating(days)
    assert out["status"] == HEATING_OK
    assert abs(out["slope_kwh_per_k"] - 0.9) <= 0.09


def test_outlier_week_does_not_move_the_heating_slope() -> None:
    days = _linear(42, 0.9)
    # Seven cold days at 1.8x: plain OLS would steer the slope well away.
    days[:7] = [
        _day(i, d.row.mean_temp_c, d.base_kwh * 1.8) for i, d in enumerate(days[:7])
    ]
    hdd = [max(0.0, 16.0 - d.row.mean_temp_c) for d in days]
    plain_slope = float(np.polyfit(hdd, [d.base_kwh for d in days], 1)[0])
    assert abs(plain_slope - 0.9) > 0.3
    out = fit_heating(days)
    assert out["status"] == HEATING_OK and out["days"] == 42
    assert math.isclose(out["slope_kwh_per_k"], 0.9, rel_tol=1e-9)


def test_synth_outlier_week_keeps_slope_within_ten_percent() -> None:
    n = 56
    load, temps, _ = make_series(n, seed=13, outlier_week=42)
    per_day = load.reshape(n, 96).sum(axis=1)
    days = [_day(i, float(temps[i]), float(per_day[i])) for i in range(n)]
    assert abs(fit_heating(days)["slope_kwh_per_k"] - 0.9) <= 0.09


# --- composition -------------------------------------------------------------

from datetime import UTC, datetime  # noqa: E402

from custom_components.alpha_ems_manager.ems.forecast.load_components import (  # noqa: E402
    compose_load,
)

_TZ = ZoneInfo("Europe/Amsterdam")
_START = datetime(2027, 1, 5, 0, 0, tzinfo=_TZ).astimezone(UTC)


def _compose(temp: float, slope: float, boiler=None, steps: int = 96):
    profile = np.full(96, 0.1)
    temps = np.full(steps, temp)
    sigma = np.full(steps, 1.0)
    return compose_load(profile, slope, boiler, temps, sigma, _START, _START, _TZ)


def test_heating_on_a_5c_day_adds_slope_times_11_kwh() -> None:
    cold, _ = _compose(5.0, 0.5)
    plain, _ = _compose(5.0, 0.0)
    assert sum(cold.p50) - sum(plain.p50) == pytest.approx(0.5 * 11.0)


def test_heating_on_a_20c_day_adds_zero() -> None:
    warm, _ = _compose(20.0, 0.5)
    plain, _ = _compose(20.0, 0.0)
    assert warm.p50 == pytest.approx(plain.p50)


def test_day_total_equals_the_sum_of_components() -> None:
    boiler = [0.02] * 96
    series, comps = _compose(5.0, 0.5, boiler)
    assert len(comps) == 96
    assert sum(series.p50) == pytest.approx(sum(sum(c) for c in comps))
    assert sum(c[2] for c in comps) == pytest.approx(0.02 * 96)
    assert sum(c[0] for c in comps) == pytest.approx(9.6)
    assert all(
        lo <= mid <= hi
        for lo, mid, hi in zip(series.p10, series.p50, series.p90, strict=True)
    )


def test_band_widens_the_heating_part_only() -> None:
    series, _ = _compose(5.0, 0.5, [0.02] * 96)
    spread = sum(series.p90) - sum(series.p10)
    plain, _ = _compose(5.0, 0.0, [0.02] * 96)
    assert sum(plain.p90) == pytest.approx(sum(plain.p10))
    assert spread > 0.0


def _night_case():
    # Low night base profile (00:00-06:00), constant heating of 0.05 kWh/quarter.
    base = np.where(np.arange(96) < 24, 0.05, 0.15)
    temps = np.full(96, 5.0)
    sigma = np.full(96, 1.0)
    slope = 0.05 * 96 / 11.0
    truth = base + 0.05
    return base, temps, sigma, slope, truth


def test_heating_runs_through_the_night_flat_weights() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        _Const,
    )
    from custom_components.alpha_ems_manager.ems.forecast.weather_load import (
        weather_load_series,
    )

    base, temps, sigma, slope, truth = _night_case()
    series, _ = compose_load(base, slope, None, temps, sigma, _START, _START, _TZ)
    night = np.arange(24)
    got = np.array(series.p50)
    assert np.all(np.abs(got[night] - truth[night]) / truth[night] <= 0.10)

    # The pre-change shape (heating spread with the base profile) fails.
    heat, _ = weather_load_series(
        _Const("ok", slope), base, temps, sigma, _START, _START, _TZ
    )
    old = base + np.array(heat.p50)
    assert np.all(np.abs(old[night] - truth[night]) / truth[night] > 0.10)


def test_heating_daily_total_is_slope_times_degrees_below_16() -> None:
    base, temps, sigma, slope, _ = _night_case()
    series, comps = compose_load(base, slope, None, temps, sigma, _START, _START, _TZ)
    assert sum(c[1] for c in comps) == pytest.approx(slope * 11.0)
    assert sum(c[0] for c in comps) == pytest.approx(base.sum())
    assert sum(series.p50) == pytest.approx(sum(sum(c) for c in comps))
    heat = [c[1] for c in comps]
    assert heat == pytest.approx([heat[0]] * 96)
    assert [c[0] for c in comps] == pytest.approx(list(base))


def test_band_widening_is_heating_only_with_flat_weights() -> None:
    base, temps, sigma, slope, _ = _night_case()
    series, _ = compose_load(base, slope, None, temps, sigma, _START, _START, _TZ)
    widen = np.array(series.p90) - np.array(series.p10)
    assert np.all(widen > 0)
    assert widen == pytest.approx([widen[0]] * 96)
    assert np.all(np.array(series.p10) >= base - 1e-12)


def test_boiler_profile_length_is_checked() -> None:
    with pytest.raises(ValueError, match="one value per quarter"):
        _compose(5.0, 0.5, [0.0] * 3)


# --- ComponentBias ---------------------------------------------------------

from custom_components.alpha_ems_manager.ems.forecast.load import (  # noqa: E402
    MIN_ERRORS_FOR_BAND,
)
from custom_components.alpha_ems_manager.ems.forecast.load_components import (  # noqa: E402
    COMPONENT_BIAS_CLAMP,
    ComponentBias,
)


def test_bias_neutral_below_minimum_samples():
    b = ComponentBias()
    for _ in range(MIN_ERRORS_FOR_BAND - 1):
        b.record("base", 2.0, 1.0)
    assert b.correction("base") == 1.0
    b.record("base", 2.0, 1.0)
    assert b.correction("base") == 2.0


def test_bias_converges_on_constant_overforecast():
    b = ComponentBias()
    for i in range(300):
        fc = 1.0 + 0.1 * (i % 5)
        b.record("heating", fc / 1.2, fc)
    corrected = 1.2 * b.correction("heating")
    assert abs(corrected - 1.0) < 0.05


def test_bias_is_clamped_and_outlier_week_bounded():
    low, high = COMPONENT_BIAS_CLAMP
    b = ComponentBias()
    for _ in range(672):
        b.record("base", 1.0, 1.0)
    for _ in range(672):  # an outlier week replaces the whole window
        b.record("base", 100.0, 1.0)
    assert b.correction("base") == high
    for _ in range(672):
        b.record("boiler", 0.0, 1.0)
    assert b.correction("boiler") == low


def test_bias_ignores_bad_samples_and_unknown_components():
    b = ComponentBias()
    for _ in range(200):
        b.record("base", None, 1.0)
        b.record("base", 1.0, 0.0)
        b.record("base", math.nan, 1.0)
        b.record("nope", 1.0, 1.0)
    assert b.correction("base") == 1.0


def test_record_quarter_splits_base_heating_boiler():
    b = ComponentBias()
    for _ in range(MIN_ERRORS_FOR_BAND):
        b.record_quarter(0.5, (1.0, 0.0, 0.0), None)  # base half of forecast
    assert b.correction("base") == 0.5
    for _ in range(MIN_ERRORS_FOR_BAND):
        # actual 1.5 = base 0.5 + heating 1.0 (forecast heating 2.0), boiler 3 vs 2
        b.record_quarter(1.5, (1.0, 2.0, 2.0), 3.0)
    assert b.correction("heating") == 0.5
    assert b.correction("boiler") == 1.5


def test_compose_load_applies_corrections_and_returns_raw_components():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import numpy as np

    tz = ZoneInfo("UTC")
    start = datetime(2026, 1, 5, tzinfo=tz)
    args = (
        np.full(96, 1.0),
        0.5,
        [0.2] * 8,
        np.full(8, 5.0),
        np.full(8, 1.0),
        start,
        start,
        tz,
    )
    plain, comps = compose_load(*args)
    b = ComponentBias()
    for _ in range(MIN_ERRORS_FOR_BAND):
        b.record("boiler", 0.4, 0.2)
    corrected, comps2 = compose_load(*args, bias=b)
    assert comps2 == comps
    assert corrected.p50[0] == pytest.approx(plain.p50[0] + 0.2)


def _days_of(b: ComponentBias, component: str, days: int, ratio: float) -> None:
    for _ in range(days * 96):
        b.record(component, ratio, 1.0)


def test_bias_ignores_one_outlier_week_in_four():
    b = ComponentBias()
    _days_of(b, "heating", 21, 1.0)
    _days_of(b, "heating", 7, 1.8)  # a ratio of sums would give 1.2
    assert b.correction("heating") == pytest.approx(1.0)


def test_bias_still_learns_a_lasting_shift():
    b = ComponentBias()
    _days_of(b, "base", 13, 1.0)
    _days_of(b, "base", 15, 1.5)
    assert b.correction("base") == pytest.approx(1.5)


def test_bias_ignores_an_older_partial_block():
    b = ComponentBias()
    for _ in range(50):
        b.record("base", 3.0, 1.0)
    _days_of(b, "base", 1, 1.0)
    assert b.correction("base") == pytest.approx(1.0)


def _boiler_days(n: int, with_role: bool = True, kwh_per_slot: float = 0.1):
    from custom_components.alpha_ems_manager.storage import DayRecord

    out = []
    for d in range(n):
        rec = DayRecord(day=date(2026, 1, 1) + timedelta(days=d), tz_key="UTC")
        for i in range(96):
            boiler = kwh_per_slot * (1 + d % 3) if 8 <= i < 16 else 0.0
            rec.record_interval(
                i,
                measured_kwh=0.2 + boiler,
                ev_kwh=None,
                ev_expected=False,
                role_kwh={"boiler": boiler} if with_role else {},
            )
        out.append(rec)
    return out


def test_boiler_profile_blend_shape_and_energy() -> None:
    from custom_components.alpha_ems_manager.const import (
        FORECAST_WINDOW_WEIGHTS,
        FORECAST_WINDOWS,
    )

    days = _boiler_days(30)
    profile, status = boiler_profile(days)
    assert status == BOILER_OK and len(profile) == 96
    assert all(v >= 0.0 for v in profile)
    assert all(v == 0.0 for v in profile[:8] + profile[16:])
    daily = {
        w: sum(sum(r.role_kwh["boiler"]) for r in days[-w:]) / len(days[-w:])
        for w in FORECAST_WINDOWS
    }
    weights = sum(FORECAST_WINDOW_WEIGHTS[w] for w in FORECAST_WINDOWS)
    expected = sum(FORECAST_WINDOW_WEIGHTS[w] * daily[w] for w in FORECAST_WINDOWS)
    assert math.isclose(sum(profile), expected / weights, rel_tol=0.01)


def test_boiler_profile_no_role_and_modelled() -> None:
    zeros = [0.0] * 96
    assert boiler_profile(_boiler_days(30, with_role=False)) == (zeros, BOILER_NO_ROLE)
    assert boiler_profile([]) == (zeros, BOILER_NO_ROLE)
    assert boiler_profile(_boiler_days(30), modelled=True) == (zeros, BOILER_MODELLED)


def test_boiler_subtracted_once_and_added_once() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner

    days = _boiler_days(10)
    coord = SimpleNamespace(
        store=SimpleNamespace(learned_days=lambda before=None: days),
        storage_marker=None,
    )
    view = SimpleNamespace(today=days[-1].day + timedelta(days=1))
    base = ems_runner._base_profile(coord, view, frozenset({"boiler"}))
    profile, _ = boiler_profile(days, blend_windows=(14,))
    for i in range(96):
        total = sum(r.measured[i] for r in days) / len(days)
        assert math.isclose(base[i] + profile[i], total, abs_tol=1e-9)


def test_boiler_profile_reproduces_synthetic_series() -> None:
    from custom_components.alpha_ems_manager.storage import DayRecord

    n = 28
    kwargs = {"heat_slope_kwh_per_k": 0.0, "noise_frac": 0.03}
    load, _, _ = make_series(n, 3, boiler_kwh=2.0, **kwargs)
    without, _, _ = make_series(n, 3, boiler_kwh=0.0, **kwargs)
    part = (load - without).reshape(n, 96)
    days = []
    for d in range(n):
        rec = DayRecord(day=date(2026, 3, 1) + timedelta(days=d), tz_key="UTC")
        for i in range(96):
            rec.record_interval(
                i,
                measured_kwh=float(load[d * 96 + i]),
                ev_kwh=None,
                ev_expected=False,
                role_kwh={"boiler": float(part[d, i])},
            )
        days.append(rec)
    profile, status = boiler_profile(days)
    assert status == BOILER_OK
    truth = part[-7:].mean(axis=0)
    wape = sum(abs(p - t) for p, t in zip(profile, truth, strict=True)) / truth.sum()
    assert wape < 0.15


def _spike_days(spike_idx: int | None):
    """14 boiler days; ``spike_idx`` gets a +1.6 kWh legionella run at slots 8-15."""
    days = _boiler_days(14)
    if spike_idx is not None:
        days[spike_idx].role_kwh["boiler"] = [
            v + (1.6 / 8 if 8 <= i < 16 else 0.0)
            for i, v in enumerate(days[spike_idx].role_kwh["boiler"])
        ]
    return days


def test_boiler_profile_skip_days_matches_history_without_the_run_day() -> None:
    spiked = _spike_days(12)
    run_day = spiked[12].day
    clean = [r for r in _spike_days(None) if r.day != run_day]
    skipped, status = boiler_profile(spiked, skip_days={run_day})
    reference, ref_status = boiler_profile(clean)
    assert status == ref_status == BOILER_OK
    assert skipped == pytest.approx(reference)
    unmasked, _ = boiler_profile(spiked)
    assert sum(unmasked) > sum(skipped) + 0.05


def test_boiler_profile_without_skip_days_is_unchanged() -> None:
    days = _spike_days(12)
    assert boiler_profile(days, skip_days=()) == boiler_profile(days)
    assert boiler_profile(days, skip_days={date(2000, 1, 1)}) == boiler_profile(days)


def test_role_quarter_means_skip_days_default_keeps_behaviour() -> None:
    from custom_components.alpha_ems_manager.ems_history import role_quarter_means

    days = _spike_days(12)
    assert role_quarter_means(days, "boiler") == role_quarter_means(
        days, "boiler", skip_days=()
    )
    gone = role_quarter_means(days, "boiler", skip_days={days[12].day})
    assert gone == role_quarter_means(days[:12] + days[13:], "boiler")


# --- base profile: recency, day type, heating subtraction --------------------


def _profile_world(n, load_fn, temp_fn, *, start=date(2027, 1, 1)):
    """Records, an obs state and a coordinator for ``n`` synthetic days (UTC)."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.forecast.weather_obs import (
        ObsBuffer,
    )
    from custom_components.alpha_ems_manager.storage import DayRecord

    days, buf = [], ObsBuffer()
    for d in range(n):
        day = start + timedelta(days=d)
        rec = DayRecord(day=day, tz_key="UTC")
        for i in range(96):
            rec.record_interval(
                i,
                measured_kwh=load_fn(d, day, i),
                ev_kwh=None,
                ev_expected=False,
                role_kwh={},
            )
        days.append(rec)
        for h in range(24):
            for minute in (0, 15, 30, 45):
                buf.add(
                    datetime(day.year, day.month, day.day, h, minute, tzinfo=UTC),
                    temp_fn(d),
                )
    buf.add(datetime.combine(start + timedelta(days=n), time(0, 30), tzinfo=UTC), 0.0)
    coord = SimpleNamespace(
        store=SimpleNamespace(learned_days=lambda before=None: days),
        storage_marker=None,
        ems_learned=SimpleNamespace(weather={"obs": buf.to_state()}),
    )
    view = SimpleNamespace(today=start + timedelta(days=n), tz=ZoneInfo("UTC"))
    return coord, view


def _profile(coord, view, target=None, slope=0.0):
    from custom_components.alpha_ems_manager import ems_runner

    return ems_runner._base_profile(coord, view, frozenset(), target, slope)


def test_base_profile_reproduces_weekday_and_weekend_profiles() -> None:
    def load(d, day, i):
        return 0.30 if day.weekday() >= 5 else 0.10 + 0.001 * i

    # Start on a Monday clear of Dutch public holidays: since #4057 a holiday
    # counts as a weekend day, and the default 2027-01-01 would pollute the
    # weekend bucket with a weekday load.
    coord, view = _profile_world(28, load, lambda d: 20.0, start=date(2027, 1, 4))
    for target, weekend in (
        (view.today, False),
        (view.today + timedelta(days=(5 - view.today.weekday()) % 7), True),
    ):
        got = _profile(coord, view, target)
        want = [0.30] * 96 if weekend else [0.10 + 0.001 * i for i in range(96)]
        assert list(got) == pytest.approx(want)


def test_base_profile_pools_day_types_below_two_days() -> None:
    def load(d, day, i):
        return 0.30 if day.weekday() >= 5 else 0.10

    # 9 days from a Monday hold exactly one Saturday and one Sunday... two
    # weekend days -> split; 6 days (Mon-Sat) hold one weekend day -> pooled.
    coord, view = _profile_world(6, load, lambda d: 20.0, start=date(2027, 1, 4))
    sat = date(2027, 1, 9)
    pooled = _profile(coord, view, sat)
    assert list(pooled) == pytest.approx([(5 * 0.10 + 0.30) / 6] * 96, rel=0.2)
    assert not any(math.isnan(v) for v in pooled)
    assert pooled[0] < 0.30  # the single Saturday does not define the profile


def test_base_profile_recency_follows_a_step_faster_than_the_mean() -> None:
    coord, view = _profile_world(
        28, lambda d, day, i: 0.10 if d < 21 else 0.20, lambda d: 20.0
    )
    got = _profile(coord, view, date(2027, 1, 29))
    unweighted = (21 * 0.10 + 7 * 0.20) / 28
    assert got[0] > unweighted + 0.01
    assert 0.10 < got[0] < 0.20


def test_heating_in_training_days_is_not_added_twice() -> None:
    """Old behaviour (no subtraction) is biased high; subtracting is within 3 %."""
    from datetime import UTC, datetime

    slope, base = 1.0, 0.2  # kWh/K per day, kWh per quarter

    def temp(d):
        return 4.0 + 8.0 * (d % 5) / 4.0  # 4..12 C: always heating

    def load(d, day, i):
        return base + slope * max(0.0, 16.0 - temp(d)) / 96

    coord, view = _profile_world(28, load, temp)
    target_temp = 8.0
    truth = 96 * base + slope * (16.0 - target_temp)
    start = datetime.combine(view.today, time(0), tzinfo=UTC)

    def day_sum(profile):
        series, _ = compose_load(
            profile,
            slope,
            None,
            np.full(96, target_temp),
            np.full(96, 1.0),
            start,
            start,
            ZoneInfo("UTC"),
        )
        return sum(series.p50)

    old = day_sum(_profile(coord, view, slope=0.0))  # pre-change behaviour
    new = day_sum(_profile(coord, view, slope=slope))
    assert old / truth - 1.0 > 0.10
    assert abs(new / truth - 1.0) < 0.03


def test_base_profile_without_subtraction_equals_blend_when_fit_or_temps_missing() -> (
    None
):
    coord, view = _profile_world(
        20, lambda d, day, i: 0.1 + 0.01 * (d % 3), lambda d: 5.0
    )
    plain = _profile(coord, view, slope=0.0)
    # No temperatures: the slope has nothing to act on, no exception.
    coord.ems_learned = SimpleNamespace(weather={})
    assert list(_profile(coord, view, slope=2.0)) == pytest.approx(list(plain))
    del coord.ems_learned
    assert list(_profile(coord, view, slope=2.0)) == pytest.approx(list(plain))


def test_base_profile_subtraction_clamps_at_zero() -> None:
    coord, view = _profile_world(20, lambda d, day, i: 0.05, lambda d: -10.0)
    got = _profile(coord, view, slope=50.0)
    assert all(v == 0.0 for v in got)


def test_weather_load_passes_ok_slope_and_start_day_to_base_profile(
    monkeypatch,
) -> None:
    from custom_components.alpha_ems_manager import ems_runner
    from tests.test_ems_load_wiring import HEATING_OK, _hcoord, _wl

    seen = []
    real = ems_runner._base_profile

    def spy(*args, **kwargs):
        seen.append(args[3:])
        return real(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "_base_profile", spy)
    assert _wl(_hcoord()) is not None
    assert seen[-1][1] == HEATING_OK["slope_kwh_per_k"]
    assert isinstance(seen[-1][0], date)
    assert _wl(_hcoord({**HEATING_OK, "status": "no_slope"})) is not None
    assert seen[-1][1] == 0.0


# --- learned hour-of-day heating pattern -------------------------------------

from custom_components.alpha_ems_manager.ems.forecast.load_components import (  # noqa: E402
    MIN_CLEAN_DAYS,
    learn_heating_pattern,
)

_EVENING = np.zeros(96)
_EVENING[72:88] = 1.0  # 18:00-22:00


def _cold_days(n: int, noise: float = 0.0) -> list[list[float]]:
    rng = np.random.default_rng(1)
    return [
        list(0.1 + 2.0 * _EVENING / 16 * (1 + noise * rng.random())) for _ in range(n)
    ]


def _heat_p50(pattern, temp: float = 6.0) -> np.ndarray:
    profile = np.full(96, 0.1)
    temps = np.full(96, temp)
    _, comps = compose_load(
        profile,
        0.5,
        None,
        temps,
        np.full(96, 1.0),
        _START,
        _START,
        _TZ,
        heating_pattern=pattern,
    )
    return np.array([c[1] for c in comps])


def test_learned_pattern_is_valid_and_peaks_in_the_evening() -> None:
    pattern = learn_heating_pattern(_cold_days(20, noise=0.3), np.full(96, 0.1))
    assert pattern is not None
    assert pattern.shape == (96,)
    assert np.all(np.isfinite(pattern)) and np.all(pattern >= 0.0)
    assert pattern.sum() == pytest.approx(1.0, abs=1e-12)
    assert pattern[72:88].sum() > 0.9


def test_pattern_needs_the_minimum_number_of_days() -> None:
    profile = np.full(96, 0.1)
    assert learn_heating_pattern(_cold_days(MIN_CLEAN_DAYS - 1), profile) is None
    assert learn_heating_pattern(_cold_days(MIN_CLEAN_DAYS), profile) is not None
    gappy = _cold_days(MIN_CLEAN_DAYS)
    gappy[0][3] = None  # a day with a gap is not clean
    assert learn_heating_pattern(gappy, profile) is None


def test_pattern_without_residual_is_none() -> None:
    flat = [[0.1] * 96 for _ in range(20)]
    assert learn_heating_pattern(flat, np.full(96, 0.1)) is None
    assert learn_heating_pattern(flat, np.full(96, np.nan)) is not None


@pytest.mark.parametrize("kind", ["evening", "random", "spike"])
def test_day_sum_is_unchanged_by_any_pattern(kind: str) -> None:
    rng = np.random.default_rng(7)
    pattern = {
        "evening": _EVENING / _EVENING.sum(),
        "random": rng.random(96),
        "spike": np.eye(96)[10],
    }[kind]
    flat = _heat_p50(None)
    shaped = _heat_p50(pattern)
    assert abs(shaped.sum() - flat.sum()) < 1e-9
    assert flat.sum() == pytest.approx(0.5 * 10.0)
    assert not np.allclose(shaped, flat)


@pytest.mark.parametrize("pattern", [np.zeros(96), np.full(96, np.nan), -np.ones(96)])
def test_unusable_pattern_equals_flat(pattern) -> None:
    assert np.array_equal(_heat_p50(pattern), _heat_p50(None))


def test_pattern_with_wrong_length_is_rejected() -> None:
    with pytest.raises(ValueError, match="one value per slot"):
        _heat_p50(np.ones(95))


def test_evening_house_has_lower_quarter_mae_than_flat() -> None:
    learned = learn_heating_pattern(_cold_days(20, noise=0.3), np.full(96, 0.1))
    truth = 0.5 * 10.0 * _EVENING / _EVENING.sum()
    mae_flat = float(np.mean(np.abs(_heat_p50(None) - truth)))
    mae_learned = float(np.mean(np.abs(_heat_p50(learned) - truth)))
    assert mae_learned < mae_flat


# --- ComponentBias persistence ---------------------------------------------

from custom_components.alpha_ems_manager.ems.forecast.load_components import (  # noqa: E402
    COMPONENT_BIAS_WINDOW,
    COMPONENTS,
)


def _filled() -> ComponentBias:
    b = ComponentBias()
    for i in range(COMPONENT_BIAS_WINDOW + 20):
        fc = 1.0 + 0.1 * (i % 5)
        b.record("base", fc * 1.3, fc)
        b.record("heating", fc * 0.8, fc)
        if i % 2:
            b.record("boiler", fc * 1.1, fc)
    return b


def test_bias_roundtrip_gives_same_correction_per_component():
    b = _filled()
    restored = ComponentBias.from_dict(json.loads(json.dumps(b.to_dict())))
    for c in COMPONENTS:
        assert restored.correction(c) == b.correction(c)
    assert restored.correction("base") != 1.0


def test_bias_snapshot_is_bounded_by_window():
    raw = _filled().to_dict()
    assert all(len(rows) <= COMPONENT_BIAS_WINDOW for rows in raw.values())
    oversized = {"base": [[1.0, 1.0]] * (COMPONENT_BIAS_WINDOW + 50)}
    restored = ComponentBias.from_dict(oversized).to_dict()
    assert len(restored["base"]) == COMPONENT_BIAS_WINDOW


@pytest.mark.parametrize(
    "raw",
    [None, "x", 5, [], {"base": "x"}, {"base": 3}, {"base": [1, 2, 3]}],
)
def test_bias_corrupt_input_is_neutral(raw):
    b = ComponentBias.from_dict(raw)
    assert all(b.correction(c) == 1.0 for c in COMPONENTS)


def test_bias_non_finite_and_bad_rows_are_dropped():
    rows = [[float("nan"), 1.0], [1.0, float("inf")], [-1.0, 1.0], [1.0, 0.0]]
    rows += [["a", 1.0], [None, 1.0], [True, 1.0], [1.0], "zz"]
    rows += [[2.0, 1.0]] * MIN_ERRORS_FOR_BAND
    b = ComponentBias.from_dict({"base": rows, "other": [[1.0, 1.0]]})
    assert len(b.to_dict()["base"]) == MIN_ERRORS_FOR_BAND
    assert b.correction("base") == 2.0
    assert "other" not in b.to_dict()


# --- base-load band from the backtest spread -------------------------------
from custom_components.alpha_ems_manager.ems.forecast.backtest import (  # noqa: E402
    SPREAD_CAP,
    BacktestDay,
    base_error_spread,
)


def _noisy_days(n: int, noise: float = 0.2, seed: int = 3) -> list[BacktestDay]:
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        scale = np.repeat(1.0 + noise * rng.standard_normal(4), 24)
        base = tuple(float(v) for v in 0.1 * np.clip(scale, 0.1, None))
        out.append(BacktestDay(date(2026, 1, 1) + timedelta(days=i), base))
    return out


def _band(spread):
    profile = np.full(96, 0.1)
    return compose_load(
        profile,
        0.0,
        None,
        np.full(96, 10.0),
        np.full(96, 1.0),
        _START,
        _START,
        _TZ,
        base_spread=spread,
    )[0]


def test_spread_needs_fourteen_scored_days() -> None:
    assert base_error_spread(_noisy_days(14)) is None  # 13 scored
    assert base_error_spread(_noisy_days(15)) is not None  # 14 scored


def test_base_band_is_ordered_with_enough_days_and_p50_is_unchanged() -> None:
    spread = base_error_spread(_noisy_days(30))
    assert spread is not None
    plain, wide = _band(None), _band(spread)
    assert wide.p50 == plain.p50  # the LP input is identical
    assert plain.p10 == plain.p50 == plain.p90  # fewer days: today's band
    assert all(
        lo < mid < hi for lo, mid, hi in zip(wide.p10, wide.p50, wide.p90, strict=True)
    )


def test_base_band_is_finite_and_capped() -> None:
    spread = base_error_spread(_noisy_days(30, noise=5.0))
    assert spread is not None
    assert all(-SPREAD_CAP <= lo <= 0.0 <= hi <= SPREAD_CAP for lo, hi in spread)
    wide = _band([(-9.0, 9.0)] * 4)
    for lo, mid, hi in zip(wide.p10, wide.p50, wide.p90, strict=True):
        assert math.isfinite(lo) and math.isfinite(hi)
        assert lo == pytest.approx(mid * (1 - SPREAD_CAP))
        assert hi == pytest.approx(mid * (1 + SPREAD_CAP))
    assert _band([(float("nan"), 0.1)] * 4).p10 == _band(None).p10


def test_export_margin_stays_within_its_cap_with_a_very_wide_band() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer.scenarios import (
        export_uncertainty_margin,
    )

    wide = _band([(-9.0, 9.0)] * 4)
    out = export_uncertainty_margin(wide, wide, (0.30,) * 96, 0.02)
    assert all(0.0 <= m <= 0.02 for m in out)


# --- error_by_driver (#5127); all rows synthetic -----------------------------


def _drv(day, err, act=10.0, **kw):
    d = {
        "error_kwh": err,
        "actual_kwh": act,
        "airco_kwh": 0.0,
        "weekday": 1,
        "holiday": False,
        "absent": False,
        "outdoor_mean_c": 20.0,
    }
    d.update(kw)
    return {"date": day, "load_error_drivers": d}


def test_error_by_driver_splits_true_and_false_and_counts_add_up() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        error_by_driver,
    )

    rows = [
        _drv("2026-01-01", 5.0, airco_kwh=2.0),  # airco day, +50 %
        _drv("2026-01-02", -1.0, airco_kwh=1.0),
        _drv("2026-01-03", 1.0),
        _drv("2026-01-04", 1.0, absent=None),  # unknown absent
        {"date": "2026-01-05", "load_error_drivers": None},  # unscored
        _drv("2025-12-01", 9.0),  # outside a 5 day window
    ]
    out = error_by_driver(rows, 5)
    assert out["days"] == 5 and out["unscored_days"] == 1
    airco = out["by_driver"]["airco_active"]
    assert airco["true"] == {"days": 2, "bias_pct": 20.0, "wape_pct": 30.0}
    assert airco["false"]["days"] == 2 and airco["false"]["bias_pct"] == 10.0
    absent = out["by_driver"]["absent"]
    assert absent["unknown_days"] == 1
    for flag, g in out["by_driver"].items():
        assert (
            g["true"]["days"]
            + g["false"]["days"]
            + g["unknown_days"]
            + out["unscored_days"]
            == out["days"]
        ), flag
    assert "causal" in out["label"]


def test_error_by_driver_flags_weekend_heating_holiday_and_empty() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        error_by_driver,
    )

    rows = [
        _drv("2026-01-01", 1.0, weekday=6, holiday=True, outdoor_mean_c=5.0),
        _drv("2026-01-02", 1.0, outdoor_mean_c=16.0),
    ]
    g = error_by_driver(rows, 7)["by_driver"]
    assert g["weekend"]["true"]["days"] == 1
    assert g["holiday"]["true"]["days"] == 1
    assert g["heating_day"]["true"]["days"] == 1  # 16.0 is not below the base
    empty = error_by_driver([], 7)
    assert empty["days"] == 0 and empty["all"]["bias_pct"] is None
