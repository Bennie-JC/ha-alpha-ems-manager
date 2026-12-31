"""dwell_run_shift reaches the executed rows and the runner readers (#4577).

Every site is proven on its own: the spy records the function that called
``plan_to_quarter_rows`` and the option it passed.
"""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import STEERING_EMS_LP
from custom_components.alpha_ems_manager.economic_snapshot import execution_revision
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

from .test_diagnostics_dwell_smoothing import _smoothed_view
from .test_ems_live_steering import CONFIRMED, NOW, _coord

CHARGE_PATTERN_LP_KWH = 4.5  # charge 1.0, 1.0, hold, charge 1.5, 1.0
CHARGE_PATTERN_SMOOTHED_KWH = 3.0


def _outcome() -> PlannerOutcome:
    return PlannerOutcome(
        plan=_smoothed_view().plan, status="ok", solve_ms=5.0, trigger="x"
    )


def _charged(targets) -> float:
    return sum(r["battery_kwh"] for r in targets[0]["quarter_schedule"])


def _spy(monkeypatch) -> list[tuple[str, bool]]:
    """Record (calling function, dwell_run_shift) of every runner-side call."""
    calls: list[tuple[str, bool]] = []
    real = ems_runner.plan_to_quarter_rows

    def spy(*args, **kwargs):
        calls.append((sys._getframe(1).f_code.co_name, kwargs.get("dwell_run_shift")))
        return real(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "plan_to_quarter_rows", spy)
    return calls


def _select(**kw):
    return ems_runner.LiveSelector().select(
        STEERING_EMS_LP,
        _outcome(),
        NOW,
        revision=execution_revision,
        previous={},
        tariffs=CONFIRMED,
        **kw,
    )


# --- ems_runner.py select / _select (the executed rows) ----------------------


def test_select_default_rows_are_the_smoothed_beta113_rows():
    """AC-1: the default keeps the dwell-smoothed executed rows and reserve."""
    targets = _select(reserve_floor_kwh=1.0)
    rows = [r["battery_kwh"] for r in targets[0]["quarter_schedule"]]
    assert rows == [1.0, 1.0, 0.0, 0.0, 1.0]
    assert targets[0]["reserve_floor_kwh"] == 1.0
    assert _charged(targets) == CHARGE_PATTERN_SMOOTHED_KWH
    assert _select(reserve_floor_kwh=1.0, dwell_run_shift=False) == targets


def test_select_with_the_option_executes_the_lp_charge_energy():
    """AC-2 (executed side): select forwards the option to _select's rows."""
    targets = _select(reserve_floor_kwh=1.0, dwell_run_shift=True)
    assert _charged(targets) == CHARGE_PATTERN_LP_KWH
    assert targets[0]["reserve_floor_kwh"] == 1.0


def test_select_passes_the_option_to_the_translation(monkeypatch):
    calls = _spy(monkeypatch)
    _select(dwell_run_shift=True)
    assert ("_select", True) in calls


# --- ems_runtime/shadow.py live_targets --------------------------------------


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        (None, CHARGE_PATTERN_SMOOTHED_KWH),
        (False, CHARGE_PATTERN_SMOOTHED_KWH),
        (True, CHARGE_PATTERN_LP_KWH),
    ],
)
def test_live_targets_reads_the_option_from_the_config(option, expected):
    coord = _coord(STEERING_EMS_LP, _outcome())
    coord.ems_shadow.tariff_assessment = CONFIRMED
    coord.data = {}
    if option is not None:
        coord.config.dwell_run_shift = option
    out = asyncio.run(coord._async_live_targets(NOW, MagicMock()))
    assert _charged(out) == expected


# --- ems_runner.py _async_write_budget ---------------------------------------


def test_write_budget_pre_pass_reads_the_option(monkeypatch):
    from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated

    from .ems.optimizer.test_write_budget_constraint import (
        CAP,
        FIXTURES,
        _coordinator,
    )

    problem = FIXTURES["four_peaks"]
    baseline = solve_joint_gated(problem, time_limit_s=10.0)
    outcome = PlannerOutcome(baseline, "ok", 1.0, "price")
    inputs = SimpleNamespace(problem=problem, fallback_problem=None)
    calls = _spy(monkeypatch)
    coordinator = _coordinator(True, CAP)
    coordinator.config.dwell_run_shift = True
    runner = ems_runner.ShadowRunner()
    coordinator.ems_shadow = runner
    asyncio.run(runner._async_write_budget(coordinator, NOW, inputs, outcome))
    assert ("_infeasible", True) in calls
    assert all(flag is True for name, flag in calls if name == "_infeasible")


# --- ems_runner.py async_run (plan execution record) -------------------------


def test_async_run_record_reads_the_option(monkeypatch):
    from .test_ems_runner_power_limit import _coord as shadow_coord
    from .test_ems_shadow_runner import _view

    calls = _spy(monkeypatch)
    coord = shadow_coord(None)
    coord.config.dwell_run_shift = True
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    mine = [flag for name, flag in calls if name == "async_run"]
    assert mine and all(flag is True for flag in mine)


# --- ems_runner.py _set_decision_explanation ---------------------------------


def test_decision_explanation_head_row_reads_the_option(monkeypatch):
    from custom_components.alpha_ems_manager.ems.insight.explain import Action
    from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        TariffAssessment,
    )

    calls = _spy(monkeypatch)
    battery = SimpleNamespace(wear_eur_per_dc_kwh=0.0, discharge_segments=lambda _h: [])
    problem = SimpleNamespace(
        battery=battery,
        step_h=0.25,
        soc0_kwh=5.0,
        import_price=[0.3],
        export_price=[0.1],
    )
    step = StepPlan(0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 4.0, 0.0)
    coordinator = SimpleNamespace(
        insight=SimpleNamespace(next_action=Action.DISCHARGE),
        emergency_reserve=None,
        decision_explanation=None,
        config=SimpleNamespace(allow_grid_charging=True, dwell_run_shift=True),
    )
    runner = SimpleNamespace(
        tariff_assessment=TariffAssessment(True),
        _emergency=SimpleNamespace(reserve_source=None),
        _track_floor_minutes=lambda *a, **k: None,
        _hold_capture_planned_end=lambda *a, **k: None,
    )
    ems_runner.ShadowRunner._set_decision_explanation(
        runner,
        coordinator,
        SimpleNamespace(problem=problem),
        SimpleNamespace(plan=SimpleNamespace(steps=[step], simultaneous_steps=())),
    )
    assert calls == [("_set_decision_explanation", True)]
