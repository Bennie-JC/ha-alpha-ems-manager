from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from twin.forecast import load_forecast, pv_forecast
from twin.realdata import PVParams, load_price_snapshot, load_weather_snapshot, pv_from_irradiance

FIX = Path(__file__).parent / "fixtures"


def test_price_snapshot_hourly_repeat_then_quarter_hours():
    s = load_price_snapshot(FIX / "prices_snapshot.csv")
    assert len(s) == 4 * 4 + 4  # four hourly rows -> 16 quarters, then 4 quarter rows
    assert s.index[0] == pd.Timestamp("2025-09-30 20:00", tz="UTC")
    assert s.iloc[:4].tolist() == pytest.approx([0.100] * 4)  # EUR/MWh -> EUR/kWh, repeated
    assert s.iloc[12:16].tolist() == pytest.approx([0.130] * 4)
    assert s.iloc[16:].tolist() == pytest.approx([0.140, 0.150, -0.020, 0.160])  # 900 s data as is
    assert s.attrs["filled_quarters"] == 0
    assert (s.index.to_series().diff().dropna() == pd.Timedelta("15min")).all()


def test_price_snapshot_fills_missing_day_from_previous_day_and_limits(tmp_path):
    t = pd.date_range("2025-01-01", periods=24 * 4, freq="1h", tz="UTC")
    t = t.delete(slice(30, 54))  # a whole day missing inside the data
    df = pd.DataFrame({"timestamp_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "price_eur_mwh": np.arange(len(t), dtype=float)})
    p = tmp_path / "p.csv"
    df.to_csv(p, index=False)
    s = load_price_snapshot(p)
    assert s.attrs["filled_quarters"] > 0 and not s.isna().any()
    gap_start = pd.Timestamp("2025-01-02 08:00", tz="UTC")
    assert s.loc[gap_start + pd.Timedelta(hours=3)] == s.loc[gap_start + pd.Timedelta(hours=3) - pd.Timedelta(days=1)]
    with pytest.raises(ValueError, match="gaps"):
        load_price_snapshot(p, max_filled_quarters=10)


def test_weather_snapshot_radiation_is_preceding_hour_mean():
    w = load_weather_snapshot(FIX / "weather_snapshot.csv")
    # value stamped 11:00 is the mean of 10:00-11:00, i.e. centred on 10:30
    assert w.loc["2025-06-01 10:30", "gti_wm2"] == pytest.approx(500.0)
    assert w.loc["2025-06-01 11:30", "gti_wm2"] == pytest.approx(1000.0)  # stamp 12:00
    assert w.loc["2025-06-01 12:30", "gti_wm2"] == pytest.approx(1000.0)  # stamp 13:00
    assert w.loc["2025-06-01 11:00", "gti_wm2"] == pytest.approx(750.0)  # between the two hour centres
    assert w.loc["2025-06-01 11:00", "temp_c"] == pytest.approx(17.0)  # instant value at its stamp
    assert (w.index.to_series().diff().dropna() == pd.Timedelta("15min")).all()


def test_pv_model_scales_with_kwp_clips_and_derates_when_hot():
    cool = pv_from_irradiance([1000.0], [10.0])[0]
    hot = pv_from_irradiance([1000.0], [35.0])[0]
    assert hot < cool <= 5.0
    assert cool == pytest.approx(5.0 * 0.86 * (1 - 0.0035 * (10 + 30 - 25)))
    assert pv_from_irradiance([1000.0], [10.0], PVParams(kwp=10.0))[0] == pytest.approx(2 * cool)
    assert pv_from_irradiance([0.0], [10.0])[0] == 0.0
    assert pv_from_irradiance([5000.0], [-20.0])[0] == 5.0  # clipped at kWp


def _two_week_load(days, pattern):
    idx = pd.date_range("2025-03-03", periods=days * 96, freq="15min", tz="Europe/Amsterdam")  # Monday
    day = np.repeat(np.arange(days), 96)
    return pd.Series([pattern(d) for d in day], index=idx, dtype=float)


def test_load_forecast_learns_day_type_and_uses_only_the_past():
    load = _two_week_load(28, lambda d: 2.0 if d % 7 >= 5 else 1.0)
    fc = load_forecast(load)
    # day 21 is a Monday: 3 weekdays-weeks of history -> weekday level; day 26 a Saturday
    assert fc[21 * 96 + 10] == pytest.approx(1.0)
    assert fc[26 * 96 + 10] == pytest.approx(2.0)
    # nothing from day 21 or later may influence day 21's forecast
    changed = load.copy()
    changed.iloc[21 * 96 :] = 50.0
    fc2 = load_forecast(changed)
    np.testing.assert_allclose(fc2[: 22 * 96][: 21 * 96 + 96], fc[: 21 * 96 + 96])
    assert not np.allclose(fc2[22 * 96 :], fc[22 * 96 :])  # but later days do learn from it


def test_load_forecast_window_weights():
    # 40 days of 1.0 followed by a level shift: the 7-day window (weight .35) reacts first
    load = _two_week_load(50, lambda d: 1.0 if d < 40 else 3.0)
    fc = load_forecast(load)
    d = 44  # 4 shifted days in the 7d window, a few in the others
    pooled = fc[d * 96 + 5]
    assert 1.0 < pooled < 3.0


def test_pv_forecast_is_seeded_banded_and_bias_works():
    pv = np.tile(np.concatenate([np.zeros(32), np.linspace(0.5, 4.0, 32), np.linspace(4.0, 0.5, 32)]), 30)
    f, p10, p90 = pv_forecast(pv, 5.0, seed=1)
    f2, _, _ = pv_forecast(pv, 5.0, seed=1)
    np.testing.assert_array_equal(f, f2)
    assert (p10 <= f + 1e-12).all() and (f <= p90 + 1e-12).all() and (f <= 5.0).all()
    assert (f[pv == 0] == 0).all()
    low, _, _ = pv_forecast(pv, 5.0, seed=1, bias=-0.3)
    assert low.sum() < f.sum()
    assert not np.array_equal(f, pv_forecast(pv, 5.0, seed=2)[0])
