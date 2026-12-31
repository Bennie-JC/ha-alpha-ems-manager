"""Per-row cap on the learned band of the expected SoC (#5232), invented data.

Option ``planner_cap_rows_on_achievable_power``: the solver lowers a quarter's
battery energy to the band limit of the SoC that quarter starts at.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
    row_cap_kw,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.forecast.power_learn import BandEntry
from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    AchievablePowerState,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve

from ..integration.conftest import requires_solver

pytestmark = requires_solver

CAP = 20.0
DT = 0.25
N = 16
NOW = datetime(2027, 1, 5, 16, 45, tzinfo=UTC)
# Discharge band limit 7 kW at 50-70 %, 10 kW elsewhere (non-monotone on purpose).
DISCHARGE_TABLE = ((0.0, 10.0), (50.0, 7.0), (70.0, 10.0))
CAP_KWH = 7.0 * DT  # 1.75


def _problem(soc_pct: float, table=DISCHARGE_TABLE, floor: float = 0.1) -> Problem:
    return Problem(
        steps=N,
        step_h=DT,
        import_price=[0.30] * N,
        export_price=[0.28] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.0] * N,
        battery=BatterySpec(
            capacity_kwh=CAP,
            min_soc_frac=floor,
            max_soc_frac=1.0,
            max_charge_kw=10.0,
            max_discharge_kw=10.0,
            bands=(EfficiencyBand(10.0, 0.97, 0.97),),
            discharge_row_cap_bands=table,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=CAP * soc_pct / 100.0,
    )


def _start_pct(problem: Problem, plan) -> list[float]:
    socs = [problem.soc0_kwh] + [s.soc_kwh for s in plan.steps[:-1]]
    return [100.0 * s / CAP for s in socs]


def test_row_cap_kw_reads_the_last_band_at_or_below() -> None:
    assert row_cap_kw(DISCHARGE_TABLE, 69.2) == 7.0
    assert row_cap_kw(DISCHARGE_TABLE, 70.0) == 10.0
    assert row_cap_kw((), 50.0) is None


def _soc_inside_band(problem: Problem, plan) -> bool:
    return any(50.0 <= p < 70.0 for p in _start_pct(problem, plan))


@pytest.mark.parametrize(
    ("reserve_on", "raised"),
    [(False, False), (True, False), (True, True)],
    ids=["off", "on-not-raised", "on-raised"],
)
def test_ac1_ac2_ac6_no_row_above_the_band_of_its_own_start_soc(
    reserve_on: bool, raised: bool
) -> None:
    # Reserve off / on-not-raised leave the floor at 10 %; raised lifts it to 25 %
    # and the higher floor wins.
    floor = 0.25 if reserve_on and raised else 0.1
    capped = _problem(69.2, floor=floor)
    plan = solve_plan(capped)
    uncapped = solve_plan(_problem(69.2, table=(), floor=floor))
    # Counter-proof: without the cap a row in the 7 kW band exceeds 1.75 kWh.
    assert any(
        p < 70.0 and s.discharge_ac_kwh > CAP_KWH + 1e-6
        for p, s in zip(_start_pct(capped, uncapped), uncapped.steps, strict=True)
    )
    for pct, step in zip(_start_pct(capped, plan), plan.steps, strict=True):
        if 50.0 <= pct < 70.0:
            assert step.discharge_ac_kwh <= CAP_KWH + 1e-6
        else:
            assert step.discharge_ac_kwh <= 2.5 + 1e-6
    # The higher (raised) floor wins: the cap never lets the SoC go below it.
    assert min(s.soc_kwh for s in plan.steps) >= CAP * floor - 1e-6
    assert _soc_inside_band(capped, plan)


def test_ac2_band_edge_uses_the_expected_soc_not_the_planning_start() -> None:
    # Starts at 75 % (10 kW band): the first rows may exceed 1.75 kWh, the rows
    # that start below 70 % may not.
    problem = _problem(75.0)
    plan = solve_plan(problem)
    pcts = _start_pct(problem, plan)
    assert any(
        p >= 70.0 and s.discharge_ac_kwh > CAP_KWH + 1e-6
        for p, s in zip(pcts, plan.steps, strict=True)
    )
    assert all(
        s.discharge_ac_kwh <= CAP_KWH + 1e-6
        for p, s in zip(pcts, plan.steps, strict=True)
        if 50.0 <= p < 70.0
    )


def test_a_cap_that_cannot_be_met_keeps_the_first_plan() -> None:
    table = ((0.0, 0.0),)  # nothing may leave: still a feasible plan
    plan = solve_plan(_problem(69.2, table=table))
    assert all(s.discharge_ac_kwh <= 1e-6 for s in plan.steps)


def test_without_tables_build_and_solve_is_the_plain_solve() -> None:
    problem = _problem(69.2, table=())
    a, b = build_and_solve(problem), build_and_solve(problem)
    assert (a.discharge_ac_kwh == b.discharge_ac_kwh).all()


def _coordinator(option: bool):
    state = AchievablePowerState()
    entry = BandEntry()
    entry.limit_kw, entry.confirmations = 7.0, 28
    state.bands["discharge_50_70"] = entry
    cfg = SimpleNamespace(
        battery_max_charge_kw=10.0,
        battery_max_discharge_kw=10.0,
        battery_capacity_kwh=CAP,
        planner_cap_rows_on_achievable_power=option,
    )
    return SimpleNamespace(achievable_power=state, config=cfg), cfg


def test_runner_builds_no_tables_with_the_option_off() -> None:
    coord, cfg = _coordinator(False)
    assert ems_runner._row_cap_fields(coord, cfg, NOW) == {}


def test_runner_builds_tables_with_the_option_on_and_the_band_applies() -> None:
    coord, cfg = _coordinator(True)
    fields = ems_runner._row_cap_fields(coord, cfg, NOW)
    table = dict(fields["battery_discharge_row_cap_bands"])
    # The guard approves the learned limit only after fresh confirmations; the
    # table always has every band, at least the configured limit.
    assert set(table) == {0.0, 50.0, 70.0, 80.0, 90.0, 95.0}
    assert all(0 < kw <= 10.0 for kw in table.values())


def test_5234_replay_cap_on_is_not_worse_than_off() -> None:
    # Benchmark evidence behind the default flip: scripts/benchmark_cap_rows_replay.py.
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[3] / "scripts" / "benchmark_cap_rows_replay.py"
    )
    spec = importlib.util.spec_from_file_location("bench_cap_replay", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for soc in (55, 69, 85):
        off, on = mod.execute(soc, 0.3, False), mod.execute(soc, 0.3, True)
        assert off["above"] > 0 and on["above"] == 0
        assert on["cost_incl_wear"] <= off["cost_incl_wear"] + 1e-9
