"""One floor: LP input, projection, battery_plan and command floor agree.

Synthetic values only. A 22.8 kWh battery, a manual minimum of 15 or 20 %, an
emergency reserve of 30 % (on, not raised) or 40 % (on, raised) and an inverter
read-back cutoff of 15 %. On beta.71 the LP and projection used 30, the
effective minimum and trajectory 15 and the command floor 31. All four must now
read the same nominal floor; only the command floor adds the one rounding rule
(``ceil(floor) + 1``, ``rounded_cutoff_percent``) and the read-back maximum.

The coordinator is built once per case (the real ``_build_battery_plan``, the
real ``plan_projection`` and the real floor-hold readers) and every floor is
read side by side from it.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.api import LoadForecast
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    EmergencyReserveRuntime,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerInputs
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView
from custom_components.alpha_ems_manager.plan import plan_as_dict

DAY = date(2027, 1, 6)
CAPACITY = 22.8
READBACK = 15.0
N = 8
HEAD = datetime(2027, 1, 5, 23, 30, tzinfo=UTC)

# state -> (reserve percent, expected nominal floor for manual 15 / 20 or None)
RESERVES = {"off": None, "on_not_raised": 30.0, "on_raised": 40.0}
MANUALS = (15.0, 20.0)


def _expected(state: str, manual: float) -> float:
    reserve = RESERVES[state]
    return manual if reserve is None else max(manual, reserve)


def _forecast(day: date) -> LoadForecast:
    return LoadForecast(
        day=day,
        tz_key="Europe/Amsterdam",
        interval_count=96,
        intervals=(0.3,) * 96,
        filled=(False,) * 96,
        available=True,
        unavailable_reason=None,
        model_days=14,
        confidence_percent=80.0,
    )


class _Services:
    """Records every service call: the cutoff entity must never be written."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def async_call(self, *args, **kwargs):
        self.calls.append((args, kwargs))


def _coordinator(monkeypatch, manual: float, reserve: float | None, readback):
    monkeypatch.setattr(
        mod, "load_forecast_from", lambda f, *, tz_key, **k: _forecast(DAY)
    )
    monkeypatch.setattr(
        mod, "resolve_coordinator_efficiency", lambda c: SimpleNamespace(value_pct=90)
    )
    monkeypatch.setattr(mod, "physical_floor_percent", lambda v, o, d=None: v)
    monkeypatch.setattr(mod, "read_discharge_cutoff_percent", lambda h: readback)
    coord = object.__new__(AlphaEmsCoordinator)
    options = {const.CONF_EMERGENCY_RESERVE_ENABLED: reserve is not None}
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.hass = SimpleNamespace(services=_Services())
    coord.config = SimpleNamespace(
        battery_capacity_kwh=CAPACITY,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_min_soc_percent=manual,
    )
    coord.emergency_reserve = (
        None
        if reserve is None
        else SimpleNamespace(
            enabled=True,
            current_reserve_frac=reserve / 100,
            current_reserve_kwh=reserve / 100 * CAPACITY,
            backup_hours=None,
        )
    )
    coord._outage_confirmed = False
    coord._floor_hold = None
    coord._read_soc_percent = lambda: 45.0
    coord._canonical_battery_power_w = lambda: 0.0
    plan = coord._build_battery_plan(
        today=DAY,
        elapsed=40,
        baseline_today=None,
        tomorrow=None,
        tz_key="Europe/Amsterdam",
    )
    coord.data = {"battery_plan": plan}
    return coord, plan


def _lp_floor_percent(manual: float, reserve: float | None) -> float:
    """The floor the LP is given, through the runtime's own floor setters."""
    battery = BatterySpec(
        capacity_kwh=CAPACITY, min_soc_frac=manual / 100.0, max_soc_frac=0.95
    )
    problem = Problem(
        steps=N,
        step_h=0.25,
        import_price=[0.4] * N,
        export_price=[0.05] * N,
        load_kwh=[1.5] * N,
        pv_kwh=[0.0] * N,
        battery=battery,
        inverter=InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        soc0_kwh=CAPACITY * 0.5,
    )
    inputs = PlannerInputs(
        problem=problem,
        soc_kwh=problem.soc0_kwh,
        expected_soc_kwh=None,
        price_set_id="x",
        forecast_stamp=HEAD,
    )
    if reserve is None:
        inputs = EmergencyReserveRuntime._with_min_soc_recovery(inputs)
    else:
        floors = (max(battery.min_soc_frac, reserve / 100.0),) * N
        inputs = EmergencyReserveRuntime._with_floors(inputs, floors)
    raw = build_and_solve(inputs.problem)
    floors_kwh = raw.emergency_floor_kwh
    kwh = raw.physical_floor_kwh if floors_kwh is None else min(floors_kwh)
    assert floors_kwh is None or max(floors_kwh) == pytest.approx(min(floors_kwh))
    return kwh / CAPACITY * 100.0


