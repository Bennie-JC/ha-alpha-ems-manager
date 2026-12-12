"""A restored target past its deadline is never executed; repeats write once."""

from __future__ import annotations

from datetime import timedelta

from custom_components.alpha_ems_manager.dispatch import decide as setpoint_decide
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_STOP_STALE_PLAN,
    admit,
    carried_from_record,
    decide,
    target_as_published,
)

from .test_beta24_live_charge import (
    ADMITTED,
    charge_target,
    evidence_at,
    progress_of,
)
from .test_dispatch_arithmetic import charge


def _persisted_record():
    run = admit(charge_target(), ADMITTED)
    record = {
        "run_id": run.run_id,
        "plan_id": run.plan_id,
        "revision": run.revision,
        "target": target_as_published(run.target),
        "admitted_at": run.admitted_at.isoformat(),
        "affirmed_at": run.affirmed_at.isoformat(),
        "stale_after": run.stale_after.isoformat(),
    }
    return run, record


def test_a_restored_target_past_stale_after_is_not_executed() -> None:
    run, record = _persisted_record()
    restored = carried_from_record(record)
    assert restored is not None
    now = run.stale_after + timedelta(minutes=1)

    decision = decide(
        mode_executes=True,
        mode_off=False,
        targets=[],
        now=now,
        evidence=evidence_at(
            now,
            run_id=run.run_id,
            record={
                "run_id": run.run_id,
                "written_at": (now - timedelta(seconds=30)).isoformat(),
                "dispatch_start": None,
            },
        ),
        progress=progress_of(0.0),
        carried=restored,
    )

    assert decision.stop_reason == EXECUTION_STOP_STALE_PLAN
    assert decision.reset_required is True
    # A stop requests no power: nothing of the stale target reaches the device.
    assert not decision.request_kw


def test_a_restored_stale_target_is_never_executed_without_ownership() -> None:
    run, record = _persisted_record()
    restored = carried_from_record(record)
    now = run.stale_after + timedelta(minutes=1)

    decision = decide(
        mode_executes=True,
        mode_off=False,
        targets=[],
        now=now,
        evidence=evidence_at(now, dispatch_active=False, marker_on=False),
        progress=progress_of(0.0),
        carried=restored,
    )

    assert decision.reset_required is False
    assert not decision.request_kw


def test_two_identical_setpoint_cycles_write_once() -> None:
    kwargs = {
        "desired_grid_kw": 0.0,
        "house_load_kw": 0.0,
        "pv_kw": 2.0,
        "limits": charge(),
    }
    first = setpoint_decide(last_applied_kw=None, **kwargs)
    assert first.update_needed is True
    second = setpoint_decide(last_applied_kw=first.applied_kw, **kwargs)
    assert second.update_needed is False
    assert second.applied_kw == first.applied_kw
