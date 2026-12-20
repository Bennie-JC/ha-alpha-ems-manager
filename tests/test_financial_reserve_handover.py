"""The coordinator hands the financial target and its end to the reserve writer."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _PREFER_KEEP, START, _problem


def _coord(*, active=True, outage=False, steering=True, soc=55.5, reserve=20.0):
    problem = _problem(_PREFER_KEEP, soc0=5.0, load=1.0)
    view = build_plan_view(solve_plan(problem), problem, START)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE if active else "shadow",
        config=SimpleNamespace(
            control_execution_enabled=True, allow_grid_charging=True
        ),
        _outage_gate_open=lambda: outage,
        lp_plan_view=lambda: view if steering else None,
        _read_soc_percent=lambda: soc,
        _reserve_percent_now=lambda: reserve,
    )
    return mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)


@requires_solver
def test_handover_carries_target_end_and_soc() -> None:
    handover = _coord()
    before = time.monotonic()
    out = handover(START)
    assert out["financial_target"] == 55.0
    assert out["soc_pct"] == 55.5
    assert out["financial_until"] - before == pytest.approx(3600.0, abs=5.0)


@requires_solver
@pytest.mark.parametrize(
    "kwargs",
    [
        {"active": False},
        {"outage": True},
        {"steering": False},
        {"soc": None},
        {"reserve": 80.0},
    ],
)
def test_nothing_is_handed_over_when_not_allowed(kwargs) -> None:
    handover = _coord(**kwargs)
    assert handover(START) == {}


@requires_solver
def test_nothing_is_handed_over_outside_a_hold_row() -> None:
    handover = _coord()
    assert handover(START + timedelta(minutes=30)) == {}  # the charge row
    assert handover(datetime(2027, 2, 1, tzinfo=UTC)) == {}  # beyond the plan


@requires_solver
def test_the_handover_path_makes_no_dispatch_write() -> None:
    import inspect

    src = inspect.getsource(mod.AlphaEmsCoordinator._financial_reserve_handover)
    assert "dispatch" not in src.lower()
    assert "services" not in src


@requires_solver
@pytest.mark.parametrize(
    "kwargs", [{"active": False}, {"outage": True}, {"steering": False}]
)
def test_a_restored_anchor_is_kept_on_the_stand_in_and_never_moved(kwargs) -> None:
    anchor = START - timedelta(hours=1)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE if kwargs.get("active", True) else "shadow",
        config=SimpleNamespace(
            control_execution_enabled=True, allow_grid_charging=True
        ),
        _outage_gate_open=lambda: kwargs.get("outage", False),
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: 55.5,
        _reserve_percent_now=lambda: 20.0,
        _financial_anchor=anchor,
        _financial_anchor_restored=True,
    )
    handover = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    assert handover(START) == {}
    assert coord._financial_anchor == anchor
    assert coord._financial_anchor_restored
