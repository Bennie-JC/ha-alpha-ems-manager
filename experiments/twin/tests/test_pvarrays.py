"""PV per array (orientation) and the shared hybrid-inverter AC limit."""

import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from twin import private_run
from twin.battery import BatteryParams
from twin.calibration import load_calibration
from twin.forecast import fit_hourly_bias_correction, pv_issue_forecast, smooth_pv
from twin.frame import DT_H
from twin.pvarray import PVArray, parse_pv_array, parse_pv_arrays, poa_irradiance, solar_position
from twin.realdata import PVParams, build_nl_real, latest_snapshot, load_weather_snapshot, pv_from_irradiance
from twin.simulator import Info, _Data, simulate
from twin.strategies import NoBattery, SelfConsumption, Strategy, solve_schedule
from twin.tariff import TariffParams

PINNED_SELF_CONSUMPTION_TOTAL = -1.1113104020097042  # re-pinned for the neutral 10 kWh / 4 kWp defaults
SOUTH = PVArray("south", 6.0, 180.0, 35.0)
EAST_WEST = (PVArray("east", 3.6, 90.0, 30.0), PVArray("west", 2.4, 270.0, 30.0))


@pytest.fixture(scope="module")
def wx2025():
    wx = load_weather_snapshot(latest_snapshot("weather"))
    return wx[(wx.index >= "2025-01-01") & (wx.index < "2026-01-01")]


def clear_day(date="2025-06-21"):
    idx = pd.date_range(f"{date} 00:00", periods=96, freq="15min", tz="UTC")
    cosz = solar_position(idx)[0]
    return idx, np.where(cosz > 0, 950.0 * np.clip(cosz, 0, 1) ** 1.15, 0.0), cosz


# ---------------------------------------------------------------- parsing
def test_parse_pv_array_and_validation():
    assert parse_pv_array("east:3.6:90:30") == PVArray("east", 3.6, 90.0, 30.0)
    for bad in ("east:3.6:90", "east:x:90:30", "east:-1:90:30", "east:3:400:30", "east:3:90:120", "ea st:3:90:30"):
        with pytest.raises(ValueError):
            parse_pv_array(bad)
    with pytest.raises(ValueError, match="unique"):
        parse_pv_arrays(["a:1:90:30", "a:2:270:30"])


# ---------------------------------------------------------------- transposition
def test_east_peaks_before_noon_and_west_after():
    idx, ghi, cosz = clear_day()
    east = poa_irradiance(ghi, idx, 90, 30)
    west = poa_irradiance(ghi, idx, 270, 30)
    south = poa_irradiance(ghi, idx, 180, 30)
    noon = idx[int(np.argmax(cosz))]
    assert idx[int(np.argmax(east))] < noon - pd.Timedelta(hours=1)
    assert idx[int(np.argmax(west))] > noon + pd.Timedelta(hours=1)
    assert abs((idx[int(np.argmax(south))] - noon) / pd.Timedelta(hours=1)) < 0.5
    # mirror symmetry about solar noon: the energy of east and west is about equal
    assert east.sum() == pytest.approx(west.sum(), rel=0.08)


def test_daily_poa_is_physically_bounded(wx2025):
    ghi, idx = wx2025["ghi_wm2"].to_numpy(), wx2025.index
    day = idx.tz_convert("Europe/Amsterdam").strftime("%Y-%m-%d")
    ghi_day = pd.Series(ghi / 4000, index=day).groupby(level=0).sum()  # kWh/m2
    for az, tilt in ((90, 30), (180, 35), (270, 30), (180, 60)):
        poa_day = pd.Series(poa_irradiance(ghi, idx, az, tilt) / 4000, index=day).groupby(level=0).sum()
        assert poa_day.max() <= 10.0  # clear June day in NL: GHI ~8, tilted a bit more
        assert (poa_day <= 3.2 * ghi_day + 0.2).all()  # low winter sun on a steep south plane
        assert (poa_day >= 0).all()


def test_poa_is_zero_at_night_and_flat_plane_returns_ghi(wx2025):
    ghi, idx = wx2025["ghi_wm2"].to_numpy(), wx2025.index
    flat = poa_irradiance(ghi, idx, 180, 0.0)
    assert flat.sum() == pytest.approx(ghi.sum(), rel=0.01)  # tilt 0 = horizontal
    assert (poa_irradiance(np.zeros(len(idx)), idx, 180, 30) == 0).all()


