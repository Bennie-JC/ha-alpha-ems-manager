"""Group-meter analysis on SYNTHETIC data only: resampling, energy, anonymisation, guard, inference."""

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from twin import group_meters as gm
from twin import private_groups as pg
from twin.private_run import check_output

FIX = Path(__file__).parent / "fixtures" / "private_like" / "ha_history" / "ha-history-synthetic.csv"
T0 = pd.Timestamp("2025-03-01", tz="UTC").timestamp()


def write_csv(path, rows):
    lines = ["entity_id,state,last_changed"] + [f"{e},{s},{t}" for e, s, t in rows]
    path.write_text("\n".join(lines) + "\n")
    return path


def test_resample_step_function_and_gap():
    t = np.array([T0, T0 + 1800, T0 + 1800 + 3 * 3600])  # 30 min at 100 W, then a 3 h gap
    w = np.array([100.0, 300.0, 50.0])
    q = gm.resample_quarters(t, w, T0, 16)
    assert q[:2] == pytest.approx([100.0, 100.0])
    assert np.isnan(q[2:]).all()  # state of 300 W is not held across the 3 h gap
    # a step inside a quarter is time-weighted: 5 min at 100 W, 10 min at 400 W
    q2 = gm.resample_quarters(np.array([T0, T0 + 300, T0 + 900]), np.array([100.0, 400.0, 0.0]), T0, 1)
    assert q2[0] == pytest.approx((100 * 300 + 400 * 600) / 900)


def test_hold_exactly_two_hours_and_nan_state():
    t = np.array([T0, T0 + 7200, T0 + 7200 + 900])
    q = gm.resample_quarters(t, np.array([200.0, np.nan, 10.0]), T0, 8)
    assert q[:8] == pytest.approx([200.0] * 8)  # a 2 h gap is still held
    q = gm.resample_quarters(np.array([T0, T0 + 900]), np.array([np.nan, 5.0]), T0, 1)
    assert np.isnan(q[0])


