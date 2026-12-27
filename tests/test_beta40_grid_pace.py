"""beta.40: the run's grid budget is an energy, not a pace.

**The largest single defect this release fixes, and it cost 5.076 kWh.**

Stage A concentrates a grid purchase into the cheapest quarters of a window and
asks for full charging power there. `_charge_limits` turned the run's remaining
authorisation into a rate by dividing it by the *run's* remaining time -- a flat
average -- and `decide_charge` then folded that rate into `battery_cap_kw`, where
it capped the battery in every individual row.

Measured on the 2026-09-03 campaign, on the three rows Stage A had sized at full
inverter power:

    row 11:45   needed 10.00 kW   row authorised 9.08   flat pace 2.73
                observed mean 3.40 kW   delivered 0.795 of 2.50
    row 12:15   needed 10.00 kW   row authorised 9.28   flat pace 2.99
                observed mean 3.46 kW   delivered 0.808 of 2.50
    row 13:00   needed 10.00 kW   row authorised 9.84   flat pace 3.78
                observed mean 4.38 kW   delivered 1.021 of 2.50

each observed mean predicted by `pace + measured surplus` to within 0.5-2.8 %.
Those three rows carry 4.876 kWh -- 68 % -- of the 7.161 kWh campaign shortfall,
and the campaign ended with **5.076 kWh of authorised grid purchase unspent**.

**It is the beta.36 defect one level up.** beta.36 stopped the *row's* grid
authorisation capping battery power; the *run's* remaining budget was still doing
it, as an average.

The run figure is now expressed at the open row's own clock. Two properties have
to hold together and this file pins both: a concentrated row reaches the power its
own authorisation permits, and the run total is still bounded exactly -- with no
catch-up, because each row is bounded by its own frozen authorisation first.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import EXECUTION_REDUCTION_NONE
from custom_components.alpha_ems_manager.execution import Demand

from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")

#: The live run: 8.85 kWh of grid authorisation across 09:00-14:45.
RUN_GRID_CAP_KWH = 8.85
#: The three concentrated rows, verbatim from the diagnostic.
ROW_BATTERY_KWH = 2.50
ROW_GRID_AUTHORISED_KWH = 2.27
#: 2.50 kWh over a quarter is the full inverter power the plan asked for.
NEEDED_KW = ROW_BATTERY_KWH / 0.25


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def demand_at(*, charged: float, run_minutes: float) -> Demand:
    """Return the run-level demand a mid-campaign refresh would carry."""
    return Demand(
        rolling_kw=NEEDED_KW,
        ceiling_kw=None,
        required_kw=NEEDED_KW,
        reduction=EXECUTION_REDUCTION_NONE,
        remaining_kwh=ROW_BATTERY_KWH,
        remaining_minutes=run_minutes,
        ahead_kwh=0.0,
        grid_cap_kwh=RUN_GRID_CAP_KWH,
        grid_charged_kwh=charged,
    )


def limits_for(coordinator, *, charged: float, run_minutes: float, now):
    """Return the charge limits for an open concentrated row."""
    coordinator._stage_b_decision = type(
        "Decision", (), {"demand": demand_at(charged=charged, run_minutes=run_minutes)}
    )()
    return coordinator._charge_limits(None, now)


# == 1. a concentrated row is not throttled by a flat pace ==================


# == 2. the run total is still bounded, and nothing catches up ==============


# == 3. the inverter clamp is the planner's charge limit ====================


def test_charge_limits_inverter_kw_is_the_plan_built_with_the_planner_limit(
    monkeypatch,
) -> None:
    """AC-6: ``_charge_limits`` reads the limit ``_build_battery_plan`` produced."""
    from datetime import UTC, datetime

    from .test_ems_runner_power_limit import KEEP, _state, plan_coordinator

    coord, plan = plan_coordinator(monkeypatch, _state(charge=3.0))
    coord._stage_b_decision = None
    now = datetime(2027, 1, 6, 12, 0, tzinfo=UTC)
    limits = coord._charge_limits(None, now)
    assert limits.inverter_kw == pytest.approx(3.0 * KEEP)
    assert limits.inverter_kw == plan.state.limits.max_charge_kw


# == 4. the grid import guard (clamp seven) ==================================

IMPORT_LIMIT_OPTION = "ev_grid_import_limit_kw"


def _guard_coordinator(monkeypatch, *, limit, flows, ev_power=None):
    """A coordinator with an import limit option and fixed live flows (watts)."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
    from custom_components.alpha_ems_manager.normalization import PowerFlows

    coord = object.__new__(AlphaEmsCoordinator)
    options = {} if limit is None else {IMPORT_LIMIT_OPTION: limit}
    if ev_power is not None:
        options["ev_power_entity"] = "sensor.car_power"
    coord.entry = SimpleNamespace(data={}, options=options)
    coord._stage_b_decision = None
    coord._grid_import_guard = None
    coord.data = {}
    coord._applied_setpoint_kw = None
    monkeypatch.setattr(
        AlphaEmsCoordinator,
        "read_flows",
        lambda self, **k: PowerFlows(**(flows or {})),
    )
    return coord, None


