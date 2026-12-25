"""Shadow EV side plan: expected cost, LP neutrality (D-0435), sensor."""

from __future__ import annotations

import asyncio
import dataclasses
import math
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.ev.plan_view import (
    EvPlanView,
    expected_cost_eur,
)
from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
    shadow_side_plan,
)

from .test_ems_ev_bridge import OPTS, _ev_coordinator
from .test_ems_shadow_runner import NOW, _view

LIVE = {**OPTS, "ev_control_stage": "live"}


def _run(coord, now=NOW):
    asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))


# AC-1
def test_cost_is_sum_of_kwh_times_price():
    cost = expected_cost_eur([0.0, 4.0, 2.0], [0.3, 0.1, 0.2], 0.25)
    assert cost == pytest.approx(4.0 * 0.25 * 0.1 + 2.0 * 0.25 * 0.2)


def test_cost_is_none_when_a_planned_quarter_has_no_price():
    assert expected_cost_eur([1.0, 1.0], [0.1, None], 0.25) is None
    assert expected_cost_eur([1.0, 1.0], [0.1, math.nan], 0.25) is None
    assert expected_cost_eur([1.0, 1.0], [0.1], 0.25) is None


def test_unpriced_quarter_without_energy_is_fine_and_empty_plan_costs_zero():
    assert expected_cost_eur([0.0, 1.0], [None, 0.2], 0.25) == pytest.approx(0.05)
    assert expected_cost_eur([0.0, 0.0], [None, None], 0.25) == 0.0


def test_cost_stops_at_departure():
    assert expected_cost_eur([1.0, 1.0], [0.1, None], 0.25, 1) == pytest.approx(0.025)


def test_side_plan_takes_cheapest_quarters_and_delivers_the_need():
    charger = EvCharger(
        steps=4,
        plugged_in=True,
        departure_step=4,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )
    prices = [0.3, 0.1, 0.2, 0.1]
    prices_copy = list(prices)
    plan = shadow_side_plan(charger, prices)
    assert plan == (0.0, 4.0, 0.0, 4.0)
    assert prices == prices_copy


def test_side_plan_unknown_price_sorts_last_and_departure_limits():
    charger = EvCharger(
        steps=4,
        plugged_in=True,
        departure_step=3,
        required_kwh=1.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )
    plan = shadow_side_plan(charger, [math.nan, 0.5, 0.4, 0.1])
    assert plan[3] == 0.0 and plan[0] == 0.0 and plan[2] == 4.0


# AC-4 / AC-5 / AC-6
def _problem_fields(problem):
    return {f.name: getattr(problem, f.name) for f in dataclasses.fields(problem)}


def test_shadow_ev_leaves_the_lp_input_identical():
    on, solved_on = _ev_coordinator("on")
    off, solved_off = _ev_coordinator("on", {**OPTS, "ev_planning_enabled": False})
    _run(on)
    _run(off)
    assert on.ems_shadow._ev_spec is not None
    assert len(solved_on) == len(solved_off)
    for a, b in zip(solved_on, solved_off, strict=True):
        assert _problem_fields(a) == _problem_fields(b)
        assert a.loads == ()


def test_counter_proof_add_ev_in_shadow_changes_the_lp_input(monkeypatch):
    on, solved_on = _ev_coordinator("on")
    off, solved_off = _ev_coordinator("on", {**OPTS, "ev_planning_enabled": False})
    # The leak: the shadow runs as if live and feeds the EV load to the LP.
    # The stand-in takes the read-back argument the gate gained in #3896.
    monkeypatch.setattr(
        ems_runner, "ev_write_allowed", lambda options, readback=None: True
    )
    _run(on)
    monkeypatch.undo()
    _run(off)
    assert solved_on[0].loads != solved_off[0].loads
    assert _problem_fields(solved_on[0]) != _problem_fields(solved_off[0])


# AC-3
def test_no_service_call_over_8_cycles():
    coord, _ = _ev_coordinator("on")
    for i in range(8):
        _run(coord, NOW + timedelta(minutes=15 * i))
    coord.hass.services.async_call.assert_not_called()


def test_view_cost_matches_side_plan_in_shadow_and_is_none_when_live():
    coord, _ = _ev_coordinator("on")
    _run(coord)
    runner = coord.ems_shadow
    view = runner.ev_view
    kw, prices = runner._ev_side
    assert view.expected_cost_eur == pytest.approx(
        sum(k * 0.25 * p for k, p in zip(kw, prices, strict=True)), abs=1e-3
    )
    assert view.expected_cost_eur > 0
    live, _ = _ev_coordinator("on", LIVE)
    _run(live)
    assert live.ems_shadow._ev_side is None
    assert live.ems_shadow.ev_view.expected_cost_eur is None


# AC-2
def _sensor_coord(view):
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(ev_view=view),
        entry=SimpleNamespace(data={}, options={}),
        hass=SimpleNamespace(),
    )


def test_sensor_value_and_reason():
    view = EvPlanView(None, None, 0.0, None, None, expected_cost_eur=1.25)
    assert sensor_module._ev_expected_cost_value(_sensor_coord(view)) == 1.25
    empty = _sensor_coord(None)
    assert sensor_module._ev_expected_cost_value(empty) is None
    assert "unavailable_reason" in sensor_module._ev_expected_cost_attributes(empty)


def test_sensor_only_in_ev_plan_set():
    keys = {d.key for d in sensor_module.EV_PLAN_SENSORS}
    assert "ev_expected_cost" in keys
