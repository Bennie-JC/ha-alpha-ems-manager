# ruff: noqa: F811, E501
"""Replay of the 29-12 evening shape: a planned export row of the running quarter.

Four consecutive quarters (18:15, 18:30, 18:45, 19:00) carry an LP export row of
-7 kW with grid export targets 1.401, 1.417, 1.461 and 1.470 kWh. The frozen
schedule holds those quarters, so only the running-quarter refresh (#4940) can make
them executable. The test drives the real refresh and the real sixty-second tick
and spies (``wraps``, nothing is replaced) on ``Coordinator._setpoint_for`` (the
charge-only fallback, ``charge_only=True``) and on ``dispatch.decide`` as imported
by the coordinator (``decide_setpoint``), whose ``direction_gate`` branch zeroes a
required discharge. Synthetic figures only; the clock is the fixed test instant.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, timedelta
from unittest import mock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import DISPATCH_LIMIT_DYNAMIC_RESERVE
from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator as Coordinator,
)
from custom_components.alpha_ems_manager.dispatch import DISPATCH_LIMIT_DIRECTION_GATE
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import BATTERY_SOC, set_absorbing_snapshot, set_sensor
from .forecast_helpers import frozen
from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, t, tick
from .test_single_plan_authority_open_row import _export_view, _idle

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

TARGETS = {
    (18, 15): 1.401,
    (18, 30): 1.417,
    (18, 45): 1.461,
    (19, 0): 1.470,
}
#: -7 kW planned export is 1.75 kWh of battery discharge per quarter.
PLAN_KW = 7.0
QUARTER_IDS = [f"{h:02d}:{m:02d}" for h, m in TARGETS]


@contextmanager
def spies():
    """Spy on the real fallback and the real gate; both still run."""
    fallback, gate, intent = [], [], []
    real_fallback = Coordinator._setpoint_for
    real_decide = coordinator_module.decide_setpoint
    real_intent = coordinator_module.decide_for_intent

    def fallback_spy(self, target, now):
        result = real_fallback(self, target, now)
        fallback.append((now, result))
        return result

    def decide_spy(**kwargs):
        result = real_decide(**kwargs)
        gate.append((kwargs, result))
        return result

    def intent_spy(**kwargs):
        result = real_intent(**kwargs)
        intent.append((kwargs, result))
        return result

    with (
        mock.patch.object(coordinator_module, "decide_for_intent", intent_spy),
        mock.patch.object(Coordinator, "_setpoint_for", fallback_spy),
        mock.patch.object(coordinator_module, "decide_setpoint", decide_spy),
    ):
        yield fallback, gate, intent


async def _evening(hass, config_data, frank, surface, *, option=True):
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(
        c.config, execution_single_authority=True, export_running_quarter_row=option
    )
    box["targets"] = (
        pub(
            t(18, 0),
            t(19, 30),
            {t(18, 0): 0.5},
            "net_export",
            "A",
            campaign_id="camp-A",
        ),
    )
    box["completed"] = True
    kwh = (1.0, *TARGETS.values(), 1.0)
    view = _export_view(t(18, 0), kwh=kwh)
    steps = tuple(replace(s, discharge_ac_kwh=PLAN_KW / 4) for s in view.plan.steps)
    view = replace(view, plan=replace(view.plan, steps=steps))
    c.lp_plan_view = lambda: view
    await refresh(hass, c, surface, t(17, 45, 5))
    await refresh(hass, c, surface, t(18, 0, 5))
    return c


async def _reach(hass, c, surface, quarter):
    """Boundary refreshes up to ``quarter`` (the previous dispatch ended each time)."""
    for key in TARGETS:
        _idle(c)
        await refresh(hass, c, surface, t(*key, 5))
        if key == quarter:
            return


def _trace_reason(c):
    """The ``dispatch_limit_reason`` of the newest quarter of the plan-execution trace."""
    trace = c.ems_shadow.plan_execution._dispatch
    return trace[max(trace)] if trace else None


def _nothing_entered_the_fallback(fallback, gate):
    assert fallback == [], "the charge-only fallback must not run on the executed path"
    assert gate == [], "dispatch.decide (decide_setpoint) must not run either"


@pytest.mark.parametrize("quarter", list(TARGETS), ids=QUARTER_IDS)
async def test_default_options_execute_the_running_quarter_export_row(
    quarter, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-2 / AC-8: a real export setpoint is commanded, never the direction gate."""
    set_absorbing_snapshot(hass)
    c = await _evening(hass, config_data, frank, live_surface)
    with spies() as (fallback, gate, intent):
        await _reach(hass, c, live_surface, quarter)
        await tick(hass, c, live_surface, t(*quarter, 70))
    start = t(*quarter).astimezone(c._quarter.quarter_start.tzinfo)
    assert c._quarter is not None and c._quarter.quarter_start == start
    assert c._quarter.intent == "net_export"
    assert c._quarter.grid_export_target_kwh == pytest.approx(TARGETS[quarter])
    _nothing_entered_the_fallback(fallback, gate)
    assert intent, "the quarter path (decide_for_intent) must have decided"
    decision = intent[-1][1]
    assert decision.required_kw > 0  # a discharge
    assert decision.applied_kw > 0 and abs(decision.applied_kw) > 0
    assert decision.limited_by != DISPATCH_LIMIT_DIRECTION_GATE
    assert c._applied_setpoint_kw == pytest.approx(decision.applied_kw)
    assert _trace_reason(c)[0] != DISPATCH_LIMIT_DIRECTION_GATE
    paths = c.ems_shadow.plan_execution._dispatch_path
    note = paths[c._quarter.quarter_start.astimezone(UTC)]
    assert note[0] == "quarter" and note[1] is None
    assert note[2] is not True


