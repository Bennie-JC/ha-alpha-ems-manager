import json

import numpy as np
import pandas as pd
import pytest

from twin.run import main
from twin.scenarios import apply_scenario


def make(start, periods, spot=None):
    idx = pd.date_range(start, periods=periods, freq="15min", tz="Europe/Amsterdam")
    rng = np.random.default_rng(1)
    return pd.DataFrame(
        {"load_kw": 0.5, "pv_kw": 0.0, "spot_eur_kwh": rng.normal(0.1, 0.08, periods) if spot is None else spot},
        index=idx,
    )


def test_a_identity_and_copy():
    f = make("2025-01-01", 192)
    out = apply_scenario(f, "A")
    pd.testing.assert_frame_equal(out, f)
    assert out is not f


@pytest.mark.parametrize("name,k", [("B", 0.5), ("C", 1.5)])
def test_spread_keeps_daily_mean_and_scales_range(name, k):
    f = make("2025-03-29", 96 + 92 + 96)  # includes the 92-quarter DST day
    out = apply_scenario(f, name)
    assert out.index.equals(f.index)
    day = f.index.tz_localize(None).normalize()
    s0, s1 = f["spot_eur_kwh"].groupby(day), out["spot_eur_kwh"].groupby(day)
    assert np.allclose(s0.mean(), s1.mean(), atol=1e-9)
    assert np.allclose((s1.max() - s1.min()), k * (s0.max() - s0.min()), atol=1e-9)
    assert list(s0.size()) == [96, 92, 96]


def test_d_window_and_floor():
    f = make("2025-07-01", 96, spot=0.0)
    f.loc["2025-07-01 12:00", "spot_eur_kwh"] = 0.05
    f.loc["2025-07-01 12:15", "spot_eur_kwh"] = -0.15
    out = apply_scenario(f, "D")
    assert out.loc["2025-07-01 12:00", "spot_eur_kwh"] == pytest.approx(-0.05)
    assert out.loc["2025-07-01 12:15", "spot_eur_kwh"] == pytest.approx(-0.20)
    changed = out.index[out["spot_eur_kwh"] != f["spot_eur_kwh"]]
    assert changed.min() == pd.Timestamp("2025-07-01 11:00", tz="Europe/Amsterdam")
    assert changed.max() == pd.Timestamp("2025-07-01 14:45", tz="Europe/Amsterdam")
    assert len(changed) == 16  # 11:00-14:45; 15:00 itself is outside


def test_d_outside_season_unchanged_and_local_time_window():
    f = make("2025-10-01", 96)
    pd.testing.assert_frame_equal(apply_scenario(f, "D"), f)
    # the window follows local time: 11:00 local is 09:00 UTC in summer, 10:00 UTC in winter
    for day, utc_hour in (("2025-07-01", 9), ("2025-04-15", 9)):
        out = apply_scenario(make(day, 96, spot=0.0), "D")
        first = out.index[out["spot_eur_kwh"] != 0.0][0]
        assert first.tz_convert("UTC").hour == utc_hour
    assert apply_scenario(make("2025-03-31", 96, spot=0.0), "D")["spot_eur_kwh"].eq(0.0).all()


def test_e_adds_exactly():
    f = make("2025-01-01", 96)
    out = apply_scenario(f, "E")
    assert np.allclose(out["spot_eur_kwh"] - f["spot_eur_kwh"], 0.05, atol=1e-12)


def test_dst_days_keep_index():
    for day, n in (("2025-03-30", 92), ("2025-10-26", 100)):
        f = make(day, n)
        for name in "ABCDE":
            assert apply_scenario(f, name).index.equals(f.index)


def test_unknown_letter():
    with pytest.raises(ValueError):
        apply_scenario(make("2025-01-01", 96), "F")


def test_cli_flag_recorded_and_default_unchanged(tmp_path):
    base = ["--data", "synthetic", "--window", "2025-06-01:2025-06-03", "--strategies", "no_battery"]
    main(base + ["--out", str(tmp_path / "plain")])
    main(base + ["--price-scenario", "E", "--out", str(tmp_path / "e")])
    plain = json.loads((tmp_path / "plain" / "summary.json").read_text())
    e = json.loads((tmp_path / "e" / "summary.json").read_text())
    assert "price_scenario" not in plain
    assert e["price_scenario"] == "E"
    assert e["strategies"]["no_battery"]["soc_adjusted_total_eur"] != plain["strategies"]["no_battery"]["soc_adjusted_total_eur"]
