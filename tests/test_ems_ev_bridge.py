"""EV bridge in the shadow runner: charger entity to ``ev_reason``, no writes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.alpha_ems_manager import ems_runner

from .test_ems_shadow_runner import NOW, _coordinator, _view

OPTS = {
    "ev_planning_enabled": True,
    "ev_charger_entity": "binary_sensor.stub_charger",
    "ev_departure_time": "07:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def _ev_coordinator(state: str | None, options=None):
    solved = []

    def solver(problem, seconds):
        solved.append(problem)
        return SimpleNamespace(steps=problem.steps)

    coord = _coordinator(solver)
    states = MagicMock()
    states.get.return_value = None if state is None else SimpleNamespace(state=state)
    coord.hass.states = states
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=OPTS if options is None else options)
    return coord, solved


def _run(coord):
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))


def test_read_ev_state_returns_plain_values():
    hass = MagicMock()
    for raw, want in (
        ("on", True),
        ("off", False),
        ("unavailable", None),
        ("unknown", None),
        ("weird", None),
    ):
        hass.states.get.return_value = SimpleNamespace(state=raw)
        assert ems_runner.read_ev_state(hass, OPTS).connected is want
    hass.states.get.return_value = None
    assert ems_runner.read_ev_state(hass, OPTS).connected is None
    assert ems_runner.read_ev_state(hass, {}).connected is None


def test_connected_charger_adds_the_ev_and_calls_no_service():
    coord, solved = _ev_coordinator("on")
    _run(coord)
    assert coord.ems_shadow.ev_reason is None
    assert len(solved[0].loads) == 1
    coord.hass.services.async_call.assert_not_called()


def test_reasons_are_recorded_and_no_ev_is_planned():
    for state, reason in (
        ("off", "not_connected"),
        ("unavailable", "state_unknown"),
        (None, "state_unknown"),
    ):
        coord, solved = _ev_coordinator(state)
        _run(coord)
        assert coord.ems_shadow.ev_reason == reason
        assert solved[0].loads == ()


def test_disabled_plan_is_identical_to_the_plan_without_ev_options():
    off, solved_off = _ev_coordinator("on", {**OPTS, "ev_planning_enabled": False})
    none, solved_none = _ev_coordinator("on", {})
    _run(off)
    _run(none)
    assert off.ems_shadow.ev_reason == "disabled"
    assert solved_off[0] == solved_none[0]
    assert solved_off[0].loads == ()
