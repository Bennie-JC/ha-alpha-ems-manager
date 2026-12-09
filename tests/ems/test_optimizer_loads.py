"""Flexible loads joined into the one shared LP: one solve per cycle."""

from __future__ import annotations

import highspy
import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.load import LoadRow, LoadSpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
    solve_plan,
)

N = 8
DT = 0.25
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)


class PowerLoad:
    """Synthetic load: one kW variable per step within [lo, hi]; optional energy cap."""

    def __init__(self, name, lo, hi, energy_max_kwh=None):
        self.spec = LoadSpec(
            name,
            steps=N,
            power_min_kw=lo,
            power_max_kw=hi,
            energy_max_kwh=energy_max_kwh,
            step_hours=DT,
        )

    def variables(self, n):
        return [f"p{t}" for t in range(n)]

    def bounds(self, n):
        return self.spec.power_bounds_kw()[:n]

    def rows(self, n, offset):
        if self.spec.energy_max_kwh is None:
            return []
        cols = tuple(range(offset, offset + n))
        return [LoadRow(cols, (DT,) * n, 0.0, self.spec.energy_max_kwh)]

    def contribution_kwh(self, solution):
        return [p * DT for p in solution]


def _problem(loads=()) -> Problem:
    return Problem(
        steps=N,
        step_h=DT,
        import_price=[0.1] * 4 + [0.5] * 4,
        export_price=[0.05] * N,
        load_kwh=[0.2] * N,
        pv_kwh=[0.0] * N,
        battery=BAT,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=2.0,
        loads=loads,
    )


@pytest.fixture
def solves(monkeypatch):
    """Counting wrapper around the solver's run call."""
    calls = {"n": 0}

    class Counting(highspy.Highs):
        def run(self):
            calls["n"] += 1
            return super().run()

    monkeypatch.setattr(highspy, "Highs", Counting)
    return calls


def test_zero_loads_equal_base_case() -> None:
    base = solve_plan(_problem())
    explicit = solve_plan(_problem(loads=[]))
    assert explicit.objective_eur == base.objective_eur
    assert explicit.steps == base.steps
    assert base.loads == {}
    # A load pinned at zero power changes nothing either.
    zero = solve_plan(_problem([PowerLoad("idle", 0.0, 0.0)]))
    assert zero.objective_eur == pytest.approx(base.objective_eur, abs=1e-9)
    for a, b in zip(zero.steps, base.steps, strict=True):
        assert a.import_kwh == pytest.approx(b.import_kwh, abs=1e-9)
        assert a.soc_kwh == pytest.approx(b.soc_kwh, abs=1e-9)


def test_constant_load_in_every_balance() -> None:
    base = build_and_solve(_problem())
    raw = build_and_solve(_problem([PowerLoad("const", 1.0, 1.0)]))
    assert raw.load_kw["const"] == pytest.approx([1.0] * N)
    for t in range(N):
        residual = (
            0.2
            + raw.charge_ac_kwh[t]
            + raw.export_kwh[t]
            + raw.forced_spill_kwh[t]
            + 1.0 * DT
            - raw.import_kwh[t]
            - raw.pv_used_kwh[t]
            - raw.discharge_ac_kwh[t]
        )
        assert abs(residual) < 1e-6
    assert raw.objective > base.objective


@pytest.mark.parametrize("count", [0, 1, 3])
def test_one_solve_per_cycle(solves, count) -> None:
    loads = [PowerLoad(f"l{i}", 0.0, 2.0, energy_max_kwh=1.0) for i in range(count)]
    plan = solve_plan(_problem(loads))
    assert solves["n"] == 1
    assert set(plan.loads) == {f"l{i}" for i in range(count)}


def test_optional_load_stays_off_when_it_only_costs() -> None:
    plan = solve_plan(_problem([PowerLoad("flex", 0.0, 4.0, energy_max_kwh=2.0)]))
    kw = np.array(plan.loads["flex"])
    assert (kw * DT).sum() <= 2.0 + 1e-6
    assert (kw * DT).sum() == pytest.approx(0.0, abs=1e-6)  # load only costs


def test_load_with_energy_floor_runs_in_cheap_steps() -> None:
    load = PowerLoad("flex", 0.0, 4.0)
    load.spec = LoadSpec("flex", N, 0.0, 4.0, energy_min_kwh=2.0, step_hours=DT)
    load.rows = lambda n, offset: [
        LoadRow(tuple(range(offset, offset + n)), (DT,) * n, 2.0, 2.0)
    ]
    plan = solve_plan(_problem([load]))
    kw = np.array(plan.loads["flex"])
    assert (kw * DT).sum() == pytest.approx(2.0, abs=1e-6)
    assert kw[:4].sum() > kw[4:].sum()


def test_invalid_loads_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        build_and_solve(_problem([PowerLoad("a", 0, 1), PowerLoad("a", 0, 1)]))
    bad = PowerLoad("b", 0, 1)
    bad.spec = LoadSpec("b", steps=N + 1, power_max_kw=1.0, step_hours=DT)
    with pytest.raises(ValueError, match="steps"):
        build_and_solve(_problem([bad]))
