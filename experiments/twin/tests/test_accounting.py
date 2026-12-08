from dataclasses import replace

import numpy as np
import pytest

from twin.accounting import BUCKETS, build_accounting, quarter_table
from twin.frame import DT_H
from twin.simulator import simulate
from twin.strategies import NoBattery, PerfectForesightLP, SelfConsumption


@pytest.fixture
def runs(week, battery, tariff):
    strategies = [NoBattery(), SelfConsumption(), PerfectForesightLP(week, tariff, battery)]
    return {s.name: simulate(week, tariff, battery, s) for s in strategies}


def test_reconciles_with_simulator(runs, battery):
    acc = build_accounting(runs, battery)
    for name, r in runs.items():
        a = acc[name]["annual"]
        assert a["soc_adjusted_net_cost_eur"] == pytest.approx(r.summary["soc_adjusted_total_eur"], abs=1e-6)
        assert a["net_cost_eur"] == pytest.approx(r.summary["total_cost_eur"], abs=1e-6)
        assert a["import_kwh"] == pytest.approx(r.summary["import_kwh"])
        assert a["export_kwh"] == pytest.approx(r.summary["export_kwh"])
        assert a["curtailed_kwh"] == 0
        # periods add up to the annual figures
        for kind in ("monthly", "seasonal"):
            assert sum(p["soc_adjusted_net_cost_eur"] for p in acc[name][kind].values()) == pytest.approx(
                a["soc_adjusted_net_cost_eur"], abs=1e-6)
    assert acc["no_battery"]["annual"]["net_savings_eur"] == pytest.approx(0)
    assert acc["no_battery"]["annual"]["losses_kwh"] == pytest.approx(0)
    sc = acc["self_consumption"]["annual"]
    assert sc["net_savings_eur"] == pytest.approx(
        runs["no_battery"].summary["soc_adjusted_total_eur"] - runs["self_consumption"].summary["soc_adjusted_total_eur"])
    assert sc["avoided_import_eur"] == pytest.approx(
        acc["no_battery"]["annual"]["import_cost_eur"] - sc["import_cost_eur"])


def test_flow_allocation_and_losses(runs, battery):
    for name in ("self_consumption", "perfect_foresight_lp"):
        t = quarter_table(runs[name].steps, battery)
        np.testing.assert_allclose(t["grid_to_battery_kwh"] + t["pv_to_battery_kwh"], t["ac_charged_kwh"], atol=1e-9)
        np.testing.assert_allclose(t["battery_to_load_kwh"] + t["battery_to_grid_kwh"], t["ac_discharged_kwh"], atol=1e-9)
        assert (t["grid_to_battery_kwh"] <= t["import_kwh"] + 1e-9).all()
        assert t["losses_kwh"].sum() > 0
    t = quarter_table(runs["self_consumption"].steps, battery)
    assert t["grid_to_battery_kwh"].sum() == pytest.approx(0, abs=1e-6)  # self-consumption never grid-charges


def test_losses_energy_balance(runs, battery):
    """Total losses = grid import + PV - export - load, i.e. what the site did not consume."""
    s = runs["perfect_foresight_lp"].steps
    t = quarter_table(s, battery)
    eta_d = battery.lp_efficiency("top")[1]
    d_soc = s["soc_kwh"].iloc[-1] - battery.initial_soc_kwh
    site = ((s["import_kw"] - s["export_kw"] + s["pv_kw"] - s["load_kw"]) * DT_H).sum()
    assert t["losses_kwh"].sum() == pytest.approx(site - d_soc * eta_d, abs=1e-6)


def test_missed_buckets_sum_to_gap(runs, battery):
    acc = build_accounting(runs, battery)
    for name in ("no_battery", "self_consumption"):
        a = acc[name]["annual"]
        assert sum(a[f"missed_{k}_eur"] for k in BUCKETS) == pytest.approx(a["missed_vs_pf_eur"], abs=1e-6)
        assert a["missed_vs_pf_eur"] > 0
    assert acc["perfect_foresight_lp"]["annual"]["missed_vs_pf_eur"] == pytest.approx(0)


def test_degradation_applied_to_discharged_dc_only(week, battery, tariff):
    b = replace(battery, degradation_eur_kwh=0.05)
    res = simulate(week, tariff, b, SelfConsumption())
    s = res.steps
    assert s["dc_charged_kwh"].sum() > 0 and s["dc_discharged_kwh"].sum() > 0
    expected = 0.05 * s["dc_discharged_kwh"].sum()
    assert res.summary["degradation_eur"] == pytest.approx(expected)
    assert res.summary["degradation_eur"] != pytest.approx(0.05 * (s["dc_charged_kwh"].sum() + s["dc_discharged_kwh"].sum()))
    assert res.summary["throughput_kwh"] == pytest.approx(s["dc_discharged_kwh"].sum())


def test_lp_degradation_basis_is_dc_discharged(week, battery, tariff):
    """The LP charges degradation per kWh of DC discharge (d_ac / eta_d), like the simulator."""
    lo = simulate(week, tariff, replace(battery, degradation_eur_kwh=0.0), PerfectForesightLP(week, tariff, replace(battery, degradation_eur_kwh=0.0)))
    b = replace(battery, degradation_eur_kwh=0.05)
    hi = simulate(week, tariff, b, PerfectForesightLP(week, tariff, b))
    assert hi.summary["throughput_kwh"] < lo.summary["throughput_kwh"]
    # LP objective = simulated cost on the LP's own (simplified) model, degradation included once
    assert hi.summary["degradation_eur"] == pytest.approx(0.05 * hi.steps["dc_discharged_kwh"].sum())
