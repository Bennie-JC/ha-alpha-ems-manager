from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from twin.forecast import ISSUE_STEPS, load_forecast, pv_forecast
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


def test_load_forecast_is_causal_with_one_day_lag():
    """A decision on day D-1 for day D must not see ANY actual of day D-1."""
    base = _two_week_load(28, lambda d: 2.0 if d % 7 >= 5 else 1.0)  # day 0 is a Monday
    changed = base.copy()
    changed.iloc[21 * 96 : 22 * 96] = 50.0  # only day 21 (Monday) differs
    day22 = slice(22 * 96, 23 * 96)  # Tuesday, forecast during day 21
    assert np.allclose(load_forecast(changed)[day22], load_forecast(base)[day22])  # day 21 not visible
    day23 = slice(23 * 96, 24 * 96)  # Wednesday: day 21 is now >= 1 day old
    assert not np.allclose(load_forecast(changed)[day23], load_forecast(base)[day23])
    # the old (lag 1) behaviour leaked day D-1 into day D
    assert not np.allclose(load_forecast(changed, lag_days=1)[day22], load_forecast(base, lag_days=1)[day22])


def test_error_sigma_grows_with_lead_and_scale():
    from twin.forecast import error_sigma

    s = error_sigma([0, 6, 12, 24, 48])
    assert np.all(np.diff(s) >= 0) and s[0] < s[-1] and s[-1] == pytest.approx(s[-2])
    assert error_sigma(24, scale=1.5) == pytest.approx(1.5 * error_sigma(24))


def test_issue_noise_is_reproducible_and_independent_between_issues():
    from twin.forecast import issue_z

    k = np.arange(96)
    z1 = issue_z(42, 1, 1000, 0, k, k // 96)
    np.testing.assert_array_equal(z1, issue_z(42, 1, 1000, 0, k, k // 96))
    corr = [np.corrcoef(issue_z(42, 1, 1000 + b, 0, k, k // 96), z1)[0, 1] for b in range(1, 200)]
    assert abs(np.mean(corr)) < 0.1 and np.max(np.abs(corr)) < 0.9  # fresh draw per issue, not one shared field
    assert not np.allclose(issue_z(43, 1, 1000, 0, k, k // 96), z1)  # seeded
    assert not np.allclose(issue_z(42, 2, 1000, 0, k, k // 96), z1)  # separate PV/load streams


def test_pv_forecast_loses_shape_with_lead_and_shape_mix_can_be_switched_off():
    from twin.forecast import pv_issue_forecast, smooth_pv

    pv = np.tile(np.concatenate([np.zeros(30), [0, 4, 0, 4, 0, 4] * 6, np.zeros(30)]), 2)
    sm = smooth_pv(pv)
    z = np.zeros(len(pv))
    near = pv_issue_forecast(pv, sm, z, np.zeros(len(pv)), 5.0, 0.0, 1.0)[0]
    far = pv_issue_forecast(pv, sm, z, np.full(len(pv), 30.0), 5.0, 0.0, 1.0)[0]
    kept = pv_issue_forecast(pv, sm, z, np.full(len(pv), 30.0), 5.0, 0.0, 1.0, shape_mix=0.0)
    np.testing.assert_allclose(near, pv, atol=1e-9)  # at the issue the shape is exact
    np.testing.assert_allclose(far, 0.3 * pv + 0.7 * sm, atol=1e-9)  # only noise-free blend
    assert far.std() < 0.7 * near.std()  # the cloud flicker is (partly) gone
    np.testing.assert_allclose(kept[0], pv, atol=1e-9)


def test_default_day_ahead_errors_are_realistic_and_flags_keep_the_old_modes():
    from twin.forecast import load_daily_mape, load_day_ahead_mape, pv_day_ahead_mape
    from twin.realdata import build_nl_real, forecast_quality

    f = build_nl_real()
    for year in ("2024", "2025"):
        y = f.loc[year]
        pv_m = pv_day_ahead_mape(y["pv_kw"], 5.0)
        load_m = load_day_ahead_mape(y["load_kw"], y["load_forecast_kw"])
        assert 25 <= pv_m <= 35 and 25 <= load_m <= 35, (year, pv_m, load_m)
        assert pv_day_ahead_mape(y["pv_kw"], 5.0, scale=1.5) > 1.3 * pv_m
        assert load_day_ahead_mape(y["load_kw"], y["load_forecast_kw"], scale=1.5) > 1.3 * load_m
    assert forecast_quality(f.loc["2025"])["pv_day_ahead_daily_mape_pct"] == pytest.approx(pv_day_ahead_mape(f.loc["2025", "pv_kw"], 5.0), abs=0.06)
    old = build_nl_real(pv_error_mode="static", load_error_mode="static")
    assert "pv_forecast" not in old.attrs and "load_forecast" not in old.attrs
    assert load_daily_mape(old["load_kw"], old["load_forecast_kw"]) < 15  # step-2b noise-free load forecast


def test_info_forecasts_use_one_independent_draw_per_issue_and_slice_invariant_seeding():
    from twin.realdata import build_nl_real
    from twin.simulator import Info, _Data
    from twin.tariff import TariffParams

    full = build_nl_real()
    t = TariffParams.scenario("2027")
    d_full = _Data(full, t)
    wk = full.loc["2025-06-02":"2025-06-08"]
    d_wk = _Data(wk, t)
    i_full = full.index.get_loc(wk.index[40])
    a = Info(d_full, i_full, wk.index[40]).forecasts(96)
    b = Info(d_wk, 40, wk.index[40]).forecasts(96)
    for col in ("pv_forecast_kw", "load_forecast_kw", "pv_p90_kw"):  # same date -> same draw whatever the slice
        np.testing.assert_allclose(a[col].to_numpy(), b[col].to_numpy())
    # decisions inside one 6 h issue see the same errors, the next issue draws fresh ones
    lay = d_wk.layout
    s0 = int(np.flatnonzero(lay.offset == 0)[3])
    same = [Info(d_wk, s0 + n, wk.index[s0 + n]).forecasts(96)["load_forecast_kw"].to_numpy() for n in (0, 5)]
    z_same = np.log(same[0][10:60] / full["load_forecast_kw"].loc[wk.index[s0 + 10 : s0 + 60]].to_numpy())
    z_shift = np.log(same[1][5:55] / full["load_forecast_kw"].loc[wk.index[s0 + 10 : s0 + 60]].to_numpy())
    assert np.corrcoef(z_same, z_shift)[0, 1] > 0.95  # same issue, same noise at the same targets
    nxt = Info(d_wk, s0 + ISSUE_STEPS, wk.index[s0 + ISSUE_STEPS]).forecasts(96)["load_forecast_kw"].to_numpy()
    z_next = np.log(nxt[:50] / full["load_forecast_kw"].loc[wk.index[s0 + ISSUE_STEPS : s0 + ISSUE_STEPS + 50]].to_numpy())
    z_old = np.log(same[0][ISSUE_STEPS : ISSUE_STEPS + 50] / full["load_forecast_kw"].loc[wk.index[s0 + ISSUE_STEPS : s0 + ISSUE_STEPS + 50]].to_numpy())
    assert abs(np.corrcoef(z_next, z_old)[0, 1]) < 0.9  # a new issue is not the old noise again
