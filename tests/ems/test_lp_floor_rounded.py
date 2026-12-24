"""The LP plans against the rounded write floor, so the gate never refuses its plan.

The reserve writer rounds the floor up (``ceil(floor) + 1``). A plan that
discharges a little above the raw floor but below the rounded one is a plan the
device never delivers and the export gate refuses (``configured_min_soc``).
These tests go through the real bridge, the real emergency-reserve floor site,
the real LP and the real gate in ``safety.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.const import EXECUTION_INTENT_NET_EXPORT
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    EmergencyReserveRuntime,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems.reserve_model import (
    rounded_cutoff_percent,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    BridgeSnapshot,
    build_problem_inputs,
)
from custom_components.alpha_ems_manager.safety import ExportRequest, authorize_export

CAP = 10.0
N = 96
T0 = datetime(2027, 1, 5, tzinfo=UTC)
ABOVE_PERCENT = 0.4


def _snapshot(floor_percent: float, soc_percent: float) -> BridgeSnapshot:
    fc = ForecastSeries(T0, T0, 15, (0.3,) * N, (0.3,) * N, (0.3,) * N)
    pv = ForecastSeries(T0, T0, 15, (0.0,) * N, (0.0,) * N, (0.0,) * N)
    # Dear first, cheap later: any energy above the floor is worth discharging.
    imp = tuple(0.60 if i < 24 else 0.05 for i in range(N))
    return BridgeSnapshot(
        now=T0,
        soc_kwh=CAP * soc_percent / 100.0,
        battery_capacity_kwh=CAP,
        battery_min_soc_percent=floor_percent,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=T0,
        import_prices=imp,
        export_prices=(0.02,) * N,
        load_forecast=fc,
        pv_forecast=pv,
        tariffs_confirmed=True,
        tariff_blocked_steps=(False,) * N,
        tariff_confirmed_steps=N,
    )


def _inputs(state: str, floor_percent: float):
    """Planner inputs for a reserve state, through the real floor sites.

    ``raised``: the physical floor is 4 %, the emergency reserve ``floor_percent``.
    """
    physical = 4.0 if state == "raised" else floor_percent
    inputs = build_problem_inputs(_snapshot(physical, floor_percent + ABOVE_PERCENT))
    assert inputs.reason == "ok" and inputs.inputs is not None
    planner = inputs.inputs
    if state == "raised":
        steps = planner.problem.steps
        planner = EmergencyReserveRuntime._with_floors(
            planner, (floor_percent / 100.0,) * steps
        )
    return planner


def _gate(soc_percent: float, rounded_floor: float, discharge_kwh: float):
    return authorize_export(
        ExportRequest(
            intent=EXECUTION_INTENT_NET_EXPORT,
            quarter_admitted=True,
            quarter_open=True,
            dispatch_active=False,
            owned=False,
            causation_proven=False,
            foreign_dispatch=False,
            coherent=True,
            conflicting_feature=False,
            failsafe_available=True,
            soc_percent=soc_percent,
            configured_min_soc_percent=rounded_floor,
            reserve_headroom_kwh=CAP,
            battery_remaining_kwh=1.0,
            grid_export_remaining_kwh=1.0,
            requested_kw=max(discharge_kwh * 4.0, 0.1),
            inverter_max_discharge_kw=5.0,
            tick_cap_kw=40.0,
            allow_battery_export=True,
        )
    )


@pytest.mark.parametrize(
    ("state", "floor"),
    [("reserve-off", 20.0), ("on-not-raised", 4.0), ("raised", 60.0)],
)
def test_no_discharge_below_the_rounded_floor_reaches_the_gate(state, floor):
    planner = _inputs("raised" if state == "raised" else "plain", floor)
    problem = planner.problem
    rounded = float(rounded_cutoff_percent(floor))
    # AC-1: the LP lower bound and the per-step floors are the rounded floor.
    if state == "raised":
        assert problem.battery.min_soc_frac * 100.0 >= rounded_cutoff_percent(4.0)
        floors = problem.emergency_floor_frac
        assert floors is not None
        assert min(floors) * 100.0 >= rounded - 1e-9
        assert all(f * 100.0 >= rounded - 1e-9 for f in problem.recovery_floor_frac)
    else:
        assert problem.battery.min_soc_frac * 100.0 >= rounded - 1e-9

    plan = solve_plan(problem)
    soc_percent = floor + ABOVE_PERCENT
    first = plan.steps[0]
    # AC-2: SoC 0.4 % above the reserve: nothing is discharged ...
    assert all(st.discharge_ac_kwh <= 1e-6 for st in plan.steps[:4])
    # ... the gate would not refuse the plan on the rounded floor ...
    verdict = _gate(soc_percent, rounded, first.discharge_ac_kwh)
    assert first.discharge_ac_kwh <= 1e-6 or verdict.safe
    # ... and the planned SoC never goes under the rounded floor.
    low = min(st.soc_kwh for st in plan.steps) / CAP * 100.0
    assert low >= min(soc_percent, rounded) - 1e-6


def test_the_gate_refuses_a_discharge_from_below_the_rounded_floor():
    """Control: the situation the plan must not create is refused by the gate."""
    verdict = _gate(20.4, float(rounded_cutoff_percent(20.0)), 0.1)
    assert not verdict.safe
    assert verdict.inhibit_reason == "configured_min_soc"


@pytest.mark.parametrize("floor", [4.0, 9.5, 10.0, 20.0, 33.3, 60.0, 94.0])
def test_property_the_lp_floor_is_never_below_the_floor_or_its_rounding(floor):
    problem = _inputs("plain", floor).problem
    lp = problem.battery.min_soc_frac * 100.0
    assert lp >= floor
    assert lp >= min(
        float(rounded_cutoff_percent(floor)), 100.0 * problem.battery.max_soc_frac
    )
    assert lp <= 100.0 * problem.battery.max_soc_frac
