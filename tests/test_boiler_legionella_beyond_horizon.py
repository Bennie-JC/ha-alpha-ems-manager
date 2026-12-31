"""A legionella deadline beyond the problem horizon must not drop the boiler.

Synthetic flat prices and loads only.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from tests.test_ems_bridge_boiler import _boiler, _fc, _snap

BY = 191  # due step inside the 192-step boiler window


def _short_snap(steps: int, **kw) -> b.BridgeSnapshot:
    return _snap(
        import_prices=(0.3,) * steps,
        export_prices=(0.1,) * steps,
        market_prices=(0.1,) * steps,
        load_forecast=_fc(steps, 0.2),
        pv_forecast=_fc(steps, 0.1),
        **kw,
    )


def _problem(steps: int, **boiler_kw):
    # Start at the comfort minimum with regular draws so the LP must heat.
    kw = {"start_temp_c": 45.0, "draw_kwh_th": (0.3,) * 192, **boiler_kw}
    snap = _short_snap(steps, boiler=_boiler(legionella_by_step=BY, **kw))
    res = b.build_problem_inputs(snap)
    assert res.reason == "ok"
    assert res.inputs.problem.steps == steps
    return res.inputs.problem


@pytest.mark.parametrize("steps", [96, 120, 160, 190])
def test_boiler_stays_in_the_problem_beyond_the_horizon(steps) -> None:
    problem = _problem(steps)
    (load,) = problem.loads
    assert isinstance(load, BoilerBufferLoad)
    assert load.legionella_by_step is None
    kw = solve_plan(problem).loads["boiler_buffer"]
    assert sum(1 for v in kw if v > 1e-9) > 0


def test_deadline_within_horizon_is_unchanged_and_applied() -> None:
    inp = _boiler(legionella_by_step=100)
    load = b._boiler_load(inp, 120)
    assert load.legionella_by_step == 100
    assert load.element_steps == inp.element_steps
    assert (
        b._boiler_load(_boiler(legionella_by_step=120), 120).legionella_by_step == 120
    )


def test_element_steps_are_clamped_to_the_horizon() -> None:
    load = b._boiler_load(_boiler(element_steps=frozenset({5, 119, 120, 180})), 120)
    assert load.element_steps == frozenset({5, 119})


def test_dropped_boiler_is_reported_as_failed() -> None:
    failed: list[str] = []
    snap = _snap(boiler=_boiler(draw_kwh_th=(0.0,) * 50))
    assert b.snapshot_devices(snap, 192, None, failed) == []
    assert failed == ["boiler"]
    res = b.build_problem_inputs(snap)
    assert res.device_build_failed == ("boiler",)


def test_no_boiler_is_not_reported() -> None:
    failed: list[str] = []
    assert b.snapshot_devices(_snap(), 192, None, failed) == []
    assert failed == []
