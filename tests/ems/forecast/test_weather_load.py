"""Tests for ``ems.forecast.weather_load`` (invented values only)."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.forecast.weather_load import (
    weather_load_series,
)

TZ = ZoneInfo("Europe/Amsterdam")
ISSUED = datetime(2027, 1, 10, 0, 0, tzinfo=TZ)


class FakeSig:
    """Heating regime: load falls with T; ``cool`` makes it rise with T."""

    def __init__(self, status="learned", cool=False):
        self.status = status
        self.cool = cool

    def predict(self, temp_c: float) -> float:
        if self.cool:
            return 10.0 + 0.8 * max(temp_c - 20.0, 0.0)
        return 10.0 + 1.5 * max(18.0 - temp_c, 0.0)


def _profile():
    # Non-flat invented shape: 0.1 .. 0.4 kWh per quarter.
    return np.array([0.1 + 0.1 * (s % 4) for s in range(96)])


def _run(sig, temps, start, profile=None, sigma=0.0, **kw):
    temps = np.asarray(temps, dtype=float)
    return weather_load_series(
        sig,
        _profile() if profile is None else profile,
        temps,
        np.full(temps.shape, sigma),
        ISSUED,
        start,
        TZ,
        **kw,
    )


def _day(start, hours=24, temp=5.0):
    return np.full(hours * 4, temp)


def test_cold_raises_load():
    start = datetime(2027, 1, 11, tzinfo=TZ)
    cold, _ = _run(FakeSig(), _day(start, temp=0.0), start)
    mild, _ = _run(FakeSig(), _day(start, temp=10.0), start)
    assert sum(cold.p50) > sum(mild.p50)


@pytest.mark.parametrize("cool", [False, True])
def test_load_percentiles_monotone(cool):
    start = datetime(2027, 1, 11, tzinfo=TZ)
    temps = _day(start, temp=25.0 if cool else 2.0)
    series, status = _run(FakeSig(cool=cool), temps, start, sigma=2.0)
    assert status == "ok"
    assert all(
        a <= b <= c for a, b, c in zip(series.p10, series.p50, series.p90, strict=True)
    )
    assert sum(series.p90) > sum(series.p10)


def test_day_sum_matches_signature():
    start = datetime(2027, 1, 11, tzinfo=TZ)
    series, status = _run(FakeSig(), _day(start, temp=3.0), start, sigma=1.0)
    assert status == "ok"
    assert len(series.p50) == 96
    assert sum(series.p50) == pytest.approx(FakeSig().predict(3.0), abs=1e-9)


def test_partial_day_scaled_by_weight_mass():
    profile = _profile()
    # Start 12:00 day 1 (48 quarters), then 6 h of day 2 (24 quarters).
    start = datetime(2027, 1, 11, 12, 0, tzinfo=TZ)
    temps = np.concatenate([np.full(48, 0.0), np.full(24, 10.0)])
    series, _ = _run(FakeSig(), temps, start, profile=profile)
    full = profile.sum()
    day1 = FakeSig().predict(0.0) * profile[48:].sum() / full
    day2 = FakeSig().predict(10.0) * profile[:24].sum() / full
    assert sum(series.p50[:48]) == pytest.approx(day1, abs=1e-9)
    assert sum(series.p50[48:]) == pytest.approx(day2, abs=1e-9)
    assert series.p50[0] == pytest.approx(FakeSig().predict(0.0) * profile[48] / full)


def test_default_signature_identity():
    start = datetime(2027, 1, 11, 6, 0, tzinfo=TZ)
    profile = _profile()
    series, status = _run(FakeSig("default"), _day(start, 30), start, profile=profile)
    assert status == "default_signature"
    assert series.p10 == series.p50 == series.p90
    for i, value in enumerate(series.p50):
        local = (start + timedelta(minutes=15 * i)).astimezone(TZ)
        assert value == profile[local.hour * 4 + local.minute // 15]


def test_nan_slots_filled_with_mean():
    profile = _profile()
    profile[10:20] = np.nan
    mean = np.nanmean(profile)
    start = datetime(2027, 1, 11, tzinfo=TZ)
    series, status = _run(FakeSig(), _day(start, temp=3.0), start, profile=profile)
    assert status == "ok"
    assert not any(np.isnan(v) for v in series.p50 + series.p10 + series.p90)
    assert sum(series.p50) == pytest.approx(FakeSig().predict(3.0), abs=1e-9)
    default, _ = _run(FakeSig("default"), _day(start), start, profile=profile)
    assert default.p50[10] == pytest.approx(mean)


def test_zero_mass_profile_flat():
    start = datetime(2027, 1, 11, tzinfo=TZ)
    series, status = _run(FakeSig(), _day(start), start, profile=np.zeros(96))
    assert status == "flat_profile"
    assert len(set(series.p50)) == 1
    assert sum(series.p50) == pytest.approx(FakeSig().predict(5.0), abs=1e-9)


def test_input_shape_errors():
    start = datetime(2027, 1, 11, tzinfo=TZ)
    sig, prof = FakeSig(), _profile()
    with pytest.raises(ValueError, match="equal length"):
        weather_load_series(sig, prof, np.ones(8), np.ones(7), ISSUED, start, TZ)
    with pytest.raises(ValueError, match="shape"):
        weather_load_series(sig, np.ones(95), np.ones(8), np.ones(8), ISSUED, start, TZ)
    bad = prof.copy()
    bad[3] = -0.1
    with pytest.raises(ValueError, match="negative"):
        weather_load_series(sig, bad, np.ones(8), np.ones(8), ISSUED, start, TZ)
    with pytest.raises(ValueError, match="empty"):
        weather_load_series(sig, prof, np.ones(0), np.ones(0), ISSUED, start, TZ)
    with pytest.raises(ValueError, match="no filled slot"):
        weather_load_series(
            FakeSig("default"),
            np.full(96, np.nan),
            np.ones(4),
            np.ones(4),
            ISSUED,
            start,
            TZ,
        )


@pytest.mark.parametrize(
    ("day", "quarters"), [((2027, 3, 28), 92), ((2027, 10, 31), 100)]
)
def test_dst_day_lengths(day, quarters):
    start = datetime(*day, tzinfo=TZ)
    series, status = _run(FakeSig(), np.full(quarters, 4.0), start)
    assert status == "ok"
    assert len(series.p50) == quarters
    assert sum(series.p50) == pytest.approx(FakeSig().predict(4.0), abs=1e-9)


def test_sparse_profile_flat_fallback():
    profile = np.full(96, np.nan)
    profile[:47] = 0.2 + 0.01 * np.arange(47)
    start = datetime(2027, 1, 11, tzinfo=TZ)
    series, status = _run(FakeSig(), _day(start), start, profile=profile)
    assert status == "flat_profile"
    assert len(set(series.p50)) == 1
    assert sum(series.p50) == pytest.approx(FakeSig().predict(5.0), abs=1e-9)


def test_load_bands_use_learned_sigma():
    start = ISSUED
    temps = [5.0] * 96
    base, _ = _run(FakeSig(), temps, start, sigma=1.0)
    table = ((0.0, 4.0), (96.0, 4.0))
    wide, _ = _run(FakeSig(), temps, start, sigma=1.0, sigma_table=table)
    narrow, _ = _run(FakeSig(), temps, start, sigma=1.0, sigma_table=((0.0, 0.5),))
    assert wide.p50 == base.p50 == narrow.p50
    day = sum(wide.p90) - sum(wide.p10)
    assert day > sum(base.p90) - sum(base.p10) > sum(narrow.p90) - sum(narrow.p10)
    # Default (no table) is unchanged by the new argument.
    again, _ = _run(FakeSig(), temps, start, sigma=1.0, sigma_table=None)
    assert again == base


def test_weights_none_is_identical_to_before():
    temps = np.full(96, 5.0)
    a, sa = _run(FakeSig(), temps, ISSUED)
    b, sb = _run(FakeSig(), temps, ISSUED, weights=None)
    assert a == b and sa == sb


def test_weights_replace_profile_shape_and_keep_day_total():
    temps = np.full(96, 5.0)
    series, _ = _run(FakeSig(), temps, ISSUED, weights=np.ones(96))
    assert series.p50 == pytest.approx([series.p50[0]] * 96)
    assert sum(series.p50) == pytest.approx(10.0 + 1.5 * 13.0)


@pytest.mark.parametrize(
    "bad", [np.ones(95), np.ones((96, 1)), -np.ones(96), np.full(96, np.nan)]
)
def test_bad_weights_raise(bad):
    with pytest.raises(ValueError, match="weights"):
        _run(FakeSig(), np.full(96, 5.0), ISSUED, weights=bad)
