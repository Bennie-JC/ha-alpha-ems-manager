"""Piecewise efficiency bands in the perfect-foresight MILP (``eff_mode='bands'``)."""

import numpy as np
import pytest

from twin.battery import BatteryParams, band_efficiency
from twin.frame import DT_H
from twin.strategies.lp import solve_schedule
from twin.tariff import TariffParams

GAP = 1e-9
TARIFF = TariffParams.scenario("2027")


def bat(**kw):
    base = dict(
        capacity_kwh=10.0,
        max_charge_kw=4.0,
        max_discharge_kw=4.0,
        standby_w=0.0,
        soc_min_frac=0.0,
        soc_max_frac=1.0,
        initial_soc_frac=0.5,
        degradation_eur_kwh=0.02,
    )
    base.update(kw)
    return BatteryParams(**base)


def fixture8():
    load = np.array([0.3, 0.4, 2.5, 3.0, 0.2, 0.3, 2.0, 0.6])
    pv = np.array([0.8, 3.0, 0.0, 0.0, 2.5, 0.4, 0.0, 0.0])
    p_imp = np.array([0.10, 0.08, 0.40, 0.45, 0.09, 0.12, 0.38, 0.30])
    p_exp = np.array([0.02, 0.01, 0.0, 0.0, 0.02, 0.03, 0.0, 0.0])
    return load, pv, p_imp, p_exp, np.full(8, 2025)


def solve(args, battery, **kw):
    load, pv, p_imp, p_exp, years = args
    return solve_schedule(
        load, pv, p_imp, p_exp, years, battery.initial_soc_kwh, battery, TARIFF, **kw
    )


def test_bands_requires_milp():
    with pytest.raises(ValueError, match="MILP"):
        solve(fixture8(), bat(), eff_mode="bands")


def test_bands_cost_bounds_top_and_reevaluated_top():
    b, args = bat(), fixture8()
    load, pv, p_imp, p_exp, _ = args
    term = 2.0
    _, _, top = solve(
        args, b, eff_mode="top", binary=True, mip_gap=GAP, terminal_soc=term
    )
    c, d, bands = solve(
        args, b, eff_mode="bands", binary=True, mip_gap=GAP, terminal_soc=term
    )
    assert bands["objective"] >= top["objective"] - 1e-9

    ct, dt_, _ = solve(
        args, b, eff_mode="top", binary=True, mip_gap=GAP, terminal_soc=term
    )
    soc = b.initial_soc_kwh
    cost = 0.0
    for t in range(8):
        ec = band_efficiency(b.charge_eff_bands, ct[t]) if ct[t] > 1e-9 else 1.0
        ed = band_efficiency(b.discharge_eff_bands, dt_[t]) if dt_[t] > 1e-9 else 1.0
        soc += (ec * ct[t] - dt_[t] / ed) * DT_H
        assert b.soc_min_kwh - 1e-9 <= soc <= b.soc_max_kwh + 1e-9
        net = load[t] - pv[t] + ct[t] - dt_[t]
        cost += DT_H * (
            p_imp[t] * max(net, 0)
            - p_exp[t] * max(-net, 0)
            + b.degradation_eur_kwh * dt_[t] / ed
        )
        cost += 1e-7 * (ct[t] + dt_[t])
    assert (
        soc >= term - 1e-9
    )  # the re-evaluated top schedule is feasible in the band model
    assert bands["objective"] <= cost + 1e-9


def test_one_band_per_step_and_powers_inside_half_open_bands():
    b = bat()
    c, d, info = solve(
        fixture8(), b, eff_mode="bands", binary=True, mip_gap=GAP, terminal_soc=2.0
    )
    assert info["simultaneous_steps"] == 0
    assert np.all((c < 1e-6) | (d < 1e-6))
    for p, bands in ((c, b.charge_eff_bands), (d, b.discharge_eff_bands)):
        spans = _intervals(bands, 4.0)
        for x in p[p > 1e-6]:
            # every non-zero power lies in a (lo, hi] interval of the band table
            assert any(lo - 1e-6 <= x <= hi + 1e-6 for lo, hi in spans)
        assert p.max() <= 4.0 + 1e-6


def _intervals(bands, pmax):
    out, lo = [], 0.0
    for hi, _ in bands:
        out.append((lo, min(hi, pmax)))
        lo = hi
    return out


def test_power_at_band_edge_is_accounted_at_lower_band_efficiency():
    b = bat()
    # only 0.5 kW of PV surplus in step 0 (free to waste), then a load that the stored energy serves
    load = np.array([0.0, 5.0])
    pv = np.array([0.5, 0.0])
    p_imp, p_exp = (
        np.array([1e5, 1.0]),
        np.zeros(2),
    )  # no import: even 1e-6 kW above the edge would cost more than it gains
    c, d, info = solve(
        (load, pv, p_imp, p_exp, np.full(2, 2025)),
        b,
        eff_mode="bands",
        binary=True,
        mip_gap=GAP,
    )
    assert c[0] == pytest.approx(0.5, abs=1e-6)
    stored = 0.5 * DT_H * 0.89  # NOT 0.94
    d_ac = stored / DT_H * 0.89  # discharge below 0.5 kW is also in the 0.89 band
    assert d_ac < 0.5
    expected = DT_H * (5.0 - d_ac) * 1.0  # step-1 import net of the discharge
    expected += DT_H * b.degradation_eur_kwh * d_ac / 0.89 + 1e-7 * (0.5 + d_ac)
    assert info["objective"] == pytest.approx(expected, abs=1e-6)


def test_three_step_hand_solved_example():
    b = bat(degradation_eur_kwh=0.0)
    load = np.array([0.0, 2.0, 0.0])
    pv = np.zeros(3)
    p_imp, p_exp = np.array([0.1, 0.5, 0.5]), np.zeros(3)
    # step 1 is served at 2 kW (top band, eff 0.94) from energy stored in step 0 (eff 0.94)
    dc_needed = DT_H * 2.0 / 0.94
    c0 = dc_needed / (DT_H * 0.94)
    expected = DT_H * 0.1 * c0 + 1e-7 * (c0 + 2.0)
    c, d, info = solve(
        (load, pv, p_imp, p_exp, np.full(3, 2025)),
        b,
        eff_mode="bands",
        binary=True,
        mip_gap=GAP,
    )
    assert info["objective"] == pytest.approx(expected, abs=1e-6)
    assert c[0] == pytest.approx(c0, abs=1e-5) and d[1] == pytest.approx(2.0, abs=1e-5)