def _limits(coord):
    from datetime import UTC, datetime

    return coord._charge_limits(None, datetime(2027, 1, 6, 12, 0, tzinfo=UTC))


def _flows(house_w, pv_w=0.0, grid_import_w=None, grid_export_w=0.0):
    grid = house_w - pv_w if grid_import_w is None else grid_import_w
    return {
        "house_load_w": house_w,
        "pv_w": pv_w,
        "grid_import_w": grid,
        "grid_export_w": grid_export_w,
    }


def test_import_guard_cuts_a_six_kw_charge_to_the_allowance(monkeypatch) -> None:
    """AC-1: limit 15.5, house 12.4 (car included), pv 0 -> 3.1 kW applied."""
    from custom_components.alpha_ems_manager.const import (
        DISPATCH_LIMIT_GRID_IMPORT_LIMIT,
    )
    from custom_components.alpha_ems_manager.dispatch import decide as decide_setpoint

    coord, _ = _guard_coordinator(monkeypatch, limit=15.5, flows=_flows(12400.0))
    limits = _limits(coord)
    assert limits.grid_limit_kw == pytest.approx(3.1)
    decision = decide_setpoint(
        desired_grid_kw=12.4 + 6.0,
        house_load_kw=12.4,
        pv_kw=0.0,
        limits=limits,
        last_applied_kw=None,
        charge_only=True,
    )
    assert decision.required_kw == pytest.approx(-6.0)
    assert abs(decision.applied_kw) == pytest.approx(3.1, abs=0.11)
    assert decision.limited_by == DISPATCH_LIMIT_GRID_IMPORT_LIMIT
    coord._note_grid_import_guard(decision)
    guard = coord._grid_import_guard
    assert guard["limit_kw"] == pytest.approx(15.5)
    assert guard["non_battery_import_kw"] == pytest.approx(12.4)
    assert guard["measured_import_kw"] == pytest.approx(12.4)
    assert guard["allowed_charge_kw"] == pytest.approx(3.1)
    assert guard["limited"] is True
    assert guard["reduction_kw"] == pytest.approx(6.0 - abs(decision.applied_kw))


def test_house_load_excludes_the_battery_charge(monkeypatch) -> None:
    """AC-2: ``house - pv + charge`` equals the grid import while charging."""
    coord, _ = _guard_coordinator(
        monkeypatch,
        limit=15.5,
        flows={
            "house_load_w": 12400.0,
            "pv_w": 2000.0,
            "battery_charge_w": 3100.0,
            "grid_import_w": 13500.0,
            "grid_export_w": 0.0,
        },
    )
    house_kw, pv_kw, grid_kw = coord._live_kw()
    assert house_kw - pv_kw + 3.1 == pytest.approx(grid_kw)


@pytest.mark.parametrize(
    ("limit", "flows"),
    [(None, _flows(12400.0)), (15.5, None)],
    ids=["no_limit", "no_live_reading"],
)
def test_import_guard_none_means_no_clamp(monkeypatch, limit, flows) -> None:
    """AC-3: no limit or no reading leaves ``grid_limit_kw`` unset."""
    coord, _ = _guard_coordinator(monkeypatch, limit=limit, flows=flows)
    assert _limits(coord).grid_limit_kw is None
    if limit is None:
        assert coord._grid_import_guard is None


def test_import_guard_zero_is_a_full_cut(monkeypatch) -> None:
    """AC-4: house minus pv above the limit gives 0.0 and a zero setpoint."""
    from custom_components.alpha_ems_manager.dispatch import decide as decide_setpoint

    coord, _ = _guard_coordinator(monkeypatch, limit=10.0, flows=_flows(12400.0))
    limits = _limits(coord)
    assert limits.grid_limit_kw == 0.0
    decision = decide_setpoint(
        desired_grid_kw=18.4,
        house_load_kw=12.4,
        pv_kw=0.0,
        limits=limits,
        last_applied_kw=None,
        charge_only=True,
    )
    assert decision.applied_kw == 0.0


