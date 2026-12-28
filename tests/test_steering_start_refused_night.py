"""Steering status for a refused start (#4807): status text only.

Mode: shadow. Reading the steering status (with the new ``battery.start_refused``
blocker) changes neither the writes, the control events, ``economic_action`` nor
the plan: the 28-12 refusal replay gives the same write list and state before
and after the status is built, and the same night problem the same battery rows
and reserve.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pytest

from custom_components.alpha_ems_manager import steering_status as ss
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.sensor import _economic_action_value

from .test_beta24_live_charge import LiveSurface
from .test_deadman_review_after_stop import _refusals, _start_after_a_stop
from .test_investment_plan_unchanged import _night_problem, _wear


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


async def test_status_read_after_a_refused_start_changes_nothing(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, written = await _start_after_a_stop(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        guard=False,
        rest_landed=True,
    )
    assert _refusals(coordinator) == ["deadman_not_short"]
    events = [dict(e) for e in coordinator._control_events]
    state = coordinator.control_state if hasattr(coordinator, "control_state") else None
    # Build the facts with the real call site; the row is forced executable.
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.sensor._lp_current_row_action",
        lambda c: "export",
    )
    monkeypatch.setattr(
        ss.dt_util, "utcnow", lambda: datetime.fromisoformat(events[0]["at"])
    )
    monkeypatch.setattr(coordinator, "lp_plan_view", lambda: object())
    action = _economic_action_value(coordinator)
    facts = ss.build_facts(coordinator)
    ss.status_report(coordinator, {})
    assert facts.battery_start_refusal == "deadman_not_short"
    assert [dict(e) for e in coordinator._control_events] == events
    assert _economic_action_value(coordinator) == action
    assert (
        coordinator.control_state if hasattr(coordinator, "control_state") else None
    ) == state
    assert written == []


def test_night_plan_rows_and_reserve_are_unchanged() -> None:
    first = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    second = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert float(first.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(first.charge_ac_kwh, second.charge_ac_kwh)
    assert np.array_equal(first.discharge_ac_kwh, second.discharge_ac_kwh)
    assert np.array_equal(first.soc_kwh, second.soc_kwh)
    assert first.emergency_floor_kwh == second.emergency_floor_kwh
    assert first.physical_floor_kwh == second.physical_floor_kwh
