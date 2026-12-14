"""The chronological netting room of the LP matches the simulator's settlement."""

import numpy as np
import pytest
from twin.simulator import simulate
from twin.strategies import PerfectForesightLP
from twin.strategies.lp import solve_schedule
from twin.tariff import TariffParams


def _settled_credit(frame, tariff, imp_kw, exp_kw):
    """The simulator's settlement (the tariff's chronological walk) of given flows."""
    spot = frame["spot_eur_kwh"].to_numpy(float)
    return tariff.net_metering_credit(
        frame.index.tz_localize(None).year.to_numpy(),
        imp_kw,
        exp_kw,
        tariff.import_price(spot),
        tariff.export_price(spot),
    )


def _solve(frame, tariff, battery, room=0.0, chrono=True, time_limit_s=30.0):
    spot = frame["spot_eur_kwh"].to_numpy(float)
    return solve_schedule(
        frame["load_kw"].to_numpy(float),
        frame["pv_kw"].to_numpy(float),
        np.asarray(tariff.import_price(spot), float),
        np.asarray(tariff.export_price(spot), float),
        frame.index.tz_localize(None).year.to_numpy(),
        battery.soc_min_kwh,
        battery,
        tariff,
        time_limit_s=time_limit_s,
        netting_room_kwh=room,
        chronological_netting=chrono,
    )


@pytest.mark.parametrize("which", ["week", "winter_week"])
@pytest.mark.parametrize("room", [0.0, 12.0])
def test_lp_credit_equals_settled_credit(request, battery, which, room):
    frame = request.getfixturevalue(which)
    tariff = TariffParams.scenario("2026", ytd_netting_room_kwh=room)
    _, _, info = _solve(frame, tariff, battery, room)
    settled = _settled_credit(frame, tariff, info["import_kw"], info["export_kw"])
    assert info["netting_credit_eur"] == pytest.approx(settled, abs=1e-6)


def test_yearly_cap_credit_is_optimistic(week, battery):
    """The old yearly cap credits more than the settlement pays for its own plan."""
    tariff = TariffParams.scenario("2026")
    info = _solve(week, tariff, battery, chrono=False)[2]
    settled = _settled_credit(week, tariff, info["import_kw"], info["export_kw"])
    assert info["netting_credit_eur"] > settled + 1e-3


def test_strategy_follows_chronological_flag(winter_week, battery):
    tariff = TariffParams.scenario("2026")
    frame = _short(winter_week)
    strat = PerfectForesightLP(
        frame, tariff, battery, chronological_netting=True, time_limit_s=600
    )
    res = simulate(frame, tariff, battery, strat)
    assert strat.diagnostics["statuses"] == {"Optimal"}
    assert strat.diagnostics["netting_credit_eur"] >= 0.0
    assert res.summary["total_cost_eur"] < 1e3


def _short(frame):
    """Two days: small enough for the MIP to reach Optimal well inside the limit."""
    return frame.iloc[: 2 * 96]


def _solve_optimal(frame, tariff, battery, room=0.0, chrono=True):
    info = _solve(frame, tariff, battery, room, chrono, time_limit_s=600)[2]
    # a time-limited solve would make the objective comparison load dependent
    assert info["status"] == "Optimal"
    return info


def test_starting_room_zero_nets_less_than_positive_room(winter_week, battery):
    frame, tariff = _short(winter_week), TariffParams.scenario("2026")
    low = _solve_optimal(frame, tariff, battery, 0.0)
    high = _solve_optimal(frame, tariff, battery, 30.0)
    assert high["objective"] <= low["objective"] + 0.01  # MIP gap 1e-4


def test_chronological_is_never_more_optimistic_than_yearly_cap(winter_week, battery):
    frame, tariff = _short(winter_week), TariffParams.scenario("2026")
    yearly = _solve_optimal(frame, tariff, battery, chrono=False)
    chrono = _solve_optimal(frame, tariff, battery, chrono=True)
    assert chrono["objective"] >= yearly["objective"] - 0.01  # MIP gap 1e-4


def test_timing_week(week, battery):
    """Solve time of the yearly cap against the chronological room (see README).

    The exact room needs binaries and is far slower on a week; it is therefore opt-in
    (``chronological_netting``) and capped by the solver time limit.
    """
    tariff = TariffParams.scenario("2026")
    t_year = _solve(week, tariff, battery, chrono=False)[2]["solve_time_s"]
    t_chrono = _solve(week, tariff, battery, chrono=True, time_limit_s=10)[2]
    print(
        f"timing week: yearly cap {t_year:.2f}s, "
        f"chronological {t_chrono['solve_time_s']:.2f}s ({t_chrono['status']})"
    )
    assert t_chrono["status"] in ("Optimal", "Time limit reached")
    assert t_year < 10
