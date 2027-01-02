"""Guard: the boiler writer reaches its gates on a real ``PlannerInputs``.

A silent early return before the permit/mode gates once kept the writer idle for
a week because the tests used hand-made inputs. Here the inputs come from
``ems_runner.build_problem_inputs`` (no ``SimpleNamespace`` for them); only the
planned boiler load is placed into ``problem.loads``, where production has it.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import boiler_write, ems_runner
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs

from .test_boiler_write_site import _hass
from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

OPTIONS = {"permit_boiler": True, "boiler_device": "water_heater.synthetic"}


def _real_inputs() -> PlannerInputs:
    coord = _coordinator(_lp_solver)
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    inputs = ems_runner.build_problem_inputs(snap).inputs
    steps = 4
    boiler = BoilerBufferLoad(
        steps=steps,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=60.0,
        start_temp_c=50.0,
        loss_per_step=0.001,
        t_amb_c=(20.0,) * steps,
        draw_kwh_th=(0.0,) * steps,
    )
    return replace(inputs, problem=replace(inputs.problem, loads=(boiler,)))


def _cycle(monkeypatch, options):
    inputs = _real_inputs()
    assert isinstance(inputs, PlannerInputs)
    hass = _hass()
    coord = SimpleNamespace(
        hass=hass,
        control_mode=CONTROL_MODE_ACTIVE,
        entry=SimpleNamespace(data={}, options=options),
        boiler_write_store=None,
    )
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [2.0, 2.0]})
    )
    calls = []
    real = boiler_write.boiler_write_decision

    def recording(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(boiler_write, "boiler_write_decision", recording)
    runner = ems_runner.ShadowRunner()
    asyncio.run(runner._write_boiler(coord, NOW, inputs, outcome))
    return runner, hass, calls


def test_real_inputs_reach_the_write_gates(monkeypatch):
    runner, hass, calls = _cycle(monkeypatch, OPTIONS)
    assert len(calls) == 1
    assert runner.boiler_write.last_result is not None
    assert runner.boiler_write.last_result.status == boiler_write.WRITTEN
    hass.services.async_call.assert_awaited_once()


def test_real_inputs_with_permit_off_record_a_skipped_result(monkeypatch):
    runner, hass, calls = _cycle(monkeypatch, {**OPTIONS, "permit_boiler": False})
    assert len(calls) == 1
    result = runner.boiler_write.last_result
    assert result is not None
    assert result.status == boiler_write.SKIPPED
    assert result.detail == "gate_closed"
    hass.services.async_call.assert_not_called()


def test_planned_boiler_is_found_on_real_inputs():
    assert ems_runner._planned_boiler(_real_inputs()) is not None
    assert not hasattr(_real_inputs(), "boiler")


@pytest.mark.parametrize("loads", [(), None])
def test_no_planned_boiler_is_none(loads):
    inputs = _real_inputs()
    inputs = replace(inputs, problem=replace(inputs.problem, loads=loads or ()))
    assert ems_runner._planned_boiler(inputs) is None
