"""The LP bounds each step's charge by the SoC-dependent ceiling table.

Synthetic data only: a 22.8 kWh pack at 40 %, 9.5 kW scalar limit and a table
that falls to 6 kW at 94 % and 2.5 kW at 97 %.
"""

from __future__ import annotations

import dataclasses
import math

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
    valid_charge_ceiling_bands,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan

N = 40
DT = 0.25
CAP = 22.8
SCALAR = 9.5
TABLE = (
    (0.0, 9.5),
    (50.0, 9.5),
    (70.0, 9.5),
    (80.0, 9.5),
    (90.0, 9.5),
    (94.0, 6.0),
    (97.0, 2.5),
)


def _battery(table=()) -> BatterySpec:
    return BatterySpec(
        capacity_kwh=CAP,
        min_soc_frac=0.1,
        max_soc_frac=1.0,
        max_charge_kw=SCALAR,
        max_discharge_kw=10.0,
        bands=(EfficiencyBand(10.0, 0.97, 0.97),),
        charge_ceiling_bands=table,
    )


def _problem(battery, **kw) -> Problem:
    # Cheap for the last 12 night quarters (equal price), dear and loaded after.
    price = [0.30] * 20 + [0.10] * 12 + [0.40] * 8
    base = {
        "steps": N,
        "step_h": DT,
        "import_price": price,
        "export_price": [0.02] * N,
        "load_kwh": [0.1] * 32 + [3.0] * 8,
        "pv_kwh": [0.0] * N,
        "battery": battery,
        "inverter": InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        "soc0_kwh": 0.4 * CAP,
        "allow_grid_charging": True,
    }
    base.update(kw)
    return Problem(**base)


def _step_ceiling_kw(pct: float) -> float:
    kw = SCALAR
    for start, value in TABLE:
        if pct >= start:
            kw = value
    return kw


def _starts(plan, soc0):
    return [soc0, *(s.soc_kwh for s in plan.steps[:-1])]


def test_each_quarter_respects_the_ceiling_at_its_start_soc():
    battery = _battery(TABLE)
    problem = _problem(battery)
    plan = solve_plan(problem)
    assert battery.charge_ceiling_envelope()
    for step, soc in zip(plan.steps, _starts(plan, problem.soc0_kwh), strict=True):
        kw = step.charge_ac_kwh / DT
        assert kw <= _step_ceiling_kw(100.0 * soc / CAP) + 1e-6
    assert plan.steps[-1].charge_ac_kwh / DT < SCALAR - 1.0


def test_energy_the_taper_refuses_moves_to_earlier_equal_price_quarters():
    scalar_plan = solve_plan(_problem(_battery()))
    table_plan = solve_plan(_problem(_battery(TABLE)))
    cheap_end = 31
    # The taper physically allows the pack to fill by the end of the cheap window.
    assert table_plan.steps[cheap_end].soc_kwh >= (
        scalar_plan.steps[cheap_end].soc_kwh - 0.05
    )

    # The scalar plan starts later and charges at full power into the top;
    # the table plan starts earlier (same or lower price) instead.
    def first(plan):
        return next(i for i, s in enumerate(plan.steps) if s.charge_ac_kwh > 0)

    assert first(table_plan) < first(scalar_plan)
    assert table_plan.steps[cheap_end].charge_ac_kwh / DT < SCALAR - 1.0
    assert scalar_plan.steps[cheap_end].charge_ac_kwh / DT == pytest.approx(SCALAR)


def test_empty_or_invalid_tables_equal_the_scalar_plan():
    base = solve_plan(_problem(_battery()))
    bad = {
        "above scalar": ((0.0, 12.0), (94.0, 6.0)),
        "nan": ((0.0, 9.5), (94.0, math.nan)),
        "inf": ((0.0, math.inf), (94.0, 6.0)),
        "negative": ((0.0, 9.5), (94.0, -1.0)),
        "zero": ((0.0, 9.5), (94.0, 0.0)),
        "rising": ((0.0, 5.0), (94.0, 9.0)),
        "one row": ((94.0, 5.0),),
        "unsorted": ((94.0, 5.0), (0.0, 9.0)),
        "start at 100": ((0.0, 9.5), (100.0, 5.0)),
        "garbage": (("x", "y"), (1, 2)),
    }
    for name, table in bad.items():
        spec = _battery(table)
        assert spec.charge_ceiling_bands == (), name
        assert spec.charge_ceiling_envelope() == (), name
        plan = solve_plan(_problem(spec))
        assert [s.charge_ac_kwh for s in plan.steps] == pytest.approx(
            [s.charge_ac_kwh for s in base.steps]
        ), name
    assert valid_charge_ceiling_bands(None, 9.5) == ()


def test_envelope_never_exceeds_the_table_or_the_scalar():
    lines = _battery(TABLE).charge_ceiling_envelope()
    assert len(lines) >= 2
    for pct in [x / 2 for x in range(0, 201)]:
        value = min(a + b * pct for a, b in lines)
        assert value <= SCALAR + 1e-9
        assert value > 0.0
        if pct >= TABLE[0][0]:
            assert value <= _step_ceiling_kw(pct) + 1e-9, pct


def test_non_concave_table_is_lowered_not_raised():
    table = ((0.0, 9.5), (90.0, 9.5), (94.0, 6.0), (97.0, 4.0))
    lines = _battery(table).charge_ceiling_envelope()
    for pct in [x / 2 for x in range(0, 200)]:
        value = min(a + b * pct for a, b in lines)
        expect = [k for s, k in table if pct >= s][-1]
        assert value <= expect + 1e-9, pct


def test_reserve_floor_and_discharge_are_unchanged_by_the_table():
    # No charging is worthwhile here (dear everywhere), the pack discharges.
    kw = {"import_price": [0.4] * N, "load_kwh": [1.0] * N, "soc0_kwh": 0.9 * CAP}
    a = solve_plan(_problem(_battery(), **kw))
    b = solve_plan(_problem(_battery(TABLE), **kw))
    assert [s.discharge_ac_kwh for s in b.steps] == pytest.approx(
        [s.discharge_ac_kwh for s in a.steps]
    )
    assert min(s.soc_kwh for s in b.steps) >= 0.1 * CAP - 1e-6
    assert max(s.discharge_ac_kwh for s in b.steps) <= 10.0 * DT + 1e-6


def test_solve_time_on_a_96_step_problem_is_reasonable():
    import time

    price = ([0.30] * 48 + [0.10] * 24 + [0.40] * 24)[:96]
    problem = dataclasses.replace(
        _problem(_battery(TABLE)),
        steps=96,
        import_price=price,
        export_price=[0.02] * 96,
        load_kwh=[0.1] * 72 + [3.0] * 24,
        pv_kwh=[0.0] * 96,
    )
    start = time.perf_counter()
    solve_plan(problem)
    assert time.perf_counter() - start < 30.0
