import pytest
from test_simulator import check_balance
from twin.frame import DT_H
from twin.simulator import simulate
from twin.strategies import NoBattery, PerfectForesightLP, SelfConsumption
from twin.tariff import TariffParams


def test_self_consumption_never_imports_to_charge_or_exports_discharge(
    week, battery, tariff
):
    res = simulate(week, tariff, battery, SelfConsumption())
    s = res.steps
    charging = s["battery_kw"] > 1e-9
    discharging = s["battery_kw"] < -1e-9
    assert charging.any() and discharging.any()
    assert (s.loc[charging, "import_kw"] < 1e-9).all()
    assert (s.loc[discharging, "export_kw"] < 1e-9).all()
    assert (
        s.loc[charging, "battery_kw"]
        <= (s["pv_kw"] - s["load_kw"] - battery.standby_kw)[charging] + 1e-9
    ).all()


def _ytd_netting_room_kwh(year, frame, battery) -> float:
    """Netting headroom built up in ``year`` before ``frame`` starts, in kWh.

    Taken from the synthetic year's own data: import minus export of the quarters
    before the window, without a battery. A June week then starts with the room
    January to May leaves, as a real household would, instead of zero.
    """
    before = year.loc[year.index < frame.index[0]]
    if before.empty:
        return 0.0
    flows = simulate(before, TariffParams.scenario("2027"), battery, NoBattery()).steps
    return max(0.0, float((flows["import_kw"] - flows["export_kw"]).sum()) * DT_H)


@pytest.mark.parametrize("room_case", ["zero", "ytd"])
@pytest.mark.parametrize("scenario", ["2027", "2026"])
@pytest.mark.parametrize("which", ["week", "winter_week"])
def test_lp_beats_self_consumption(request, year, battery, scenario, which, room_case):
    frame = request.getfixturevalue(which)
    # Both strategies settle with the same year-to-date room (only used in 2026):
    # either none, or the room the synthetic year leaves before the window.
    room = 0.0 if room_case == "zero" else _ytd_netting_room_kwh(year, frame, battery)
    tariff = TariffParams.scenario(scenario, ytd_netting_room_kwh=room)
    base = simulate(frame, tariff, battery, SelfConsumption())
    # The 2026 netting needs the chronological room, or the LP would plan against a
    # more generous rule than the one it is settled with.
    lp_strat = PerfectForesightLP(
        frame, tariff, battery, chronological_netting=True, time_limit_s=60
    )
    lp = simulate(frame, tariff, battery, lp_strat)
    check_balance(lp, battery)
    assert lp.summary["total_cost_eur"] <= base.summary["total_cost_eur"] + 1e-6
    assert lp.summary["total_cost_eur"] < base.summary["total_cost_eur"] - 0.05
    # The chronological MIP of a 2026 week may stop at its time limit with a feasible
    # plan (the assertions above still hold); every other case must reach Optimal.
    allowed = {"Optimal", "Time limit reached"} if scenario == "2026" else {"Optimal"}
    assert lp_strat.diagnostics["statuses"] <= allowed
    none = simulate(frame, tariff, battery, NoBattery())
    assert lp.summary["total_cost_eur"] < none.summary["total_cost_eur"]


def test_lp_rolling_windows_run_and_respect_limits(week, battery, tariff):
    strat = PerfectForesightLP(
        week, tariff, battery, window_steps=3 * 96, commit_steps=96
    )
    res = simulate(week, tariff, battery, strat)
    check_balance(res, battery)
    assert strat.diagnostics["solves"] == 7
    full = simulate(week, tariff, battery, PerfectForesightLP(week, tariff, battery))
    # more foresight can only help (small tolerance for the model mismatch)
    assert full.summary["total_cost_eur"] <= res.summary["total_cost_eur"] + 0.5


def test_lp_binary_excludes_simultaneous_charge_discharge(week, battery, tariff):
    short = week.iloc[: 2 * 96]
    strat = PerfectForesightLP(short, tariff, battery, binary=True, time_limit_s=60)
    res = simulate(short, tariff, battery, strat)
    check_balance(res, battery)
    assert strat.diagnostics["simultaneous_steps"] == 0
    relaxed = PerfectForesightLP(short, tariff, battery)
    res2 = simulate(short, tariff, battery, relaxed)
    assert res.summary["total_cost_eur"] == pytest.approx(
        res2.summary["total_cost_eur"], abs=0.2
    )


def test_lp_terminal_soc_not_below_start(week, battery, tariff):
    res = simulate(week, tariff, battery, PerfectForesightLP(week, tariff, battery))
    # model mismatch (true efficiencies) may cost a little SoC; stay within 1 kWh
    assert res.steps["soc_kwh"].iloc[-1] >= battery.initial_soc_kwh - 1.0