def test_south_35_matches_the_snapshots_tilted_irradiance(wx2025):
    poa = poa_irradiance(wx2025["ghi_wm2"].to_numpy(), wx2025.index, 180, 35)
    assert poa.sum() / wx2025["gti_wm2"].sum() == pytest.approx(1.0, abs=0.04)


def test_east_west_shifts_pv_out_of_the_midday(wx2025):
    h = wx2025.index.tz_convert("Europe/Amsterdam").hour
    t = wx2025["temp_c"].to_numpy()

    def share(arrs):
        pv = sum(
            pv_from_irradiance(poa_irradiance(wx2025["ghi_wm2"].to_numpy(), wx2025.index, a.azimuth_deg, a.tilt_deg), t,
                               PVParams(kwp=a.kwp)) for a in arrs
        )
        return pv[h < 10].sum() / pv.sum(), pv[h >= 16].sum() / pv.sum()

    s_before, s_after = share([SOUTH])
    ew_before, ew_after = share(EAST_WEST)
    assert ew_before > s_before and ew_after > s_after


# ---------------------------------------------------------------- frame / compatibility
@pytest.fixture(scope="module")
def frame_single():
    return build_nl_real(pv=PVParams(kwp=6.0)).loc["2025-04-01":"2025-04-30"]


def test_without_arrays_the_old_snapshot_model_is_unchanged(frame_single):
    wx = load_weather_snapshot(latest_snapshot("weather")).reindex(frame_single.index.tz_convert("UTC"))
    expect = pv_from_irradiance(wx["gti_wm2"], wx["temp_c"], PVParams(kwp=6.0))
    assert np.allclose(frame_single["pv_kw"].to_numpy(), expect)
    assert "arrays" not in frame_single.attrs["pv_forecast"]
    assert not [c for c in frame_single.columns if c.startswith("pvarr_")]


def test_single_array_run_results_are_pinned(week, battery, tariff):
    """Numbers of the pre-array code on the synthetic summer week (guards backward compatibility)."""
    res = simulate(week, tariff, battery, SelfConsumption())
    assert res.summary["curtailed_kwh"] == 0.0
    assert res.summary["total_cost_eur"] == pytest.approx(PINNED_SELF_CONSUMPTION_TOTAL, abs=1e-6)


def test_arrays_frame_sums_arrays_and_respects_kwp():
    df = build_nl_real(pv_arrays=EAST_WEST).loc["2025-06-01":"2025-06-30"]
    cols = [a.column for a in EAST_WEST]
    assert np.allclose(df["pv_kw"], df[cols].sum(axis=1))
    for a in EAST_WEST:
        assert 0 < df[a.column].max() <= a.kwp
    assert len(df.attrs["pv_forecast"]["arrays"]) == 2
    assert "pv_day_ahead_daily_mape_pct" in df.attrs["forecast_quality"]


def test_arrays_from_calibration_and_flag_precedence(tmp_path):
    cfg = {"pv_arrays": [{"name": "a", "kwp": 2.0, "azimuth_deg": 180, "tilt_deg": 30}],
           "battery": {"inverter_ac_kw": 5.0}}
    path = tmp_path / "cal.json"
    path.write_text(json.dumps(cfg))
    cal = load_calibration(path)
    assert cal.pv_arrays == (PVArray("a", 2.0, 180.0, 30.0),)
    assert replace(BatteryParams(), **cal.battery).inverter_ac_kw == 5.0
    df = build_nl_real(calibration=cal).loc["2025-06-01":"2025-06-07"]
    assert "pvarr_a_kw" in df.columns
    df2 = build_nl_real(calibration=cal, pv_arrays=["b:1:90:30"]).loc["2025-06-01":"2025-06-07"]
    assert "pvarr_b_kw" in df2.columns and "pvarr_a_kw" not in df2.columns
    with pytest.raises(ValueError):
        (tmp_path / "bad.json").write_text(json.dumps({"pv_arrays": [{"name": "a", "kwp": -1, "azimuth_deg": 1, "tilt_deg": 1}]}))
        load_calibration(tmp_path / "bad.json")


