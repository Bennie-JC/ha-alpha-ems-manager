import numpy as np
import pytest

from twin.frame import DT_H
from twin.simulator import simulate
from twin.strategies import NoBattery, SelfConsumption, Strategy


class Erratic(Strategy):
    """Wild requests (far beyond the limits, both signs) to exercise the clipping."""

    name = "erratic"

    def __init__(self, seed=0):
        self.rng = np.random.default_rng(seed)

    def decide(self, state, info):
        return float(self.rng.choice([-40.0, -3.0, -0.2, 0.0, 0.2, 3.0, 40.0]))


def check_balance(res, battery):
    s = res.steps
    sb = s.attrs["standby_kw"]
    grid = s["import_kw"] - s["export_kw"]
    np.testing.assert_allclose(grid, s["load_kw"] + sb - s["pv_kw"] + s["battery_kw"], atol=1e-9)
    assert (s["import_kw"] >= 0).all() and (s["export_kw"] >= 0).all()
    # never importing and exporting at once
    assert ((s["import_kw"] > 1e-12) & (s["export_kw"] > 1e-12)).sum() == 0
    # DC side: soc change equals charged minus discharged
    soc = np.concatenate([[battery.initial_soc_kwh], s["soc_kwh"].to_numpy()])
    np.testing.assert_allclose(np.diff(soc), s["dc_charged_kwh"] - s["dc_discharged_kwh"], atol=1e-9)
    # a step either charges or discharges
    assert ((s["dc_charged_kwh"] > 0) & (s["dc_discharged_kwh"] > 0)).sum() == 0


@pytest.mark.parametrize("strategy", [Erratic(1), SelfConsumption(), NoBattery()], ids=lambda s: s.name)
def test_balance_and_soc_limits(week, battery, tariff, strategy):
    res = simulate(week, tariff, battery, strategy)
    check_balance(res, battery)
    soc = res.steps["soc_kwh"]
    assert soc.min() >= battery.soc_min_kwh - 1e-9
    assert soc.max() <= battery.soc_max_kwh + 1e-9
    assert res.steps["battery_kw"].max() <= battery.max_charge_kw + 1e-9
    assert res.steps["battery_kw"].min() >= -battery.max_discharge_kw - 1e-9


def test_erratic_hits_both_limits(week, battery, tariff):
    res = simulate(week, tariff, battery, Erratic(2))
    assert res.steps["soc_kwh"].min() == pytest.approx(battery.soc_min_kwh)
    assert res.steps["soc_kwh"].max() == pytest.approx(battery.soc_max_kwh)


def test_no_battery_has_no_standby_and_no_cycles(week, battery, tariff):
    res = simulate(week, tariff, battery, NoBattery())
    assert res.summary["cycles"] == 0 and res.summary["degradation_eur"] == 0
    np.testing.assert_allclose(res.steps["import_kw"] - res.steps["export_kw"], week["load_kw"] - week["pv_kw"], atol=1e-9)


def test_cost_and_cycles_accounting(week, battery, tariff):
    res = simulate(week, tariff, battery, SelfConsumption())
    s = res.steps
    cost = ((s["import_kw"] * s["import_price"] - s["export_kw"] * s["export_price"]) * DT_H).sum()
    assert res.summary["grid_cost_eur"] == pytest.approx(cost)
    assert res.summary["cycles"] == pytest.approx(s["dc_discharged_kwh"].sum() / battery.capacity_kwh)
    assert res.summary["degradation_eur"] == pytest.approx(s["dc_discharged_kwh"].sum() * battery.degradation_eur_kwh)
    day = res.daily()
    assert day["grid_cost_eur"].sum() == pytest.approx(cost)
    assert len(day) == 7


def test_info_exposes_only_the_past_and_published_prices(week, battery, tariff):
    seen = []

    class Probe(Strategy):
        name = "probe"

        def decide(self, state, info):
            if state.step in (10, 60):  # 02:30 and 15:00 on day one
                seen.append((info.known_prices(), info.history(), info.ts))
            return 0.0

    simulate(week, tariff, battery, Probe())
    (early, hist, ts), (late, _, ts2) = seen
    assert len(hist) == 10 and hist.index[-1] < ts
    assert early.index[-1].date() == ts.date()  # before 13:00: only today
    assert late.index[-1].date() == (ts2 + __import__("pandas").Timedelta(days=1)).date()  # after 13:00: tomorrow too
