import numpy as np
import pandas as pd
import pytest

from twin.simulator import Info, State, _Data, simulate
from twin.strategies import MPC, PerfectForesightLP, PriceThresholdRBC, SelfConsumption
from twin.tariff import TariffParams

from test_simulator import check_balance

STEPS = [10, 50, 54, 90]  # 02:30, 12:30, 13:30, 22:30 on day one


def _decide(strategy, frame, tariff, i, soc=10.0):
    d = _Data(frame, tariff)
    state = State(i, frame.index[i], soc, soc / 21.6)
    return strategy.decide(state, Info(d, i, frame.index[i]))


def _future_garbage(frame, i, known_end):
    """Same frame, but actual load/pv after step i and spot from known_end on are garbage."""
    bad = frame.copy()
    bad.iloc[i + 1 :, bad.columns.get_loc("load_kw")] = 9.0
    bad.iloc[i + 1 :, bad.columns.get_loc("pv_kw")] = 4.9
    bad.iloc[known_end:, bad.columns.get_loc("spot_eur_kwh")] = -0.4
    return bad


@pytest.mark.parametrize("i", STEPS)
def test_mpc_sees_no_unpublished_prices_and_no_actual_future(week_fc, battery, tariff, i):
    known_end = int(_Data(week_fc, tariff).known_end[i])
    bad = _future_garbage(week_fc, i, known_end)
    a, b = MPC(battery, tariff), MPC(battery, tariff)
    assert _decide(a, week_fc, tariff, i) == _decide(b, bad, tariff, i)
    for k in ("load", "pv", "p_imp", "p_exp"):
        np.testing.assert_array_equal(a.last_inputs[k], b.last_inputs[k])
    assert len(a.last_inputs["p_imp"]) == known_end - i
    # the sanity counterpart: changing information the MPC IS allowed to use changes the plan
    visible = week_fc.copy()
    visible.iloc[i + 4, visible.columns.get_loc("spot_eur_kwh")] = 0.9
    c = MPC(battery, tariff)
    _decide(c, visible, tariff, i)
    assert not np.array_equal(c.last_inputs["p_imp"], a.last_inputs["p_imp"])


def test_mpc_price_horizon_follows_publication_time(week_fc, battery, tariff):
    m = MPC(battery, tariff)
    _decide(m, week_fc, tariff, 10)  # 02:30 -> prices until midnight of the same day
    assert m.last_inputs["horizon_end"] == pd.Timestamp("2025-06-02 23:45", tz="Europe/Amsterdam")
    _decide(m, week_fc, tariff, 50)  # 12:30 -> still before 13:00
    assert m.last_inputs["horizon_end"] == pd.Timestamp("2025-06-02 23:45", tz="Europe/Amsterdam")
    _decide(m, week_fc, tariff, 52)  # 13:00 -> next day published
    assert m.last_inputs["horizon_end"] == pd.Timestamp("2025-06-03 23:45", tz="Europe/Amsterdam")
    assert len(m.last_inputs["p_imp"]) <= 192


def test_mpc_uses_the_live_meter_for_the_current_step_only(week_fc, battery, tariff):
    m = MPC(battery, tariff)
    _decide(m, week_fc, tariff, 40)
    assert m.last_inputs["load"][0] == week_fc["load_kw"].iloc[40]
    assert m.last_inputs["load"][1] == week_fc["load_forecast_kw"].iloc[41]
    assert m.last_inputs["pv"][3] == week_fc["pv_forecast_kw"].iloc[43]


def test_mpc_runs_and_is_physical(week_fc, battery, tariff):
    short = week_fc.iloc[: 2 * 96 + 8]
    m = MPC(battery, tariff)
    res = simulate(short, tariff, battery, m)
    check_balance(res, battery)
    assert m.diagnostics["failures"] == 0 and m.diagnostics["solves"] == len(short)
    base = simulate(short, tariff, battery, SelfConsumption())
    assert res.summary["soc_adjusted_total_eur"] < base.summary["soc_adjusted_total_eur"]