# ---------------------------------------------------------------- forecast per array
def test_array_forecast_is_bounded_and_noise_grows_with_lead():
    df = build_nl_real(pv_arrays=EAST_WEST).loc["2025-06-01":"2025-06-20"]
    d = _Data(df, TariffParams.scenario("2027"))
    near, far = [], []
    for step in range(96, 96 * 15, 24):
        fc = Info(d, step, df.index[step]).forecasts(96)
        assert (fc["pv_forecast_kw"] <= 6.0 + 1e-9).all() and (fc["pv_forecast_kw"] >= 0).all()
        assert (fc["pv_p10_kw"] <= fc["pv_forecast_kw"] + 1e-9).all() and (fc["pv_p90_kw"] >= fc["pv_forecast_kw"] - 1e-9).all()
        act = df["pv_kw"].to_numpy()[step : step + 96]
        ratio = np.abs(np.log((fc["pv_forecast_kw"].to_numpy() + 0.05) / (act + 0.05)))
        sun = act > 1.0
        near.append(ratio[:8][sun[:8]]), far.append(ratio[48:][sun[48:]])
    assert np.concatenate(far).mean() > np.concatenate(near).mean()


def test_array_errors_are_correlated_but_not_identical():
    from twin.forecast import STREAM_PV, STREAM_PV_ARRAY, issue_z

    k, day_rel = np.arange(96), np.zeros(96, int)
    zs = [issue_z(42, s, b, 0, k, day_rel) for b in range(300) for s in (STREAM_PV, STREAM_PV_ARRAY)]
    zc, zo = np.array(zs[0::2]).ravel(), np.array(zs[1::2]).ravel()
    za = np.sqrt(0.7) * zc + np.sqrt(0.3) * zo
    assert np.corrcoef(za, zc)[0, 1] > 0.7  # shares the common field
    assert abs(np.corrcoef(zo, zc)[0, 1]) < 0.1  # own field is independent of it
    assert 0.85 < za.std() < 1.15  # unit variance is preserved


def test_one_array_forecast_equals_the_legacy_single_array_forecast():
    df = build_nl_real(pv_arrays=[SOUTH]).loc["2025-06-01":"2025-06-10"]
    d = _Data(df, TariffParams.scenario("2027"))
    step = 96 * 3 + 40
    fc = Info(d, step, df.index[step]).forecasts(96)
    m = df.attrs["pv_forecast"]
    pv = df["pv_kw"].to_numpy()
    from twin.forecast import STREAM_PV, issue_z

    lay = d.layout
    k = np.arange(len(fc))
    z = issue_z(m["seed"], STREAM_PV, lay.block[step], int(lay.offset[step]), k, lay.day[step : step + len(fc)] - lay.issue_day[step])
    exp, _, _ = pv_issue_forecast(pv[step : step + len(fc)], smooth_pv(pv)[step : step + len(fc)], z, (lay.offset[step] + k) * DT_H, 6.0, 0.0, 1.0, m["shape_mix"])
    assert np.allclose(fc["pv_forecast_kw"], exp)


def test_forecast_is_deterministic_per_issue_and_independent_of_the_future_window():
    df = build_nl_real(pv_arrays=EAST_WEST).loc["2025-06-01":"2025-06-10"]
    short = df.loc[:"2025-06-05"]
    step = 96 * 3 + 10
    a = Info(_Data(df, TariffParams.scenario("2027")), step, df.index[step]).forecasts(48)
    b = Info(_Data(short, TariffParams.scenario("2027")), step, short.index[step]).forecasts(48)
    assert np.allclose(a["pv_forecast_kw"], b["pv_forecast_kw"])


def test_bias_correction_fit_on_synthetic_data():
    rng = np.random.default_rng(0)
    n = 96 * 60
    hours = np.tile(np.repeat(np.arange(24), 4), 60)
    fc = np.where((hours >= 6) & (hours <= 18), rng.uniform(0.5, 2.0, n), 0.0)
    true = np.where(hours == 10, 1.3, np.where(hours == 15, 0.7, 1.0))
    fit = fit_hourly_bias_correction(fc * true * rng.normal(1, 0.02, n), fc, hours)
    assert fit[10] == pytest.approx(1.3, abs=0.03) and fit[15] == pytest.approx(0.7, abs=0.03)
    assert fit[12] == pytest.approx(1.0, abs=0.03)
    assert fit[2] == 1.0 and fit[22] == 1.0  # no daylight samples: neutral
    assert (fit_hourly_bias_correction(fc * 5, fc, hours) <= 2.0).all()  # clipped
    assert fit_hourly_bias_correction(fc[:10] * 2, fc[:10], hours[:10]).tolist() == [1.0] * 24  # too few samples


