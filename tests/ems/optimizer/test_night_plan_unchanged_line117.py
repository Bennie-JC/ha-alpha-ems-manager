"""Shadow check: hold settlement fields never reach the night plan (invented data).

The settlement (``settled_kwh``, ``cash``, ``max_dischargeable_kwh``) is report
only. The same synthetic night Problem gives the same battery rows and reserve
whether settlement fields exist or not.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
    HoldDecision,
    encode_settlement,
    settle_hold,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan

from ..integration.conftest import requires_solver

pytestmark = requires_solver

START = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)
ETA = 0.95
OPTIMIZER_DIR = Path(t.__file__).parents[1] / "optimizer"


def _night_problem() -> Problem:
    n = 16  # four dark hours, low load, cheap then dear import
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.10] * 8 + [0.30] * 8,
        export_price=[0.05] * 8 + [0.25] * 8,
        load_kwh=[0.1] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, ETA, ETA),),
            standby_kw=0.04,
            wear_eur_per_dc_kwh=0.02,
        ),
        inverter=InverterSpec(max_ac_kw=20.0, curtail_supported=False),
        soc0_kwh=5.0,
    )


def _rows(plan):
    rows = t.plan_to_quarter_rows(plan, START, True)
    return [(r.action, t.row_battery_state(r)) for r in rows] + [
        (s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps
    ]


def _reserve(plan, problem) -> tuple[float, float]:
    return (
        problem.battery.capacity_kwh * problem.battery.min_soc_frac,
        min(s.soc_kwh for s in plan.steps),
    )


def test_night_plan_identical_with_and_without_settled_kwh_fields() -> None:
    problem = _night_problem()
    before = solve_plan(problem)

    # Settlement fields are produced and encoded between the two solves.
    settlement = settle_hold(
        HoldDecision("q1", "q2", 50.0, 50.0, 4.0),
        {"q1": 0.10, "q2": 0.30},
        0.02,
        81.0,
        max_dischargeable_kwh=0.3,
    )
    raw = encode_settlement(settlement)
    assert raw["settled_kwh"] == 0.3 and raw["cash"] is False

    after = solve_plan(_night_problem())
    assert _rows(after) == _rows(before)
    assert _reserve(after, problem) == _reserve(before, problem)


@pytest.mark.parametrize("name", ["settled_kwh", "max_dischargeable_kwh", "cash"])
def test_night_plan_modules_never_read_the_settled_kwh_fields(name: str) -> None:
    offenders = [
        p.name
        for p in OPTIMIZER_DIR.rglob("*.py")
        if f'"{name}"' in p.read_text() or f".{name}" in p.read_text()
    ]
    assert offenders == []


def test_night_plan_unchanged_by_next_action_charge_display(monkeypatch) -> None:
    """next_action and economic_action display helper reads, mutates nothing (#4782)."""
    import copy
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor as s
    from custom_components.alpha_ems_manager.normalization import PowerFlows

    problem = _night_problem()
    before = solve_plan(problem)
    snapshot = copy.deepcopy(before)
    view = SimpleNamespace(plan=before, anchor=START, step_h=0.25)
    monkeypatch.setattr(s.dt_util, "utcnow", lambda: START)
    coordinator = SimpleNamespace(
        read_soc_percent=lambda: 99.2,
        read_flows=lambda: PowerFlows(house_load_w=1090.0, pv_w=220.0),
        lp_plan_view=lambda: view,
        battery_held_at_floor=lambda: False,
    )
    rows_before = _rows(before)

    assert s._charge_impossible_now(coordinator) is True
    s._held_at_reserve(coordinator)

    assert before == snapshot
    assert _rows(before) == rows_before
    after = solve_plan(_night_problem())
    assert _rows(after) == rows_before
    assert _reserve(after, problem) == _reserve(before, problem)


def test_night_plan_unchanged_by_runner_hold_cap(monkeypatch) -> None:
    """A hold closed through ``_hold_close`` with the cap changes only the row (#4783).

    Mode: shadow. Default configuration, same synthetic night Problem.
    """
    from datetime import timedelta
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.insight.explain import Action

    from ...test_hold_settlement_capture import _rig, _round

    problem = _night_problem()
    before = solve_plan(problem)

    t0 = datetime(2026, 12, 20, 22, 0, tzinfo=UTC)
    runner, coord, inputs, outcome = _rig(monkeypatch, None)
    coord.config = SimpleNamespace(
        battery_round_trip_efficiency_percent=81.0,
        battery_max_discharge_kw=5.0,
        max_export_kw=0.4,
    )
    inputs.problem.load_kwh = [0.1] * 12
    _round(runner, coord, inputs, outcome, Action.HOLD, t0)
    _round(runner, coord, inputs, outcome, Action.DISCHARGE, t0 + timedelta(minutes=15))
    assert runner.hold_cap_reason is None  # the cap was computed and fed

    after = solve_plan(_night_problem())
    assert _rows(after) == _rows(before)
    assert _reserve(after, problem) == _reserve(before, problem)
