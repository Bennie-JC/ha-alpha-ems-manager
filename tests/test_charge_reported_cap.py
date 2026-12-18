"""Reported catch-up request is capped at the inverter ceiling (#2376, #2377)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import EXECUTION_STATE_ARMED
from custom_components.alpha_ems_manager.dispatch import (
    ChargeLimits,
    QuarterProgress,
    decide_charge,
)
from custom_components.alpha_ems_manager.execution import (
    Decision,
    OwnershipEvidence,
    control_intent_for,
    decide,
    measure_progress,
)


def _decide(battery_kwh: float, inverter_kw: float = 10.0):
    progress = QuarterProgress(
        seconds_remaining=600.0,
        battery_remaining_kwh=battery_kwh,
        grid_remaining_kwh=10.0,
    )
    return progress, decide_charge(
        progress=progress,
        house_load_kw=0.0,
        pv_kw=0.0,
        limits=ChargeLimits(inverter_kw=inverter_kw),
        last_applied_kw=None,
    )


def test_reported_request_is_capped_and_raw_rate_kept() -> None:
    progress, decision = _decide(battery_kwh=1.8)  # 10.8 kW raw
    assert progress.battery_rate_kw > 10.0
    raw = progress.battery_rate_kw
    assert decision.required_kw == -10.0
    assert decision.calculated_kw == -10.0
    assert decision.uncapped_required_kw == -raw
    assert decision.applied_kw == -10.0
    out = decision.as_dict()
    assert out["required_dispatch_kw"] == -10.0
    assert out["calculated_dispatch_kw"] == -10.0
    assert out["uncapped_required_dispatch_kw"] == round(-raw, 3)


def test_below_ceiling_reports_raw_rate_unchanged() -> None:
    progress, decision = _decide(battery_kwh=1.0)  # 6 kW
    assert decision.required_kw == -progress.battery_rate_kw
    assert decision.uncapped_required_kw == -progress.battery_rate_kw


def test_load_guard_branch_reports_capped_too() -> None:
    progress = QuarterProgress(
        seconds_remaining=600.0,
        battery_remaining_kwh=1.8,
        grid_remaining_kwh=10.0,
        planned_grid_kw=0.0,
    )
    decision = decide_charge(
        progress=progress,
        house_load_kw=3.0,
        pv_kw=0.0,
        limits=ChargeLimits(inverter_kw=10.0),
        last_applied_kw=None,
    )
    assert decision.applied_kw == 0.0
    assert decision.required_kw == -10.0
    assert decision.uncapped_required_kw == -progress.battery_rate_kw


def test_other_paths_serialise_uncapped_as_none() -> None:
    from custom_components.alpha_ems_manager.dispatch import DispatchDecision

    d = DispatchDecision(0, 0, 0, 0, 0, 0, 0, "none", False, "x")
    assert d.as_dict()["uncapped_required_dispatch_kw"] is None


def _stage_a_decision() -> Decision:
    opens = datetime(2026, 8, 24, 14, 0, tzinfo=UTC)
    raw = {
        "plan_id": "p",
        "revision": 1,
        "intent": "grid_charge",
        "purpose": "charge",
        "purchase_class": "financial",
        "window_start": opens.isoformat(),
        "window_end": (opens + timedelta(hours=2)).isoformat(),
        "issued_at": (opens - timedelta(minutes=20)).isoformat(),
        "stale_after": (opens + timedelta(hours=9)).isoformat(),
        "battery_target_kwh": 8.0,
        "average_power_kw": 4.0,
        "first_power_kw": 4.0,
        "reserve_floor_kwh": 4.0,
    }
    decision = decide(
        mode_executes=True,
        mode_off=False,
        targets=[raw],
        now=opens,
        evidence=OwnershipEvidence(dispatch_active=False, marker_on=False),
        progress=measure_progress(accumulated_kwh=0.0, soc_delta_kwh=None),
        current_energy_kwh=8.0,
    )
    assert decision.state == EXECUTION_STATE_ARMED
    from dataclasses import replace

    return replace(decision, request_kw=12.0), opens


def _intent(decision, opens, **kw):
    return control_intent_for(
        decision,
        floor_soc_percent=20.0,
        ceiling_soc_percent=100.0,
        horizon_minutes=20,
        target_day=opens.date(),
        start_index=56,
        built_at=opens,
        **kw,
    )


def test_control_intent_unclamped_without_limit_and_clamped_with_it() -> None:
    decision, opens = _stage_a_decision()
    unclamped = _intent(decision, opens)
    assert unclamped.average_power_kw == 12.0  # trace: Stage A was unclamped
    clamped = _intent(decision, opens, max_charge_kw=10.0)
    assert clamped.average_power_kw == 10.0
    assert clamped.energy_ac_kwh == 10.0 * clamped.interval_hours
    below = _intent(decision, opens, max_charge_kw=15.0)
    assert below.average_power_kw == 12.0
    nan = _intent(decision, opens, max_charge_kw=float("nan"))
    assert nan.average_power_kw == 12.0
    assert _intent(decision, opens, max_charge_kw=float("inf")).average_power_kw == 12.0
    assert _intent(decision, opens, max_charge_kw=0.0) is None


def test_coordinator_passes_the_pack_charge_limit_to_the_intent() -> None:
    """The call site in ``_stage_b_intent`` hands over ``limits.max_charge_kw``."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    decision, opens = _stage_a_decision()
    coord = object.__new__(AlphaEmsCoordinator)
    coord._stage_b_decision = decision
    coord._quarter = None

    def plan(max_charge_kw):
        return SimpleNamespace(
            state=SimpleNamespace(
                limits=SimpleNamespace(
                    max_soc_percent=100.0, max_charge_kw=max_charge_kw
                )
            ),
            reserve=SimpleNamespace(write_floor_percent=20.0),
            target_day=opens.date(),
            start_index=56,
        )

    capped = coord._stage_b_intent(plan=plan(10.0), now=opens)
    assert capped is not None
    assert capped.average_power_kw == 10.0
    free = coord._stage_b_intent(plan=plan(15.0), now=opens)
    assert free.average_power_kw == 12.0


def test_stage_b_intent_clamps_to_the_plan_built_with_the_planner_limit(
    monkeypatch,
) -> None:
    """AC-6: the limit ``_stage_b_intent`` reads comes from ``_build_battery_plan``."""
    from .test_ems_runner_power_limit import (
        KEEP,
        PLAN_CONFIGURED_KW,
        _state,
        plan_coordinator,
    )

    # A learned limit of 3 kW: the plan, then the intent clamp, follow 3 x 0.95.
    coord, plan = plan_coordinator(monkeypatch, _state(charge=3.0))
    decision, opens = _stage_a_decision()
    coord._stage_b_decision = decision
    coord._quarter = None
    # The intent reads the real built plan's limit; the rest is the same shell
    # as in the test above.
    shell = SimpleNamespace(
        state=plan.state,
        reserve=SimpleNamespace(write_floor_percent=20.0),
        target_day=opens.date(),
        start_index=56,
    )
    intent = coord._stage_b_intent(plan=shell, now=opens)
    assert intent is not None
    assert intent.average_power_kw == pytest.approx(3.0 * KEEP)
    assert intent.average_power_kw < PLAN_CONFIGURED_KW
