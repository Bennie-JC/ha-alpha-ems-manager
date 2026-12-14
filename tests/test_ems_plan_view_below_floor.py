"""Plan view and reserve view with a measured start below the reserve floor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_plan_projection,
)
from custom_components.alpha_ems_manager.sensor_provider import reserve_view

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
FLOOR = 2.0


class _Limits:
    capacity_kwh = 10.0

    def soc_for_energy(self, energy_kwh: float) -> float:
        return energy_kwh / self.capacity_kwh * 100.0


def _view(soc0: float, socs: tuple[float, ...]) -> LpPlanView:
    steps = tuple(
        SimpleNamespace(step=i, import_kwh=0.0, export_kwh=0.0, soc_kwh=s)
        for i, s in enumerate(socs)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=soc0,
    )


def _reached(view: LpPlanView) -> dict:
    return lp_plan_projection(view, (), _Limits(), FLOOR, ANCHOR)


def test_start_below_the_floor_is_reached_at_the_first_step_at_or_above_it():
    payload = _reached(_view(1.0, (1.5, 2.0, 3.0)))
    assert (
        payload["reserve_floor_reached_at"]
        == (ANCHOR + timedelta(minutes=30)).isoformat()
    )
    assert payload["minutes_until_reserve_floor"] == 30


def test_start_below_the_floor_never_recovering_is_not_reached():
    payload = _reached(_view(1.0, (1.2, 1.4)))
    assert payload["reserve_floor_reached_at"] is None
    assert payload["reserve_floor_reason"] == "not_reached_within_horizon"


@pytest.mark.parametrize("soc0", [2.0, 1.9999999])
def test_start_at_the_floor_is_reached_at_the_anchor(soc0):
    payload = _reached(_view(soc0, (3.0, 4.0)))
    assert payload["reserve_floor_reached_at"] == ANCHOR.isoformat()


def test_start_above_the_floor_is_reached_when_a_step_drops_to_it():
    payload = _reached(_view(5.0, (4.0, 2.0, 3.0)))
    assert (
        payload["reserve_floor_reached_at"]
        == (ANCHOR + timedelta(minutes=30)).isoformat()
    )


def test_minimum_soc_forecast_shows_the_measured_start_below_the_floor():
    view = _view(1.0, (1.5, 2.0, 3.0))
    coord = SimpleNamespace(
        config=SimpleNamespace(battery_capacity_kwh=10.0, battery_min_soc_percent=20),
        data={},
        lp_plan_view=lambda: view,
        emergency_reserve=None,
    )
    out = reserve_view(coord)
    assert out["dynamic_reserve_kwh"] == pytest.approx(1.0)


def test_committed_baseline_runs_from_a_start_below_the_floor():
    from custom_components.alpha_ems_manager.ems.planner.committed import (
        CommittedInputs,
        baseline_committed,
    )

    inputs = CommittedInputs(
        slot_start=ANCHOR,
        dt_h=0.25,
        load_kwh=0.5,
        pv_kwh=0.0,
        import_price_eur_kwh=0.3,
        export_price_eur_kwh=0.05,
        wear_eur_per_dc_kwh=0.0,
        capacity_kwh=10.0,
        soc_min_kwh=2.0,
        soc_max_kwh=9.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        eta_charge=0.95,
        eta_discharge=0.95,
        soc_start_kwh=1.0,
        soc_value_eur_per_kwh=0.1,
    )
    step = baseline_committed(inputs)
    # No discharge below the minimum; the SoC stays at the measured value.
    assert step.soc_end_kwh == pytest.approx(1.0)
