from pathlib import Path

import pandas as pd
import pytest

from twin.loaders import load_data, load_ha_history, load_ha_statistics, load_mapping

FIX = Path(__file__).parent / "fixtures"


def test_ha_statistics_units_cumulative_and_price():
    df = load_ha_statistics(FIX / "ha_statistics.csv", FIX / "ha_statistics_mapping.yaml")
    assert str(df.index.tz) == "Europe/Amsterdam"
    utc = df.index.tz_convert("UTC")
    # counter is at the END of each period: hour 02-03 holds 0.4 kWh of the 100.0->100.4 step
    # the first usable interval starts at 01:00 (needs a previous counter value)
    assert utc[0] == pd.Timestamp("2025-03-01 01:00", tz="UTC") and utc[-1] == pd.Timestamp("2025-03-01 03:45", tz="UTC")
    pv = df["pv_kw"]
    assert pv.iloc[:4].abs().max() < 1e-9  # counter flat during 00:00-01:00 -> 01:00-02:00 is 0
    assert pv.iloc[4:8].tolist() == pytest.approx([0.4] * 4)  # 0.4 kWh in one hour = 0.4 kW
    assert pv.iloc[8:12].tolist() == pytest.approx([0.8] * 4)
    assert df["load_kw"].iloc[0] == pytest.approx(0.6)  # 600 W -> kW
    assert df["spot_eur_kwh"].iloc[0] == pytest.approx(0.12)  # 12 ct/kWh
    assert df["spot_eur_kwh"].iloc[4] == pytest.approx(-0.02)  # negative price kept


def test_ha_statistics_sums_entities_with_sign():
    df = load_ha_statistics(FIX / "ha_statistics.csv", FIX / "ha_signs_mapping.yaml")
    assert df["load_kw"].iloc[0] == pytest.approx(0.6 - 0.2)  # 600 W - 200 W (hour 01:00)


def test_ha_history_step_hold_and_counter_reset():
    df = load_ha_history(FIX / "ha_history.csv", FIX / "ha_history_mapping.json")
    assert df.index.tz_convert("UTC")[0] == pd.Timestamp("2025-06-01 10:00", tz="UTC")
    assert len(df) == 6
    # 'unavailable' ignored -> 300 W held until 10:30, then 900 W
    assert df["load_kw"].iloc[:2].tolist() == pytest.approx([0.3, 0.3])
    assert df["load_kw"].iloc[2:4].tolist() == pytest.approx([0.9, 0.9])
    # counter in Wh: +500 Wh/30 min = 1 kW, reset to 100 -> 100 Wh/30 min = 0.2 kW, then 0.6 kW
    assert df["pv_kw"].tolist() == pytest.approx([1.0, 1.0, 0.2, 0.2, 0.6, 0.6])
    assert df["spot_eur_kwh"].tolist() == pytest.approx([0.05, 0.05, 0.07, 0.07, 0.07, 0.07])


def test_mapping_dict_and_errors(tmp_path):
    cfg = load_mapping({"entities": {"sensor.x": {"column": "load_kw", "unit": "W"}}})
    assert "sensor.x" in cfg["entities"]
    bad_unit = {"entities": {"sensor.house_power": {"column": "load_kw", "unit": "ct/kWh"}}}
    with pytest.raises(ValueError, match="does not fit"):
        load_ha_statistics(FIX / "ha_statistics.csv", bad_unit)
    missing_pv = {"entities": {"sensor.house_power": {"column": "load_kw", "unit": "W"}}}
    with pytest.raises(ValueError, match="required columns"):
        load_ha_statistics(FIX / "ha_statistics.csv", missing_pv)
    with pytest.raises(ValueError, match="not found"):
        load_ha_statistics(FIX / "ha_statistics.csv", {"entities": {"sensor.nope": {"column": "load_kw", "unit": "W"}}})
    with pytest.raises(ValueError, match="needs a file"):
        load_data("ha-stats")


def test_loaded_frame_runs_in_the_simulator():
    from twin.battery import BatteryParams
    from twin.simulator import simulate
    from twin.strategies import SelfConsumption
    from twin.tariff import TariffParams

    df = load_ha_statistics(FIX / "ha_statistics.csv", FIX / "ha_statistics_mapping.yaml")
    res = simulate(df, TariffParams.scenario("2027"), BatteryParams(), SelfConsumption())
    assert len(res.steps) == len(df)
