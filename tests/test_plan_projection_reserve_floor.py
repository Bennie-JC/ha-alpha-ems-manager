"""The projection floor follows the plan's write floor (#2241).

The minimum-SoC forecast compares the plan trajectory with the floor the plan
really holds: ``plan.reserve.write_floor_percent``. Three different values are
set apart (policy floor, live decision, write floor) so a wrong source fails.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    _plan_floor_energy_kwh,
)
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

HEAD = datetime(2027, 1, 5, 23, 30, tzinfo=UTC)
CAPACITY = 10.0


def _limits() -> SimpleNamespace:
    return SimpleNamespace(
        energy_for_soc=lambda pct: pct / 100.0 * CAPACITY,
        soc_for_energy=lambda energy: energy / CAPACITY * 100.0,
    )


def _view(energies: tuple[float, ...], soc0: float) -> LpPlanView:
    return LpPlanView(
        anchor=HEAD,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(SimpleNamespace(soc_kwh=e) for e in energies)),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=soc0,
    )


def _coordinator(view, *, hard_kwh=1.0, write_floor=None, targets=(), reserve=True):
    reserve_obj = (
        SimpleNamespace(
            write_floor_percent=write_floor,
            effective_min_soc_percent=17.0,
            configured_min_soc_percent=10.0,
        )
        if reserve
        else None
    )
    plan = SimpleNamespace(
        state=SimpleNamespace(limits=_limits(), floor_energy_kwh=hard_kwh),
        reserve=reserve_obj,
    )
    fake = SimpleNamespace(
        battery_plan=plan,
        execution_targets=targets,
        lp_plan_view=lambda: view,
        # A live reserve decision that differs from every other source.
        reserve_decision=SimpleNamespace(write_floor_percent=45.0),
    )
    return fake


def _project(fake):
    return AlphaEmsCoordinator.plan_projection(fake, HEAD)


def test_helper_converts_unrounded() -> None:
    plan = SimpleNamespace(reserve=SimpleNamespace(write_floor_percent=33.4))
    assert _plan_floor_energy_kwh(plan, _limits()) == pytest.approx(3.34)


def test_helper_none_without_reserve() -> None:
    assert _plan_floor_energy_kwh(SimpleNamespace(reserve=None), _limits()) is None
    assert _plan_floor_energy_kwh(SimpleNamespace(), _limits()) is None


@pytest.mark.parametrize(
    ("state", "write_floor", "expected_floor_kwh"),
    [
        # Reserve off: write floor equals the protection floor (hard minimum).
        ("off", 10.0, 1.0),
        ("on_not_raised", 30.0, 3.0),
        ("on_raised", 45.0, 4.5),
    ],
)
def test_floor_follows_write_floor(state, write_floor, expected_floor_kwh) -> None:
    # The plan rests exactly on the write floor from the second step on.
    view = _view((5.0, expected_floor_kwh, expected_floor_kwh), soc0=6.0)
    projection = _project(_coordinator(view, write_floor=write_floor))
    # Step 1 (index 1) first reaches the floor; ends at HEAD + 2 quarters.
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_reserve_off_floor_is_the_hard_minimum() -> None:
    # AC-1: write floor == hard minimum, so the result matches the old floor.
    view = _view((5.0, 1.0), soc0=6.0)
    with_reserve = _project(_coordinator(view, hard_kwh=1.0, write_floor=10.0))
    without = _project(_coordinator(view, hard_kwh=1.0, reserve=False))
    assert with_reserve == without
    assert with_reserve["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_not_reached_before_the_fix_now_reached() -> None:
    # Resting at 3.0 kWh, above the hard minimum 1.0: used to be "not reached".
    view = _view((4.0, 3.0, 3.0), soc0=5.0)
    assert (
        _project(_coordinator(view, write_floor=30.0))["reserve_floor_reached_at"]
        is not None
    )
    assert (
        _project(_coordinator(view, reserve=False))["reserve_floor_reached_at"] is None
    )


def test_outage_write_floor_is_the_protection_floor() -> None:
    # AC-4: during a confirmed outage the write floor drops to the protection
    # floor, and the projection follows it down.
    view = _view((4.0, 3.0, 2.0, 1.5), soc0=5.0)
    outage = _project(_coordinator(view, write_floor=15.0))
    assert outage["reserve_floor_reached_at"] == "2027-01-06T00:30:00+00:00"
    # With the emergency reserve held (30 %) the same plan reaches it earlier.
    held = _project(_coordinator(view, write_floor=30.0))
    assert held["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_missing_reserve_uses_hard_floor_never_zero() -> None:
    view = _view((4.0, 2.0, 1.0), soc0=5.0)
    projection = _project(_coordinator(view, hard_kwh=2.0, reserve=False))
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"


def test_actionable_target_above_write_floor_still_wins(monkeypatch) -> None:
    import custom_components.alpha_ems_manager.coordinator as module

    monkeypatch.setattr(
        module,
        "actionable_target",
        lambda targets, moment: SimpleNamespace(reserve_floor_kwh=4.0),
    )
    view = _view((5.0, 4.0, 3.0), soc0=6.0)
    projection = _project(_coordinator(view, write_floor=30.0))
    assert projection["reserve_floor_reached_at"] == "2027-01-06T00:00:00+00:00"
