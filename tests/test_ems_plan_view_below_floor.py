"""Plan view with a measured start below the reserve floor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    PROJECTION_FLOOR_REACHED_TOLERANCE_KWH,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_plan_projection,
)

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


# The floor is an input of the pure plan view (FLOOR below), not read from the
# emergency-reserve state, so no reserve-state parametrisation applies here.
TOL = PROJECTION_FLOOR_REACHED_TOLERANCE_KWH


def test_plan_holding_just_above_the_write_floor_is_reached():
    payload = _reached(_view(5.0, (4.0, FLOOR + 0.023, FLOOR + 0.023)))
    assert (
        payload["reserve_floor_reached_at"]
        == (ANCHOR + timedelta(minutes=30)).isoformat()
    )
    assert payload["minutes_until_reserve_floor"] == 30
    assert payload["reserve_floor_reason"] is None


def test_plan_well_above_the_floor_is_not_reached():
    payload = _reached(_view(5.0, (4.0, FLOOR + 0.5, FLOOR + 0.5)))
    assert payload["reserve_floor_reached_at"] is None
    assert payload["reserve_floor_reason"] == "not_reached_within_horizon"


def test_step_at_the_tolerance_is_reached_and_beyond_it_is_not():
    hit = _reached(_view(5.0, (4.0, FLOOR + TOL)))
    assert hit["reserve_floor_reached_at"] is not None
    miss = _reached(_view(5.0, (4.0, FLOOR + 0.06)))
    assert miss["reserve_floor_reached_at"] is None
    assert miss["reserve_floor_reason"] == "not_reached_within_horizon"


def test_start_within_the_tolerance_is_reached_at_the_anchor():
    near = _reached(_view(FLOOR + 0.02, (3.0, 4.0)))
    assert near["reserve_floor_reached_at"] == ANCHOR.isoformat()
    far = _reached(_view(FLOOR + 0.06, (3.0, 4.0)))
    assert far["reserve_floor_reached_at"] is None
