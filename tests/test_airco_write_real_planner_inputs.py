"""The airco writer on a REAL ``PlannerInputs`` (no stub attributes)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.assets.airco import AircoLoad
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs
from tests.test_airco_write_site import _hass, _options
from tests.test_ems_bridge_airco import T0, _inputs, _snap

NOW = datetime(2027, 1, 5, 8, 0, tzinfo=UTC)


def _real(t: float, *, rooms: tuple[str, ...] = ()) -> PlannerInputs:
    if rooms:
        kw = {"aircos": tuple(_inputs(t) for _ in rooms), "airco_room_ids": rooms}
    else:
        kw = {"airco": _inputs(t)}
    res = b.build_problem_inputs(_snap(**kw))
    assert res.reason == "ok"
    assert isinstance(res.inputs, PlannerInputs)
    for name in ("airco", "aircos", "airco_room_ids"):
        assert not hasattr(res.inputs, name)
    return res.inputs


def _outcome(**loads):
    series = {k: [v, v] for k, v in loads.items()}
    return SimpleNamespace(status="ok", plan=SimpleNamespace(loads=series))


def _cycle(inputs, *, mode="active", options=None, kw=2.0):
    runner = ems_runner.ShadowRunner()
    hass = _hass()
    coord = SimpleNamespace(
        hass=hass,
        control_mode=mode,
        entry=SimpleNamespace(data={}, options=options or _options()),
        airco_write_store=None,
    )
    asyncio.run(runner._write_airco(coord, NOW, inputs, _outcome(airco=kw)))
    return runner, hass


def test_single_path_writes_heat_on_real_inputs():
    _, hass = _cycle(_real(10.0))
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2]["hvac_mode"] == "heat"


def test_cool_on_hot_outdoor_temperature():
    _, hass = _cycle(_real(25.0))
    assert hass.services.async_call.await_args.args[2]["hvac_mode"] == "cool"


def test_dead_band_gives_no_mode_and_no_call():
    runner, hass = _cycle(_real(16.0))
    assert runner._airco_intent.mode == "off"
    hass.services.async_call.assert_not_called()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "shadow"},
        {"mode": "off"},
        {"options": {"airco_control_enabled": False, "airco_device": "x"}},
    ],
)
def test_closed_gates_make_no_call(kwargs):
    _, hass = _cycle(_real(10.0), **kwargs)
    hass.services.async_call.assert_not_called()


def test_per_room_path_resolves_room_load():
    inputs = _real(10.0, rooms=("a", "b"))
    runner = ems_runner.ShadowRunner()
    intent = runner._airco_intent_for(
        NOW, _outcome(airco=1.0, airco_2=2.0), inputs, "b"
    )
    assert intent is not None and intent.mode == "heat"
    assert runner._airco_room_intents["b"] is intent
    assert runner._airco_intent_for(NOW, _outcome(airco=1.0), inputs, "zzz") is None


def test_room_plan_kw_on_real_inputs():
    inputs = _real(10.0, rooms=("a", "b"))
    out = ems_runner.ShadowRunner()._room_plan_kw(
        inputs, _outcome(airco=1.0, airco_2=2.5)
    )
    assert out == {"a": 1.0, "b": 2.5}


def test_no_airco_load_means_no_write():
    res = b.build_problem_inputs(_snap())
    _, hass = _cycle(res.inputs)
    hass.services.async_call.assert_not_called()
    assert T0 and not [x for x in res.inputs.problem.loads if isinstance(x, AircoLoad)]