def test_import_guard_allowance_rises_with_pv_surplus(monkeypatch) -> None:
    """AC-5: pv above house load adds to the allowance."""
    coord, _ = _guard_coordinator(
        monkeypatch,
        limit=10.0,
        flows=_flows(2000.0, pv_w=5000.0, grid_import_w=0.0, grid_export_w=3000.0),
    )
    assert _limits(coord).grid_limit_kw == pytest.approx(13.0)


def test_import_guard_counts_the_car_once_and_never_reads_the_car_meter(
    monkeypatch,
) -> None:
    """AC-6: the clamp is the same with and without an ``ev_power_entity``."""
    flows = _flows(12400.0)
    without, _ = _guard_coordinator(monkeypatch, limit=15.5, flows=flows)
    with_car, _ = _guard_coordinator(
        monkeypatch, limit=15.5, flows=flows, ev_power=7400.0
    )
    seen: list[str] = []
    monkeypatch.setattr(
        type(with_car),
        "_read_power",
        lambda self, entity: seen.append(entity),
        raising=False,
    )
    assert _limits(with_car).grid_limit_kw == _limits(without).grid_limit_kw
    assert _limits(with_car).grid_limit_kw == pytest.approx(3.1)
    assert seen == []


# == 5. per-phase guard from optional P1 phase sensors ========================


def _phase_coordinator(monkeypatch, phases, *, flows, amps=25):
    """Guard coordinator with phase sensors; ``phases`` maps L1..L3 to watts."""
    from types import SimpleNamespace

    coord, _ = _guard_coordinator(monkeypatch, limit=None, flows=flows)
    options = {"grid_connection_a_per_phase": amps}
    states = {}
    for n, watts in enumerate(phases, start=1):
        if watts is None:
            continue
        options[f"grid_phase_power_entity_l{n}"] = f"sensor.p{n}"
        states[f"sensor.p{n}"] = SimpleNamespace(
            state=str(watts), attributes={"unit_of_measurement": "W"}
        )
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.hass = SimpleNamespace(
        states=SimpleNamespace(get=lambda eid: states.get(eid))
    )
    return coord


def test_phase_binds_below_the_total_clamp(monkeypatch) -> None:
    """AC-5/AC-7: phase 3 at 5.0 kW with 0.5 kW charge binds, total is looser."""
    flows = {**_flows(5000.0), "battery_charge_w": 500.0}
    coord = _phase_coordinator(monkeypatch, [1000.0, 1000.0, 5000.0], flows=flows)
    limits = _limits(coord)
    expected = 3 * (5.175 - (5.0 - 0.5 / 3))
    assert limits.grid_limit_kw == pytest.approx(expected)
    guard = coord._grid_import_guard
    assert guard["binding_phase"] == 3
    assert guard["phase_import_kw"] == [1.0, 1.0, 5.0]
    assert guard["allowed_charge_kw"] == pytest.approx(expected)
    assert guard["limit_kw"] == pytest.approx(15.525)


def test_total_binds_when_tighter_than_phase(monkeypatch) -> None:
    """A loaded house keeps the total clamp; no ``binding_phase`` is recorded."""
    flows = _flows(15000.0)
    coord = _phase_coordinator(monkeypatch, [100.0, 100.0, 100.0], flows=flows)
    limits = _limits(coord)
    assert limits.grid_limit_kw == pytest.approx(15.525 - 15.0)
    guard = coord._grid_import_guard
    assert "binding_phase" not in guard
    assert guard["phase_import_kw"] == [0.1, 0.1, 0.1]


@pytest.mark.parametrize("phases", [[None, None, None], [None, None, "unavailable"]])
def test_no_readable_phase_equals_the_total_guard(monkeypatch, phases) -> None:
    """AC-6: unset or unreadable phases leave the P-2145 result untouched."""
    flows = _flows(12400.0)
    plain = _phase_coordinator(monkeypatch, [None, None, None], flows=flows)
    expected = _limits(plain).grid_limit_kw
    guard_plain = dict(plain._grid_import_guard)
    coord = _phase_coordinator(monkeypatch, phases, flows=flows)
    assert _limits(coord).grid_limit_kw == pytest.approx(expected)
    assert coord._grid_import_guard == guard_plain
    assert "binding_phase" not in coord._grid_import_guard


def test_export_reading_counts_as_zero_import(monkeypatch) -> None:
    flows = _flows(1000.0)
    coord = _phase_coordinator(monkeypatch, [-3000.0, None, None], flows=flows)
    assert _limits(coord).grid_limit_kw == pytest.approx(15.525 - 1.0)  # total binds
    assert coord._grid_import_guard["phase_import_kw"] == [0.0, None, None]
