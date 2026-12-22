"""EV shadow record: would-be charger command in diagnostics, never sent."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent

from .test_ems_ev_bridge import OPTS
from .test_ems_shadow_runner import NOW, _coordinator, _view


def _coord(state="on", kw=3.0, options=None):
    def solver(problem, seconds):
        return SimpleNamespace(
            steps=problem.steps,
            loads={"ev": (kw,) * problem.steps},
        )

    coord = _coordinator(solver)
    states = MagicMock()
    states.get.return_value = None if state is None else SimpleNamespace(state=state)
    coord.hass.states = states
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=OPTS if options is None else options)
    return coord


def _fixed_side_plan(monkeypatch, kw):
    """Pin the side plan to ``kw`` in every quarter (the LP no longer plans it)."""
    monkeypatch.setattr(
        ems_runner,
        "shadow_side_plan",
        lambda charger, prices: (kw,) * len(prices),
    )


def _run(coord, now=NOW):
    asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))


def test_connected_charger_records_intent_and_diagnostics_block(monkeypatch):
    _fixed_side_plan(monkeypatch, 3.0)
    coord = _coord()
    _run(coord)
    shadow = coord.ems_shadow.ev_plan
    assert shadow.intent.on and shadow.planned_kw == 3.0
    assert shadow.would_be_limit_w == 3000.0
    assert shadow.reason_off is None
    block = shadow.diagnostics()
    assert block["intent"] == "limit" and block["cycles"] == 1


def test_below_min_is_off(monkeypatch):
    _fixed_side_plan(monkeypatch, 0.5)
    coord = _coord()
    _run(coord)
    shadow = coord.ems_shadow.ev_plan
    assert not shadow.intent.on
    assert shadow.reason_off == "below_min"
    assert shadow.would_be_limit_w is None


def test_not_connected_and_unknown_reasons():
    for state, reason in (("off", "not_connected"), ("unavailable", "state_unknown")):
        coord = _coord(state)
        _run(coord)
        assert coord.ems_shadow.ev_plan.reason_off == reason
        assert not coord.ems_shadow.ev_plan.intent.on


def test_cycles_increase_by_one_per_refresh():
    coord = _coord()
    for n in range(1, 5):
        _run(coord)
        assert coord.ems_shadow.ev_plan.cycles == n


def test_no_service_call_over_96_cycles():
    coord = _coord()
    for i in range(96):
        _run(coord, NOW + timedelta(minutes=i))
    assert coord.ems_shadow.ev_plan.cycles == 96
    coord.hass.services.async_call.assert_not_called()


def test_planning_off_has_no_shadow_record():
    coord = _coord(options={**OPTS, "ev_planning_enabled": False})
    _run(coord)
    assert coord.ems_shadow.ev_plan is None
    assert coord.ems_shadow._ev_cycles == 0


async def test_diagnostics_block_only_when_planning_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    runner = setup_integration.runtime_data.ems_shadow
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert "ev_shadow" not in payload
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 3000.0, 4.3, NOW), 3.0, 3000.0, None, 1
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["ev_shadow"]["intent"] == "limit"
    assert payload["ev_shadow"]["cycles"] == 1


def test_trial_publishes_would_write_with_zero_service_calls() -> None:
    coord = _coord()
    coord.control_mode = "trial"
    _run(coord)
    runner = coord.ems_shadow
    assert runner.ev_plan.would_write is runner.ev_plan.intent.on
    assert runner.would_write["ev"] == {
        "would_write": runner.ev_plan.intent.on,
        "mode": "trial",
    }
    coord.hass.services.async_call.assert_not_called()


def test_one_ev_plan_per_cycle() -> None:
    coord = _coord()
    coord.control_mode = "trial"
    _run(coord)
    assert coord.ems_shadow._ev_cycles == 1


def test_would_write_is_cleared_when_planning_is_off() -> None:
    coord = _coord(options={**OPTS, "ev_planning_enabled": False})
    coord.control_mode = "trial"
    coord.ems_shadow.would_write["ev"] = {"would_write": True, "mode": "trial"}
    _run(coord)
    assert coord.ems_shadow.would_write.get("ev") is None


async def test_diagnostics_publish_would_write_map(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    runner = setup_integration.runtime_data.ems_shadow
    runner.would_write["boiler"] = {"would_write": True, "mode": "trial"}
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["would_write"]["boiler"] == {"would_write": True, "mode": "trial"}


def test_ev_off_intent_counts_as_would_write_while_a_limit_is_in_force(
    monkeypatch,
) -> None:
    _fixed_side_plan(monkeypatch, 0.5)  # below the minimum: the intent is off
    coord = _coord()
    coord.control_mode = "trial"
    _run(coord)
    assert coord.ems_shadow.would_write["ev"]["would_write"] is False
    coord.ems_shadow.ev_write.last_written = (6.0, 6.0, 6.0)
    _run(coord)
    assert coord.ems_shadow.would_write["ev"]["would_write"] is True


def test_one_cycle_solves_one_joint_plan() -> None:
    calls = []

    def solver(problem, seconds):
        calls.append(problem)
        return SimpleNamespace(
            steps=problem.steps, loads={"ev": (3.0,) * problem.steps}
        )

    coord = _coordinator(solver)
    coord.hass.states = MagicMock()
    coord.hass.states.get.return_value = SimpleNamespace(state="on")
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=OPTS)
    coord.control_mode = "trial"
    _run(coord)
    assert len(calls) == 1
    assert coord.ems_shadow._ev_cycles == 1
    coord.hass.services.async_call.assert_not_called()