def test_mpc_milp_never_charges_and_discharges_at_once(week_fc, battery, tariff):
    short = week_fc.iloc[: 96]
    m = MPC(battery, tariff, binary=True)
    res = simulate(short, tariff, battery, m)
    check_balance(res, battery)
    assert m.name == "mpc_milp" and m.diagnostics["simultaneous_steps"] == 0


def test_mpc_needs_forecast_columns(week, battery, tariff):
    with pytest.raises(KeyError):
        _decide(MPC(battery, tariff), week, tariff, 10)


def test_rbc_charges_from_grid_only_when_cheap_and_spread_pays(week_fc, battery, tariff):
    res = simulate(week_fc, tariff, battery, PriceThresholdRBC(battery))
    check_balance(res, battery)
    s = res.steps
    grid_charge = (s["battery_kw"] > 0) & (s["import_kw"] > 1e-9)
    assert grid_charge.any()
    # grid charging only inside the cheapest N quarters of the horizon known at that step
    data = _Data(week_fc, tariff)
    for i in np.flatnonzero(grid_charge.to_numpy()):
        horizon = np.sort(data.p_imp[i : data.known_end[i]])
        n = max(1, min(16, len(horizon) // 4))
        assert data.p_imp[i] <= horizon[n - 1] + 1e-12
    # a spread that cannot pay for losses + degradation -> never grid charging
    flat = week_fc.copy()
    flat["spot_eur_kwh"] = 0.05 + 0.0005 * np.sin(np.arange(len(flat)))
    res2 = simulate(flat, tariff, battery, PriceThresholdRBC(battery))
    assert not ((res2.steps["battery_kw"] > 0) & (res2.steps["import_kw"] > 1e-9)).any()


def test_soc_adjusted_total_values_end_minus_start_soc(week, battery, tariff):
    res = simulate(week, tariff, battery, SelfConsumption())
    s = res.summary
    mean_imp = res.steps["import_price"].mean()
    expected = s["total_cost_eur"] - (s["end_soc_kwh"] - battery.initial_soc_kwh) * mean_imp * 0.94
    assert s["soc_adjusted_total_eur"] == pytest.approx(expected)
    assert s["end_soc_kwh"] != battery.initial_soc_kwh


def test_lp_objective_reported_and_plan_loses_on_low_power_bands(battery):
    """LP assumes the top-band efficiency; a sub-0.5 kW workload is re-simulated with the true one."""
    idx = pd.date_range("2025-06-01", periods=96, freq="15min", tz="Europe/Amsterdam")
    hour = idx.hour.to_numpy() + idx.minute.to_numpy() / 60
    frame = pd.DataFrame(
        {
            "load_kw": np.where((hour >= 18) & (hour < 22), 0.6, 0.1),
            "pv_kw": np.where((hour >= 9) & (hour < 17), 0.5, 0.0),  # ~0.35 kW surplus
            "spot_eur_kwh": 0.10,  # flat: only storing the PV surplus pays
        },
        index=idx,
    )
    tariff = TariffParams.scenario("2027")
    lp = PerfectForesightLP(frame, tariff, battery)
    res = simulate(frame, tariff, battery, lp)
    plan_soc = battery.initial_soc_kwh + float(
        np.sum(0.94 * np.clip(lp._plan, 0, None) - np.clip(-lp._plan, 0, None) / 0.94) * 0.25
    )
    assert lp.diagnostics["objective_eur"] != 0.0
    assert res.steps["battery_kw"].max() < 0.5  # genuinely low-power charging
    assert res.steps["dc_charged_kwh"].sum() < 0.94 * 0.25 * res.steps["battery_kw"].clip(lower=0).sum() - 1e-6
    assert res.steps["soc_kwh"].iloc[-1] < plan_soc - 0.01  # the true low-power losses show up
