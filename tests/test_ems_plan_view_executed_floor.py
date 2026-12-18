"""Plan view vs executed floor (#2950). Invented data only."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_MODEL_SELF_CONSUME,
    HoldExecutionRecord,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    REASON_RESERVE_FLOOR_HOLD,
    LpPlanView,
    lp_series_rows,
)

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
CAP = 10.0
START = "2030-01-10T00:00:00+00:00"


class _Limits:
    capacity_kwh = CAP
    discharge_efficiency = 1.0

    def energy_for_soc(self, pct: float) -> float:
        return pct / 100.0 * CAP

    def soc_for_energy(self, kwh: float) -> float:
        return kwh / CAP * 100.0


# (configured, effective/policy, discharge_floor, expected rounded floor)
RESERVES = [
    pytest.param(10.0, 10.0, None, 11, id="reserve-off"),
    pytest.param(10.0, 15.0, 20.0, 21, id="reserve-on-not-raised"),
    pytest.param(10.0, 15.0, 30.0, 31, id="reserve-on-raised"),
]


def _reserve(configured, effective, discharge):
    return BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=effective,
        source="x",
        discharge_floor_percent=discharge,
    )


def _view(soc0_pct: float, load_kwh: float = 0.5) -> LpPlanView:
    soc = soc0_pct / 100.0 * CAP
    step = SimpleNamespace(
        step=0,
        import_kwh=0.0,
        export_kwh=0.0,
        charge_ac_kwh=0.0,
        discharge_ac_kwh=0.0,
        pv_used_kwh=0.0,
        grid_charge_kwh=0.0,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=soc,
        stored_energy_value_eur_kwh=0.1,
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=(step,), simultaneous_steps=()),
        load_kwh=[load_kwh],
        pv_kwh=[0.0],
        import_price=[0.25],
        export_price=[0.05],
        soc0_kwh=soc,
    )


RECORD = HoldExecutionRecord(START, DECISION_MODEL_SELF_CONSUME, "x")


def _row(view, floor):
    return lp_series_rows(
        view,
        _Limits(),
        hold_execution=RECORD,
        max_discharge_kw=5.0,
        executed_floor_percent=floor,
    )[0]


@pytest.mark.parametrize(("conf", "eff", "dis", "floor"), RESERVES)
def test_reserve_plus_one_percent_shows_no_discharge(conf, eff, dis, floor):
    """AC-1/AC-2: inside the rearm band the row stays hold with a reason."""
    r = _reserve(conf, eff, dis)
    assert r.rounded_write_floor_percent == floor
    row = _row(_view(floor + 1.0), floor)
    assert row["action"] == "hold"
    assert row["battery_kw"] == 0.0
    assert row["reason"] == REASON_RESERVE_FLOOR_HOLD


@pytest.mark.parametrize(("conf", "eff", "dis", "floor"), RESERVES)
def test_row_at_the_rearm_edge_is_still_hold(conf, eff, dis, floor):
    assert _row(_view(floor + 2.0), floor)["action"] == "hold"


@pytest.mark.parametrize(("conf", "eff", "dis", "floor"), RESERVES)
def test_row_well_above_the_floor_keeps_modelled_discharge(conf, eff, dis, floor):
    """AC-3: unchanged behaviour (house load 2 kW)."""
    row = _row(_view(floor + 30.0), floor)
    assert row["action"] == "self_consume"
    assert row["battery_kw"] == -2.0
    assert row["reason"] != REASON_RESERVE_FLOOR_HOLD
    # Same as without the floor argument.
    plain = lp_series_rows(
        _view(floor + 30.0),
        _Limits(),
        hold_execution=RECORD,
        max_discharge_kw=5.0,
    )[0]
    assert plain["battery_kw"] == row["battery_kw"]


@pytest.mark.parametrize(("conf", "eff", "dis", "floor"), RESERVES)
def test_discharge_is_capped_to_the_energy_above_the_floor(conf, eff, dis, floor):
    """AC-1: 2.5 points above the band edge leaves 0.25 kWh -> at most 1 kW."""
    row = _row(_view(floor + 2.5, load_kwh=1.0), floor)  # 4 kW load
    assert row["action"] == "self_consume"
    assert row["battery_kw"] == pytest.approx(-1.0)


def test_without_floor_or_limits_behaviour_is_unchanged():
    view = _view(11.0)
    assert _row(view, None)["action"] == "self_consume"
    row = lp_series_rows(
        view,
        None,
        hold_execution=RECORD,
        max_discharge_kw=5.0,
        executed_floor_percent=31,
    )[0]
    assert row["action"] == "self_consume"


def _coord(view, reserve, with_plan=True):
    plan = (
        SimpleNamespace(state=SimpleNamespace(limits=_Limits()), reserve=reserve)
        if with_plan
        else None
    )
    return SimpleNamespace(
        display_plan_view=lambda: view,
        battery_plan=plan,
        config=SimpleNamespace(allow_grid_charging=True, battery_max_discharge_kw=5.0),
        hold_execution_record=RECORD,
    )


@pytest.mark.parametrize(("conf", "eff", "dis", "floor"), RESERVES)
def test_sensor_paths_use_the_rounded_write_floor(conf, eff, dis, floor, monkeypatch):
    """AC-4/AC-7: the full series and the current quarter agree."""
    monkeypatch.setattr(
        sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(minute=1)
    )
    coord = _coord(_view(floor + 1.0), _reserve(conf, eff, dis))
    assert sensor_module._plan_limits_and_floor(coord)[1] == floor
    series = sensor_module._lp_series(coord)
    assert series[0]["action"] == "hold"
    assert series[0]["reason"] == REASON_RESERVE_FLOOR_HOLD
    assert sensor_module._self_consume_power_kw(coord) is None
    # Well above: the current quarter keeps its planned discharge.
    high = _coord(_view(floor + 30.0), _reserve(conf, eff, dis))
    assert sensor_module._self_consume_power_kw(high) == -2.0


def test_without_a_plan_both_sensor_paths_behave_as_before(monkeypatch):
    monkeypatch.setattr(
        sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(minute=1)
    )
    coord = _coord(_view(11.0), None, with_plan=False)
    assert sensor_module._plan_limits_and_floor(coord) == (None, None)
    assert sensor_module._lp_series(coord)[0]["action"] == "self_consume"
    assert sensor_module._self_consume_power_kw(coord) == -2.0