def test_bias_correction_is_applied_per_array_and_hour():
    corr = np.ones(24)
    corr[10] = 0.5
    base = build_nl_real(pv_arrays=EAST_WEST).loc["2025-06-01":"2025-06-07"]
    fixed = build_nl_real(pv_arrays=EAST_WEST, pv_bias_corr={"east": corr}).loc["2025-06-01":"2025-06-07"]
    t = TariffParams.scenario("2027")
    step = 96 * 2 + 8 * 4  # 08:00 local: the horizon covers 10:00
    fa = Info(_Data(base, t), step, base.index[step]).forecasts(24)
    fb = Info(_Data(fixed, t), step, fixed.index[step]).forecasts(24)
    h = fa.index.hour
    assert np.allclose(fa["pv_forecast_kw"][h != 10], fb["pv_forecast_kw"][h != 10])
    assert (fb["pv_forecast_kw"][h == 10] < fa["pv_forecast_kw"][h == 10]).all()


# ---------------------------------------------------------------- shared AC limit: simulator
class Erratic(Strategy):
    name = "erratic"

    def __init__(self, seed=0):
        self.rng = np.random.default_rng(seed)

    def decide(self, state, info):
        return float(self.rng.uniform(-12, 12))


def _port(steps):
    return steps["pv_kw"] - steps["curtailed_kw"] - steps["battery_kw"]


@pytest.mark.parametrize("limit", [2.0, 5.0])
@pytest.mark.parametrize("make", [SelfConsumption, Erratic])
def test_ac_port_never_exceeds_the_limit_and_balance_holds(week, tariff, limit, make):
    b = BatteryParams(inverter_ac_kw=limit)
    res = simulate(week, tariff, b, make())
    s = res.steps
    assert (_port(s).abs() <= limit + 1e-9).all()
    bal = s["import_kw"] - s["export_kw"] - (s["load_kw"] + 0.04 - (s["pv_kw"] - s["curtailed_kw"]) + s["battery_kw"])
    assert bal.abs().max() < 1e-9
    assert res.summary["curtailed_kwh"] == pytest.approx(s["curtailed_kw"].sum() * DT_H)
    # degradation stays on the DC discharged basis, counted once
    assert res.summary["degradation_eur"] == pytest.approx(s["dc_discharged_kwh"].sum() * b.degradation_eur_kwh)


@pytest.mark.parametrize("make", [SelfConsumption, Erratic])
def test_clipping_happens_only_when_needed(week, tariff, make):
    limit = 2.0
    s = simulate(week, tariff, BatteryParams(inverter_ac_kw=limit), make()).steps
    clipped = s["curtailed_kw"] > 1e-9
    assert clipped.any()
    # a curtailed step runs the port exactly at the limit, and never more PV is cut than the surplus
    assert np.allclose(_port(s)[clipped], limit)
    assert (s["curtailed_kw"] <= s["pv_kw"] + 1e-12).all()
    # a huge limit changes nothing against no limit at all
    huge = simulate(week, tariff, BatteryParams(inverter_ac_kw=1e6), make()).summary
    none = simulate(week, tariff, BatteryParams(), make()).summary
    assert huge == none and huge["curtailed_kwh"] == 0.0


def test_discharge_is_limited_to_the_room_pv_leaves(tariff):
    idx = pd.date_range("2025-06-02", periods=8, freq="15min", tz="Europe/Amsterdam")
    df = pd.DataFrame({"load_kw": 8.0, "pv_kw": [0, 0, 1, 1, 4, 4, 6, 6.0], "spot_eur_kwh": 0.1}, index=idx)

    class Max(Strategy):
        name = "max"

        def decide(self, state, info):
            return -10.0

    s = simulate(df, tariff, BatteryParams(inverter_ac_kw=3.0, initial_soc_frac=1.0), Max()).steps
    assert (-s["battery_kw"]).round(6).tolist() == [3.0, 3.0, 2.0, 2.0, 0.0, 0.0, 0.0, 0.0]
    assert s["curtailed_kw"].round(6).tolist() == [0, 0, 0, 0, 1.0, 1.0, 3.0, 3.0]


def test_no_battery_is_not_limited(week, tariff):
    res = simulate(week, tariff, BatteryParams(inverter_ac_kw=0.5), NoBattery())
    assert res.summary["curtailed_kwh"] == 0.0


def test_inverter_limit_must_be_positive():
    with pytest.raises(ValueError):
        BatteryParams(inverter_ac_kw=0.0)


