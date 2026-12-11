import numpy as np
import pandas as pd
import pytest

from twin.battery import BatteryParams, band_efficiency, max_ac_for_dc
from twin.frame import validate_frame
from twin.synthetic import generate
from twin.tariff import TariffParams


def test_synthetic_is_deterministic_and_valid(year):
    again = generate(year=2025, seed=7)
    pd.testing.assert_frame_equal(year, again)
    assert not year.equals(generate(year=2025, seed=8))
    validate_frame(year)
    assert len(year) == 365 * 96
    assert 3000 < year["load_kw"].sum() * 0.25 < 4000
    assert 4000 < year["pv_kw"].sum() * 0.25 < 5000
    assert year["pv_kw"].max() <= 5.0 + 1e-9


def test_synthetic_price_shape(year):
    summer = year.loc["2025-06-01":"2025-08-31", "spot_eur_kwh"]
    assert (summer < 0).any(), "negative midday prices expected in summer"
    local = year.index.tz_localize(None)
    hours = pd.Series(local.hour, index=year.index)
    winter = year.loc["2025-01-01":"2025-02-28", "spot_eur_kwh"]
    wh = hours.loc[winter.index]
    assert winter[wh.between(17, 20)].mean() > winter[wh.between(2, 4)].mean() + 0.04


def test_validate_frame_rejects_gaps_and_nan(week):
    with pytest.raises(ValueError, match="regular"):
        validate_frame(week.drop(week.index[5]))
    bad = week.copy()
    bad.iloc[3, 0] = float("nan")
    with pytest.raises(ValueError, match="NaN"):
        validate_frame(bad)
    with pytest.raises(ValueError, match="missing"):
        validate_frame(week.drop(columns=["pv_kw"]))


def test_battery_bands_and_inverse():
    b = BatteryParams()
    assert band_efficiency(b.charge_eff_bands, 0.3) < band_efficiency(b.charge_eff_bands, 3.0)
    # charging round trip: AC for a given DC room inverts the forward conversion
    for room_kw in (0.1, 0.4, 2.0, 9.0):
        ac = max_ac_for_dc(b.charge_eff_bands, room_kw, True)
        assert ac * band_efficiency(b.charge_eff_bands, ac) <= room_kw + 1e-9
    # discharge: dc drawn = ac / eff must fit the available DC energy
    for avail in (0.1, 0.5, 0.55, 3.0):
        ac = max_ac_for_dc(b.discharge_eff_bands, avail, False)
        assert ac / band_efficiency(b.discharge_eff_bands, ac) <= avail + 1e-9
    assert max_ac_for_dc(b.charge_eff_bands, 0.0, True) == 0.0
    with pytest.raises(ValueError):
        BatteryParams(soc_min_frac=0.9, soc_max_frac=0.5)


def test_tariff_import_export_2027():
    t = TariffParams.scenario("2027")
    spot = np.array([-0.05, 0.0, 0.10])
    np.testing.assert_allclose(t.import_price(spot), (spot + 0.015 + 0.0880) * 1.21)
    np.testing.assert_allclose(t.export_price(spot), spot + 0.0182)
    assert t.export_price(-0.2) < 0  # unclipped
    flags = TariffParams(export_apply_markup=False, export_apply_vat=True)
    assert flags.export_price(0.10) == pytest.approx(0.10 * 1.21)
    assert t.net_metering_credit([2025] * 2, [1, 1], [1, 1], [0.3, 0.3], [0.1, 0.1]) == 0.0


def test_tariff_net_metering_nets_up_to_imports():
    t = TariffParams.scenario("2026")
    assert t.energy_tax_eur_kwh == 0.0916 and t.net_metering
    years = [2025] * 4
    p_imp, p_exp = np.full(4, 0.30), np.full(4, 0.10)
    # imports 1 kW*0.25h*2 = 0.5 kWh, exports 4 * 1 kW * 0.25 = 1 kWh -> half netted
    credit = t.net_metering_credit(years, [1, 1, 0, 0], [1, 1, 1, 1], p_imp, p_exp)
    assert credit == pytest.approx(0.5 * (4 * 0.25 * 0.20))
    # more imports than exports: everything netted
    credit = t.net_metering_credit(years, [4, 4, 4, 4], [1, 0, 0, 0], p_imp, p_exp)
    assert credit == pytest.approx(0.25 * 0.20)


def test_fixed_costs_are_per_day_constants():
    t = TariffParams(fixed_cost_eur_day=0.5, tax_reduction_eur_day=0.2)
    assert t.fixed_costs(10) == pytest.approx(3.0)


def test_tariff_import_matches_frank_all_in_price():
    t = TariffParams.scenario("2026")
    # verified against Frank Energie allInPrice (2026-12-01): spot 0.16875, EB 0.0916, markup 0.015
    assert t.import_price(0.16875) == pytest.approx(0.33317, abs=5e-6)
    assert t.import_markup_eur_kwh == 0.015 and t.export_markup_eur_kwh == 0.0182
    assert TariffParams.scenario("2027").energy_tax_eur_kwh == 0.0880