def _projection(coord, plan, monkeypatch):
    seen = {}
    real = mod.lp_plan_projection

    def spy(view, targets, limits, floor_energy_kwh, moment, **kw):
        seen["floor_kwh"] = floor_energy_kwh
        return real(view, targets, limits, floor_energy_kwh, moment, **kw)

    monkeypatch.setattr(mod, "lp_plan_projection", spy)
    rest = plan.reserve.write_floor_percent / 100.0 * CAPACITY
    view = LpPlanView(
        anchor=HEAD,
        step_h=0.25,
        plan=SimpleNamespace(
            steps=tuple(SimpleNamespace(soc_kwh=e) for e in (rest + 4, rest, rest))
        ),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=rest + 5,
    )
    fake = SimpleNamespace(
        battery_plan=plan, execution_targets=(), lp_plan_view=lambda: view
    )
    result = AlphaEmsCoordinator.plan_projection(fake, HEAD)
    return seen["floor_kwh"] / CAPACITY * 100.0, result


def _read_floors(coord, plan, monkeypatch, reserve, manual):
    payload = plan_as_dict(plan)
    proj_pct, projection = _projection(coord, plan, monkeypatch)
    return {
        "lp": _lp_floor_percent(manual, reserve),
        "projection": proj_pct,
        "effective": payload["reserve"]["effective_min_soc_percent"],
        "configured": payload["reserve"]["configured_min_soc_percent"],
        "trajectory": payload["trajectory"]["minimum_soc_percent"],
        "reached_at": projection["reserve_floor_reached_at"],
    }


def _assert_one_floor(floors, expected):
    assert floors["lp"] == pytest.approx(expected, abs=1e-6)
    assert floors["projection"] == pytest.approx(expected, abs=1e-6)
    assert floors["effective"] == pytest.approx(expected)
    assert floors["configured"] == pytest.approx(expected)
    assert floors["trajectory"] == pytest.approx(expected, abs=0.1)
    # The rest point of the synthetic view sits on the one floor: it is reached.
    assert floors["reached_at"] == "2027-01-06T00:00:00+00:00"


@pytest.mark.parametrize("manual", MANUALS)
@pytest.mark.parametrize("state", RESERVES)
def test_all_four_floors_are_one_value(monkeypatch, state, manual) -> None:
    """AC-1, AC-2, AC-3, AC-5, AC-7: one nominal floor, command = ceil + 1."""
    reserve = RESERVES[state]
    expected = _expected(state, manual)
    coord, plan = _coordinator(monkeypatch, manual, reserve, READBACK)
    floors = _read_floors(coord, plan, monkeypatch, reserve, manual)
    _assert_one_floor(floors, expected)
    # Command floor: the one rounding rule, never below the read-back.
    command = max(math.ceil(expected) + 1, int(READBACK))
    assert plan.reserve.rounded_write_floor_percent == math.ceil(expected) + 1
    assert coord._plan_floor_percent() == math.ceil(expected) + 1
    assert coord._floor_hold_percent() == command
    assert coord._held_floor_percent() == command
    # AC-6: nothing in this path writes (the cutoff entity included).
    assert coord.hass.services.calls == []


@pytest.mark.parametrize("state", ["on_not_raised", "on_raised"])
def test_reserve_on_is_identical_for_manual_15_and_20(monkeypatch, state) -> None:
    """AC-3: the manual minimum never moves a floor while the reserve is higher."""
    results = []
    for manual in MANUALS:
        reserve = RESERVES[state]
        coord, plan = _coordinator(monkeypatch, manual, reserve, READBACK)
        floors = _read_floors(coord, plan, monkeypatch, reserve, manual)
        results.append(
            (floors, coord._plan_floor_percent(), coord._floor_hold_percent())
        )
    assert results[0] == results[1]


@pytest.mark.parametrize("manual", MANUALS)
@pytest.mark.parametrize("state", ["on_not_raised", "on_raised"])
def test_a_raised_readback_raises_only_the_command_floor(
    monkeypatch, state, manual
) -> None:
    """AC-4: a read-back above the reserve lifts the command floor alone."""
    reserve = RESERVES[state]
    coord, plan = _coordinator(monkeypatch, manual, reserve, 50.0)
    floors = _read_floors(coord, plan, monkeypatch, reserve, manual)
    _assert_one_floor(floors, _expected(state, manual))
    assert coord._floor_hold_percent() == 50
    assert coord._held_floor_percent() == 50
    assert coord._plan_floor_percent() == math.ceil(reserve) + 1
    assert coord.hass.services.calls == []


@pytest.mark.parametrize("manual", MANUALS)
@pytest.mark.parametrize("state", ["on_not_raised", "on_raised"])
def test_a_raised_hold_raises_only_the_held_command_floor(
    monkeypatch, state, manual
) -> None:
    """AC-4: while the plan floor is missing a recorded hold is kept, alone."""
    reserve = RESERVES[state]
    coord, plan = _coordinator(monkeypatch, manual, reserve, READBACK)
    floors = _read_floors(coord, plan, monkeypatch, reserve, manual)
    expected = _expected(state, manual)
    # The plan has no discharge floor yet (first cycles after a restart).
    object.__setattr__(plan.reserve, "discharge_floor_percent", None)
    assert coord._plan_floor_missing()
    coord._floor_hold = (60, None)
    assert coord._held_floor_percent() == 60
    # The plan-derived floors are untouched by the hold.
    _assert_one_floor(floors, expected)
    assert coord._floor_hold_percent() == math.ceil(expected) + 1
    assert coord.hass.services.calls == []