@pytest.mark.parametrize("quarter", list(TARGETS), ids=QUARTER_IDS)
async def test_soc_at_the_reserve_commands_nothing_and_records_the_reason(
    quarter, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-3: SoC at the 10 % floor: the row is admitted, the commanded kW stays 0."""
    set_absorbing_snapshot(hass)
    set_sensor(hass, BATTERY_SOC, 10, "%", "battery")
    c = await _evening(hass, config_data, frank, live_surface)
    with spies() as (fallback, gate, intent):
        await _reach(hass, c, live_surface, quarter)
        await tick(hass, c, live_surface, t(*quarter, 70))
    _nothing_entered_the_fallback(fallback, gate)
    decision = intent[-1][1]
    assert decision.required_kw > 0 and decision.applied_kw == 0.0
    assert decision.limited_by == DISPATCH_LIMIT_DYNAMIC_RESERVE
    assert _trace_reason(c)[0] == DISPATCH_LIMIT_DYNAMIC_RESERVE
    assert not (c._applied_setpoint_kw or 0.0) > 0.0


@pytest.mark.parametrize("quarter", list(TARGETS), ids=QUARTER_IDS)
async def test_option_off_keeps_the_beta117_frozen_hold(
    quarter, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """Documents beta.117 (option off): no executable row, no quarter, nothing exported."""
    set_absorbing_snapshot(hass)
    c = await _evening(hass, config_data, frank, live_surface, option=False)
    with spies() as (_fallback, gate, intent):
        await _reach(hass, c, live_surface, quarter)
        await tick(hass, c, live_surface, t(*quarter, 70))
    row = c._plan.row_covering(t(*quarter, 5))
    assert not row.executable and row.battery_kwh == 0.0
    assert c._quarter is None
    assert intent == []  # the executed path never ran
    assert not (c._applied_setpoint_kw or 0.0) > 0.0  # nothing exported
    assert all(r.applied_kw <= 0 for _, r in gate)


@pytest.mark.parametrize("quarter", list(TARGETS), ids=QUARTER_IDS)
async def test_positive_control_without_a_quarter_the_direction_gate_zeroes_the_export(
    quarter, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-7 / AC-9: with ``_quarter`` None the real call site falls to the charge-only
    fallback and the real ``dispatch.decide`` zeroes a required discharge.

    Synthesised input: the carried target's desired grid power is set to -0.371 kW
    so ``required = 2.0 house - 0 pv + 0.371 = 2.371 kW`` as in the hourly check.
    """
    set_absorbing_snapshot(hass)
    c = await _evening(hass, config_data, frank, live_surface)
    await _reach(hass, c, live_surface, quarter)
    c._carried = replace(
        c._carried, target=replace(c._carried.target, desired_grid_kw=-0.371)
    )
    c._applied_setpoint_kw = None
    c._quarter = None
    now = t(*quarter, 70)
    # A fresh history holding the planned export row of this quarter, as the runner
    # feeds it, so the closed quarter can carry the dispatch path.
    history = PlanExecutionTrace()
    history.plan(t(*quarter), -1.0, grid_export_target_kwh=TARGETS[quarter])
    history.sample(t(*quarter), 1000.0, 0.0)
    c.ems_shadow.plan_execution = history
    with spies() as (fallback, gate, intent), frozen(now):
        decision = c._dispatch_setpoint(now)
    assert intent == []
    assert len(fallback) == 1 and len(gate) == 1
    assert gate[0][0]["charge_only"] is True
    assert decision is gate[0][1] is fallback[0][1]
    assert decision.limited_by == DISPATCH_LIMIT_DIRECTION_GATE
    assert decision.required_kw == pytest.approx(2.371)
    assert decision.calculated_kw == 0.0 and decision.applied_kw == 0.0
    assert _trace_reason(c) == (DISPATCH_LIMIT_DIRECTION_GATE, 0.0)
    closed = history.close(t(*quarter) + timedelta(minutes=16))
    assert closed is not None
    assert closed.dispatch_path == "fallback"
    assert closed.dispatch_fallback_reason == "no_quarter"
    assert closed.dispatch_limit_reason == DISPATCH_LIMIT_DIRECTION_GATE
    assert closed.direction_gate_on_planned_export is True


#: The 23 h campaign shape: planned export of -7 kW then -5.17 kW per quarter.
LONG_PLAN = {(19, 15): 1.75, (19, 30): 1.2925}
#: A later planned row (19:45) so the campaign still has about 3.9 kWh to deliver.
LATER_ROW = {(19, 45): 0.9}


async def _evening_long_window(hass, config_data, frank, surface):
    """The evening shape with a campaign window of about 23 h (option left at default)."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, execution_single_authority=True)
    window_end = t(18, 15) + timedelta(days=1)
    first_running = t(19, 15)
    assert window_end - first_running == timedelta(hours=23)
    box["targets"] = (
        pub(
            t(18, 0),
            window_end,
            {t(*key): kwh for key, kwh in (LONG_PLAN | LATER_ROW).items()},
            "net_export",
            "A",
            campaign_id="camp-A",
        ),
    )
    box["completed"] = True
    view = _export_view(
        t(18, 0), kwh=(1.0,) * 5 + (*LONG_PLAN.values(), *LATER_ROW.values(), 1.0)
    )
    c.lp_plan_view = lambda: view
    await refresh(hass, c, surface, t(17, 45, 5))
    await refresh(hass, c, surface, t(18, 0, 5))
    return c


#: Observed per running quarter: (planned kW, rolling kW, required kW of the row path).
LONG_OBSERVED = {(19, 15): (7.0, 0.17, 7.59), (19, 30): (5.17, 0.17, 5.61)}


@pytest.mark.parametrize("quarter", list(LONG_PLAN), ids=["19:15", "19:30"])
async def test_long_window_command_follows_the_plan_row_not_the_rolling_figure(
    quarter, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """23 h campaign window (18:00 to 18:15 next day), option at its default (ON).

    Outcome pinned: the command FOLLOWS THE PLAN ROW (-7 kW, then -5.17 kW), not the
    rolling campaign figure. The executed quarter path decides with the row's
    required power (7.59 / 5.61 kW) and the commanded 5.0 kW is the inverter
    discharge limit, far above ``rolling_required_kw`` (0.17 kW here, from
    ``remaining_kwh / remaining_window_hours``, about 3.9 kWh over about 23 h).
    """
    set_absorbing_snapshot(hass)
    c = await _evening_long_window(hass, config_data, frank, live_surface)
    assert c.config.export_running_quarter_row is True  # the default, not overridden
    with spies() as (fallback, gate, intent):
        for key in [(18, 15), (18, 30), (18, 45), (19, 0), (19, 15), (19, 30)]:
            _idle(c)
            await refresh(hass, c, live_surface, t(*key, 5))
            if key == quarter:
                break
        await tick(hass, c, live_surface, t(*quarter, 70))
    plan_kw, rolling_kw, required_kw = LONG_OBSERVED[quarter]
    power = c.control_report["execution"]["power"]
    target = c.control_report["execution"]
    assert c._quarter is not None and c._quarter.intent == "net_export"
    assert c._quarter.initial_desired_grid_kw == pytest.approx(-plan_kw)
    _nothing_entered_the_fallback(fallback, gate)
    decision = intent[-1][1]
    assert decision.required_kw == pytest.approx(required_kw, abs=0.05)
    assert power["rolling_required_kw"] == pytest.approx(rolling_kw, abs=0.005)
    assert round(power["rolling_required_kw"], 2) == 0.17
    assert decision.applied_kw == pytest.approx(5.0)  # inverter limit, not 0.17
    assert c._applied_setpoint_kw == pytest.approx(5.0)
    assert decision.applied_kw > 10 * power["rolling_required_kw"]
    assert target["window_start"] == t(18, 0).isoformat()
    window_end = t(18, 15) + timedelta(days=1)
    assert target["window_end"] == window_end.isoformat()