# ---------------------------------------------------------------- shared AC limit: LP
def _lp_inputs(week):
    w = week.iloc[:192]
    t = TariffParams.scenario("2027")
    spot = w["spot_eur_kwh"].to_numpy()
    return (w["load_kw"].to_numpy(), w["pv_kw"].to_numpy(), np.asarray(t.import_price(spot)), np.asarray(t.export_price(spot)),
            w.index.tz_localize(None).year.to_numpy(), t)


@pytest.mark.parametrize("limit", [1.0, 1.25])
def test_lp_respects_the_ac_limit_both_directions(week, limit):
    load, pv, pi, pe, years, t = _lp_inputs(week)
    b = BatteryParams(capacity_kwh=3.0, inverter_ac_kw=limit)  # small: PV above the limit cannot all be stored
    c, d, info = solve_schedule(load, pv, pi, pe, years, b.initial_soc_kwh, b, t)
    cur = info["curtailed"]
    port = pv - cur - c + d
    assert (np.abs(port) <= limit + 1e-6).all()
    assert (cur >= -1e-9).all() and (cur <= pv + 1e-9).all()
    assert (cur > 1e-6).any()  # the summer week has PV above the limit
    # clipping only when needed: wherever PV is cut the port sits at the limit
    assert ((port >= limit - 1e-6) | (pe <= 0) | (cur <= 1e-6)).all()
    _, _, free = solve_schedule(load, pv, pi, pe, years, b.initial_soc_kwh, replace(b, inverter_ac_kw=None), t)
    assert info["objective"] >= free["objective"] - 1e-6  # a constraint cannot make it cheaper
    _, _, huge = solve_schedule(load, pv, pi, pe, years, b.initial_soc_kwh, replace(b, inverter_ac_kw=1e4), t)
    assert huge["objective"] == pytest.approx(free["objective"], abs=1e-6)


def test_lp_grid_charging_is_capped_when_pv_is_zero():
    n = 8
    load, pv = np.full(n, 0.2), np.zeros(n)
    pi, pe = np.array([0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]), np.zeros(n)
    b = BatteryParams(inverter_ac_kw=2.0, soc_min_frac=0.0, initial_soc_frac=0.0)
    c, d, _ = solve_schedule(load, pv, pi, pe, np.full(n, 2025), 0.0, b, TariffParams.scenario("2027"), terminal_soc=0.0)
    assert c.max() <= 2.0 + 1e-6 and d.max() <= 2.0 + 1e-6


def test_mpc_and_pf_plans_executed_by_the_simulator_stay_within_the_limit(week, tariff):
    from twin.strategies import MPC, PerfectForesightLP

    w = week.iloc[: 96 * 2]
    b = BatteryParams(inverter_ac_kw=3.0)
    for strat in (PerfectForesightLP(w, tariff, b), ):
        res = simulate(w, tariff, b, strat)
        assert (_port(res.steps).abs() <= 3.0 + 1e-9).all()
    mpc = MPC(b, tariff, max_horizon_steps=48)
    wf = _with_forecasts(w)
    res = simulate(wf, tariff, b, mpc)
    assert (_port(res.steps).abs() <= 3.0 + 1e-9).all()
    assert mpc.diagnostics["failures"] == 0


def _with_forecasts(w):
    from twin.forecast import load_forecast

    df = w.copy()
    df["pv_forecast_kw"], df["pv_p10_kw"], df["pv_p90_kw"] = df["pv_kw"], df["pv_kw"], df["pv_kw"]
    df["load_forecast_kw"] = load_forecast(df["load_kw"], fallback_kw=0.4)
    return df


# ---------------------------------------------------------------- private run
def test_private_run_records_only_kwp_per_array_and_the_limit(tmp_path):
    from pathlib import Path

    fix = Path(__file__).parent / "fixtures" / "private_like"
    out = tmp_path / "o"
    args = ["--data", str(fix), "--out", str(out), "--strategies", "no_battery,self_consumption",
            "--pv-array", "eastx:2.5:90:31", "--pv-array", "westx:1.5:270:29", "--inverter-ac-kw", "4"]
    assert private_run.main(args) == 0
    text = (out / "results.json").read_text()
    meta = json.loads(text)["meta"]
    assert meta["pv_arrays_kwp"] == {"eastx": 2.5, "westx": 1.5}
    assert meta["battery"]["inverter_ac_kw"] == 4.0
    for secret in ("270", "azimuth", "tilt", "29", "31"):
        assert f'"{secret}"' not in text  # orientation is never written out
    assert "azimuth" not in text and "tilt" not in text
