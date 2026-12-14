import numpy as np
import pandas as pd
import pytest
from twin.battery import BatteryParams, band_efficiency, max_ac_for_dc
from twin.frame import validate_frame
from twin.synthetic import generate
from twin.tariff import TariffParams, _split_export


def test_synthetic_is_deterministic_and_valid(year):
    again = generate(year=2025, seed=7)
    pd.testing.assert_frame_equal(year, again)
    assert not year.equals(generate(year=2025, seed=8))
    validate_frame(year)
    assert len(year) == 365 * 96
    assert 3000 < year["load_kw"].sum() * 0.25 < 4000
    assert 3000 < year["pv_kw"].sum() * 0.25 < 4000
    assert year["pv_kw"].max() <= 4.0 + 1e-9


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
    assert band_efficiency(b.charge_eff_bands, 0.3) < band_efficiency(
        b.charge_eff_bands, 3.0
    )
    # charging round trip: AC for a given DC room inverts the forward conversion
    for room_kw in (0.1, 0.4, 2.0, 9.0):
        ac = max_ac_for_dc(b.charge_eff_bands, room_kw, True)
        assert ac * band_efficiency(b.charge_eff_bands, ac) <= room_kw + 1e-9
    # discharge: dc drawn = ac / eff must fit the available DC energy
    for avail in (0.1, 0.5, 0.55, 3.0):
        ac = max_ac_for_dc(b.discharge_eff_bands, avail, False)
        assert ac / band_efficiency(b.discharge_eff_bands, ac) <= avail + 1e-9
    assert max_ac_for_dc(b.charge_eff_bands, 0.0, True) == 0.0
    with pytest.raises(ValueError, match="soc_min_frac"):
        BatteryParams(soc_min_frac=0.9, soc_max_frac=0.5)


def test_tariff_import_export_2027():
    t = TariffParams.scenario("2027")
    spot = np.array([-0.05, 0.0, 0.10])
    np.testing.assert_allclose(t.import_price(spot), (spot + 0.015 + 0.0880) * 1.21)
    np.testing.assert_allclose(t.export_price(spot), spot + 0.0182)
    assert t.export_price(-0.2) < 0  # unclipped
    flags = TariffParams(export_apply_markup=False, export_apply_vat=True)
    assert flags.export_price(0.10) == pytest.approx(0.10 * 1.21)
    assert (
        t.net_metering_credit([2025] * 2, [1, 1], [1, 1], [0.3, 0.3], [0.1, 0.1]) == 0.0
    )


def _loop_credit(years, imp_kw, exp_kw, p_imp, p_exp):
    split = _split_export()
    total, cy, yi, ye = 0.0, None, 0.0, 0.0
    for y, i, e, pi, pe in zip(years, imp_kw, exp_kw, p_imp, p_exp, strict=False):
        if y >= 2027:
            continue
        if y != cy:
            cy, yi, ye = y, 0.0, 0.0
        total += split(yi, ye, e * 0.25)[0] * (pi - pe)
        yi += i * 0.25
        ye += e * 0.25
    return total


def test_tariff_net_metering_is_chronological():
    t = TariffParams.scenario("2026")
    assert t.energy_tax_eur_kwh == 0.0916 and t.net_metering
    p_imp, p_exp = np.full(4, 0.30), np.full(4, 0.10)
    # export early, import late: no headroom when exporting -> no credit
    assert (
        t.net_metering_credit([2025] * 4, [0, 0, 1, 1], [1, 1, 0, 0], p_imp, p_exp)
        == 0.0
    )
    # import early, export late: exports netted up to the imports (0.5 kWh)
    credit = t.net_metering_credit([2025] * 4, [1, 1, 0, 0], [0, 0, 1, 1], p_imp, p_exp)
    assert credit == pytest.approx(0.5 * 0.20)


def test_tariff_net_metering_december_headroom_only():
    t = TariffParams.scenario("2026")
    p_imp, p_exp = np.full(3, 0.30), np.full(3, 0.10)
    # headroom 0.25 kWh, last row exports 1 kWh -> only 0.25 kWh credited
    credit = t.net_metering_credit([2026] * 3, [1, 0, 0], [0, 0, 4], p_imp, p_exp)
    assert credit == pytest.approx(0.25 * 0.20)


def test_tariff_net_metering_stops_in_2027_and_resets_per_year():
    t = TariffParams.scenario("2026")
    p_imp, p_exp = np.full(4, 0.30), np.full(4, 0.10)
    # 2026 imports do not carry into 2027, and 2027 rows earn nothing
    assert (
        t.net_metering_credit(
            [2026, 2027, 2027, 2027], [4, 0, 0, 0], [0, 4, 4, 4], p_imp, p_exp
        )
        == 0.0
    )
    # counters reset per year: 2025 imports do not give 2026 headroom
    assert (
        t.net_metering_credit([2025, 2026], [4, 0], [0, 4], p_imp[:2], p_exp[:2]) == 0.0
    )


def test_tariff_net_metering_starting_room_applies_to_the_first_year_only():
    p_imp, p_exp = np.full(3, 0.30), np.full(3, 0.10)
    # Export first: without a starting room there is no headroom yet.
    zero = TariffParams.scenario("2026")
    assert (
        zero.net_metering_credit([2025] * 2, [0, 0], [2, 2], p_imp[:2], p_exp[:2])
        == 0.0
    )
    # 0.6 kWh of room from before the rows nets 0.6 of the 1.0 kWh exported.
    t = TariffParams.scenario("2026", ytd_netting_room_kwh=0.6)
    credit = t.net_metering_credit([2025] * 2, [0, 0], [2, 2], p_imp[:2], p_exp[:2])
    assert credit == pytest.approx(0.6 * 0.20)
    # A later year starts at zero again, room or not.
    assert (
        t.net_metering_credit([2025, 2026, 2026], [0, 0, 0], [0, 2, 2], p_imp, p_exp)
        == 0.0
    )
    # A negative room is no room.
    neg = TariffParams.scenario("2026", ytd_netting_room_kwh=-5.0)
    assert (
        neg.net_metering_credit([2025] * 2, [0, 0], [2, 2], p_imp[:2], p_exp[:2]) == 0.0
    )


def test_tariff_net_metering_equals_split_export_loop():
    t = TariffParams.scenario("2026")
    rng = np.random.default_rng(1)
    n = 60
    years = [2025] * 30 + [2026] * 20 + [2027] * 10
    imp, exp = rng.random(n) * 3, rng.random(n) * 3
    p_imp, p_exp = 0.2 + rng.random(n) * 0.1, rng.random(n) * 0.1
    assert t.net_metering_credit(years, imp, exp, p_imp, p_exp) == pytest.approx(
        _loop_credit(years, imp, exp, p_imp, p_exp)
    )
    off = TariffParams.scenario("2026", net_metering=False)
    assert off.net_metering_credit(years, imp, exp, p_imp, p_exp) == 0.0


def test_fixed_costs_are_per_day_constants():
    t = TariffParams(fixed_cost_eur_day=0.5, tax_reduction_eur_day=0.2)
    assert t.fixed_costs(10) == pytest.approx(3.0)


def test_tariff_import_matches_frank_all_in_price():
    t = TariffParams.scenario("2026")
    # verified against Frank Energie allInPrice (2026-12-01):
    # spot 0.16875, EB 0.0916, markup 0.015
    assert t.import_price(0.16875) == pytest.approx(0.33317, abs=5e-6)
    assert t.import_markup_eur_kwh == 0.015 and t.export_markup_eur_kwh == 0.0182
    assert TariffParams.scenario("2027").energy_tax_eur_kwh == 0.0880