def test_energy_integration_and_labels(tmp_path):
    rows = []
    for h in range(0, 49):
        ts = (pd.Timestamp("2025-03-01", tz="UTC") + pd.Timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows += [("sensor.zz_secret_b", 1000, ts), ("sensor.aa_secret_a", 400, ts)]
    frame, ids = gm.load_groups(write_csv(tmp_path / "h.csv", rows))
    assert list(frame.columns) == ["group_1", "group_2"] and ids == ["sensor.aa_secret_a", "sensor.zz_secret_b"]
    # 48 h covered at 400 W (group_1, sorted first) and 1000 W
    assert gm.quarter_kwh(frame["group_1"]).sum() == pytest.approx(0.4 * 48)
    assert gm.quarter_kwh(frame["group_2"]).sum() == pytest.approx(1.0 * 48)
    assert gm.missing_share(frame["group_1"]) < 0.01


def test_bad_header_rejected(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("a,b,c\n1,2,3\n")
    with pytest.raises(ValueError):
        gm.read_history(p)


def test_guard_rejects_profiles_dates_and_ids():
    with pytest.raises(ValueError):
        pg.check_group_output({"x": [0.1] * 96})
    with pytest.raises(ValueError):
        pg.check_group_output({"2026-03-04": 1.0})
    with pytest.raises(ValueError):
        pg.check_group_output({"a": "at 12:30"})
    with pytest.raises(ValueError):
        pg.check_group_output({"a": "sensor.thing"})
    with pytest.raises(ValueError):
        pg.check_group_output({"a": "Meter_AA_secret_a"}, forbidden=["aa_secret_a"])
    pg.check_group_output({"month": {"2026-03": 1.0}, "l": [1] * 13})
    with pytest.raises(ValueError):
        check_output({"x": list(range(14))})


@pytest.fixture(scope="module")
def fixture_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("groups_out")
    assert pg.main(["--history", str(FIX), "--out", str(out), "--meter-totals", "100,200"]) == 0
    return out, json.loads((out / "results_groups.json").read_text())


def test_fixture_run_writes_only_two_files_and_no_ids(fixture_run):
    out, res = fixture_run
    assert sorted(p.name for p in out.iterdir()) == ["results_groups.json", "results_groups.md"]
    text = (out / "results_groups.json").read_text() + (out / "results_groups.md").read_text()
    assert "sensor." not in text and "synthetic" not in text
    assert not pg.DATE_RE.search(text)
    assert set(res["groups"]) == {"group_1", "group_2"}
    assert res["groups"]["group_1"]["meter_total_plausibility"]["integrated_over_cumulative"] > 0


def test_inference_picks_temperature_driven_group(fixture_run):
    _, res = fixture_run
    inf = res["inference"]
    assert inf["aircon_group_guess"] == "group_2"  # the flat meter sorts first
    ev = inf["evidence"]
    assert ev["group_2"]["score"] >= 2 and ev["group_1"]["score"] == 0
    g1, g2 = res["groups"]["group_1"], res["groups"]["group_2"]
    assert g2["signature"]["r2"] > 0.8
    assert g2["summer_night_test"]["hot_days"] >= 3 and g2["summer_night_test"]["ratio_hot_over_cool"] > 1.25
    assert g1["summer_night_test"]["ratio_hot_over_cool"] == pytest.approx(1.0, abs=0.1)
    for g in (g1, g2):
        for v in g["season_block_shares"].values():
            assert len(v["share"]) == 4 and sum(v["share"].values()) == pytest.approx(1.0, abs=0.01)
        assert all(r["days"] >= 5 for r in g["kwh_per_degree_day_bins"])


def test_undetermined_when_both_flat():
    flat = {"signature": {"r2": 0.0}, "seasonal_response": {"heating_oct_apr": {}, "cooling_may_sep": {}},
            "summer_night_test": {"ratio_hot_over_cool": 1.0, "hot_days": 5, "cool_days": 5, "status": "ok"}}
    assert pg.infer_aircon({"group_1": flat, "group_2": flat})["aircon_group_guess"] == "undetermined"


def test_few_day_months_hidden(tmp_path):
    rows = []
    for h in range(0, 24 * 3):
        ts = (pd.Timestamp("2025-03-01", tz="UTC") + pd.Timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(("sensor.a_x", 100, ts))
    frame, _ = gm.load_groups(write_csv(tmp_path / "h.csv", rows))
    wx = pg.load_weather_snapshot(pg.latest_snapshot("weather"))
    res = pg.analyse(frame, wx)
    assert res["groups"]["group_1"]["kwh_per_month"] == {} and res["groups"]["group_1"]["months_hidden_few_days"] == 1


def test_refuses_output_inside_git_tree():
    assert pg.main(["--history", str(FIX), "--out", str(Path(__file__).parent / "x_out")]) == 2


def test_household_share_and_data_without_storage(tmp_path):
    frame, _ = gm.load_groups(FIX)
    wx = pg.load_weather_snapshot(pg.latest_snapshot("weather"))
    daily = pg._daily(frame, wx)
    days = daily.index[daily[("group_1", "n")] >= 90]
    hh = pd.Series(10.0, index=days)
    res = pg.analyse(frame, wx, hh)["groups"]["group_1"]["household_share"]
    assert res["overall"] == pytest.approx(3.6 / 10.0, abs=0.02) and res["days"] == len(days)
    assert all(re_ok for re_ok in (len(m) == 7 for m in res["per_month"]))
    out = tmp_path / "o"
    assert pg.main(["--history", str(FIX), "--out", str(out), "--data", str(tmp_path)]) == 0
    assert "no ha_storage" in json.loads((out / "results_groups.json").read_text())["household_total_source"]


def _year_frame(tmp_path, power):
    """Hourly synthetic 2025 history; ``power(timestamp, temp_c)`` -> W."""
    wx = pg.load_weather_snapshot(pg.latest_snapshot("weather"))
    hours = pd.date_range("2025-01-01", "2025-12-30 23:00", freq="h", tz="UTC")
    temp = wx["temp_c"].reindex(hours)
    rows = [("sensor.a_x", round(power(t, float(temp[t])), 1), t.strftime("%Y-%m-%dT%H:%M:%SZ")) for t in hours]
    return gm.load_groups(write_csv(tmp_path / "h.csv", rows))[0], wx


def test_winter_heating_does_not_distort_night_ratio(tmp_path):
    # flat 100 W from May to September, strong heating load (also at night) otherwise
    frame, wx = _year_frame(tmp_path, lambda t, T: 100.0 if 5 <= t.month <= 9 else 100.0 + 120.0 * max(0.0, 15.0 - T))
    a = pg.analyse(frame, wx)["groups"]["group_1"]
    night = a["summer_night_test"]
    assert night["status"] == "ok" and night["hot_days"] >= 5 and night["cool_days"] >= 5
    assert night["ratio_hot_over_cool"] == pytest.approx(1.0, abs=0.05)  # winter days no longer in the cool set
    heat, cool = a["seasonal_response"]["heating_oct_apr"], a["seasonal_response"]["cooling_may_sep"]
    assert heat["status"] == "ok" and heat["slope_kwh_per_k_day"] > 1.0
    assert cool["status"] == "ok" and cool["slope_kwh_per_k_day"] == pytest.approx(0.0, abs=0.05)


def test_night_test_insufficient_is_not_scored(tmp_path):
    # winter only: no May-September days at all
    wx = pg.load_weather_snapshot(pg.latest_snapshot("weather"))
    hours = pd.date_range("2025-01-01", "2025-02-28 23:00", freq="h", tz="UTC")
    rows = [("sensor.a_x", 100 + 50 * (i % 3), t.strftime("%Y-%m-%dT%H:%M:%SZ")) for i, t in enumerate(hours)]
    frame, _ = gm.load_groups(write_csv(tmp_path / "h.csv", rows))
    res = pg.analyse(frame, wx)
    n = res["groups"]["group_1"]["summer_night_test"]
    assert n["status"] == "insufficient" and n["ratio_hot_over_cool"] is None
    ev = res["inference"]["evidence"]["group_1"]
    assert ev["night_test_status"] == "insufficient" and "night_rises_on_hot_days" not in ev and ev["tests_scored"] == 2
    assert res["groups"]["group_1"]["seasonal_response"]["cooling_may_sep"]["status"] == "insufficient"


def test_group_guard_applies_hardened_output_rules():
    for bad in ({"x": [0.1] * 24}, {"x": {str(i): 1.0 for i in range(13)}}, {"d": "20250110"}, {"t": 1736467200}):
        with pytest.raises(ValueError):
            pg.check_group_output(bad)
