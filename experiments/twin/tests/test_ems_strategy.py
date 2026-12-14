import json
from pathlib import Path

import numpy as np
import pytest
from twin import run
from twin.accounting import build_accounting
from twin.simulator import simulate
from twin.strategies import EmsLP, NoBattery
from twin.strategies import ems_lp as ems_lp_module


@pytest.fixture(scope="module")
def day(week_fc):
    return week_fc.iloc[96:192]  # one synthetic day with forecast columns


def test_runs_end_to_end_with_valid_actions(day, battery, tariff):
    s = EmsLP(battery, tariff)
    res = simulate(day, tariff, battery, s)
    assert s.diagnostics["solves"] == len(day) and s.diagnostics["failures"] == 0
    p = res.steps["setpoint_req_kw"].to_numpy()
    assert np.isfinite(p).all()
    assert (
        p.max() <= battery.max_charge_kw + 1e-6
        and p.min() >= -battery.max_discharge_kw - 1e-6
    )
    soc = res.steps["soc_kwh"].to_numpy()
    assert (
        soc.min() >= battery.soc_min_kwh - 1e-6
        and soc.max() <= battery.soc_max_kwh + 1e-6
    )


def test_goes_through_existing_accounting_with_soc_difference(day, battery, tariff):
    runs = {
        s.name: simulate(day, tariff, battery, s)
        for s in (NoBattery(), EmsLP(battery, tariff))
    }
    acc = build_accounting(runs, battery)["ems_lp"]["annual"]
    assert acc["soc_adjustment_eur"] != 0.0
    assert "soc_adjusted_net_cost_eur" in acc
    summ = runs["ems_lp"].summary
    assert "end_soc_kwh" in summ and "soc_adjusted_total_eur" in summ


@pytest.mark.parametrize(
    ("same", "label"), [(False, "near-upper-bound"), (True, "upper-bound")]
)
def test_run_output_keys_and_label(tmp_path_factory, monkeypatch, week_fc, same, label):
    monkeypatch.setattr(
        run, "load_data", lambda *a, **k: week_fc
    )  # synthetic CLI frames carry no forecast columns
    out = tmp_path_factory.mktemp("out")
    argv = [
        "--data",
        "synthetic",
        "--year",
        "2025",
        "--strategies",
        "no_battery,ems_lp",
        "--window",
        "2025-06-03:2025-06-03",
        "--out",
        str(out),
    ]
    if same:
        argv.append("--same-physics")
    assert run.main(argv) == 0
    s = json.loads((out / "summary.json").read_text())["strategies"]["ems_lp"]
    assert s["bound_label"] == label
    for k in ("end_soc_kwh", "soc_adjusted_total_eur", "lp_objective_eur"):
        assert k in s
    assert label in (out / "summary.md").read_text()


def test_does_not_import_the_twin_lp():
    src = Path(ems_lp_module.__file__).read_text()
    assert (
        "from .lp" not in src and "import lp" not in src and "solve_schedule" not in src
    )


def test_first_plan_length_is_recorded(week_fc):
    from twin.battery import BatteryParams
    from twin.simulator import simulate
    from twin.strategies import EmsLP
    from twin.tariff import TariffParams

    tariff, battery = TariffParams.scenario("2027"), BatteryParams()
    strat = EmsLP(battery, tariff)
    simulate(week_fc.iloc[:288], tariff, battery, strat)
    n = strat.diagnostics["objective_steps"]
    assert 0 < n <= 192
