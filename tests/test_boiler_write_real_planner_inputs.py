"""The boiler writer works on a real ``PlannerInputs`` (no ``boiler`` field)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_DEVICE,
    CONF_PERMIT_BOILER,
    CONTROL_MODE_ACTIVE,
    DEFAULT_BOILER_T_MIN_C,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs
from tests.test_boiler_real_signal import SIGNAL, T0, _coord, _snap

OPTIONS = {
    **SIGNAL,
    CONF_PERMIT_BOILER: True,
    CONF_BOILER_DEVICE: "water_heater.synthetic",
}


def _real_inputs() -> PlannerInputs:
    inp = r.boiler_from_options(_coord({"sensor.tank": "48.0"}), SIGNAL)
    inputs = b.build_problem_inputs(_snap(inp)).inputs
    assert isinstance(inputs, PlannerInputs)
    assert not hasattr(inputs, "boiler")
    return inputs


def _hass() -> MagicMock:
    hass = MagicMock()
    attrs = {"temperature": 50, "min_temp": 30, "max_temp": 75}
    hass.states.get.return_value = SimpleNamespace(state="eco", attributes=attrs)

    async def call(domain, service, data, blocking=False):
        attrs["temperature"] = data["temperature"]

    hass.services.async_call = AsyncMock(side_effect=call)
    return hass


def _cycle(runner, hass, kw, mode=CONTROL_MODE_ACTIVE):
    coord = SimpleNamespace(
        hass=hass,
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=OPTIONS),
        boiler_write_store=None,
    )
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [kw, kw]})
    )
    asyncio.run(runner._write_boiler(coord, T0, _real_inputs(), outcome))


def test_helper_prefers_inputs_boiler_then_problem_load_then_none() -> None:
    marker = object()
    assert r._planned_boiler(SimpleNamespace(boiler=marker)) is marker
    load = r._planned_boiler(_real_inputs())
    assert isinstance(load, BoilerBufferLoad)
    assert r._planned_boiler(SimpleNamespace()) is None
    no_load = SimpleNamespace(problem=SimpleNamespace(loads=()))
    assert r._planned_boiler(no_load) is None


def test_planned_row_writes_once_then_unchanged() -> None:
    runner, hass = r.ShadowRunner(), _hass()
    _cycle(runner, hass, 2.0)
    hass.services.async_call.assert_awaited_once()
    args = hass.services.async_call.await_args.args
    assert args[:2] == ("water_heater", "set_temperature")
    assert args[2]["temperature"] == r._planned_boiler(_real_inputs()).t_max_c
    hass2 = _hass()
    hass2.states.get.return_value = hass.states.get.return_value
    _cycle(runner, hass2, 2.0)
    hass2.services.async_call.assert_not_called()


def test_idle_row_writes_base_setpoint() -> None:
    runner, hass = r.ShadowRunner(), _hass()
    _cycle(runner, hass, 0.0)
    hass.services.async_call.assert_awaited_once()
    temp = hass.services.async_call.await_args.args[2]["temperature"]
    assert temp == DEFAULT_BOILER_T_MIN_C


@pytest.mark.parametrize("mode", ["shadow", "off"])
def test_non_active_mode_writes_nothing(mode) -> None:
    hass = _hass()
    _cycle(r.ShadowRunner(), hass, 2.0, mode=mode)
    hass.services.async_call.assert_not_called()


def test_tiny_negative_lp_value_is_clamped() -> None:
    runner = r.ShadowRunner()
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [-1e-9]})
    )
    intent = runner._boiler_intent_for(T0, outcome, _real_inputs())
    assert intent is not None
