"""The start gate refuses a battery run while the owner is not automatic."""

from __future__ import annotations

import inspect
import itertools

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_ACTIVE,
    CONTROL_REFUSAL_REASONS,
    OWNERSHIP_OWNED,
    REFUSE_COOLDOWN,
    REFUSE_EXECUTION_UNAVAILABLE,
    REFUSE_OWNER_NOT_AUTOMATIC,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.safety import (
    ControlContext,
    SafetyVerdict,
    authorize_marker_release,
    authorize_reset,
    authorize_start,
)

SAFE = SafetyVerdict(True, None, ())


def _ctx(since: float | None = None) -> ControlContext:
    return ControlContext(
        mode=CONTROL_MODE_ACTIVE, execution_enabled=True, seconds_since_last_write=since
    )


def _start(owner_state=None, *, starts: bool = True, since: float | None = None):
    return authorize_start(
        SAFE,
        _ctx(since),
        commands_planned=3,
        starts_or_increases=starts,
        action="charge",
        owner_state=owner_state,
    )


@pytest.mark.parametrize(
    ("starts", "since", "planned"),
    list(itertools.product([True, False], [None, 0.0, 100000.0], [0, 3])),
)
def test_none_owner_state_unchanged(starts, since, planned) -> None:
    kwargs = {
        "commands_planned": planned,
        "starts_or_increases": starts,
        "action": "charge",
    }
    assert authorize_start(SAFE, _ctx(since), **kwargs) == authorize_start(
        SAFE, _ctx(since), owner_state=None, **kwargs
    )


def test_automatic_passes() -> None:
    decision = _start("automatic")
    assert decision.refusal != REFUSE_OWNER_NOT_AUTOMATIC
    assert decision.authorized is True


@pytest.mark.parametrize("state", ["manual", "external", "returning", "bogus", ""])
@pytest.mark.parametrize("starts", [True, False])
def test_non_automatic_refused(state, starts) -> None:
    decision = _start(state, starts=starts)
    assert decision.authorized is False
    assert decision.refusal == REFUSE_OWNER_NOT_AUTOMATIC


def test_refusal_order(monkeypatch) -> None:
    # The owner refusal wins over the cooldown.
    decision = _start("manual", starts=True, since=1.0)
    assert decision.refusal == REFUSE_OWNER_NOT_AUTOMATIC
    assert _start("automatic", starts=True, since=1.0).refusal == REFUSE_COOLDOWN
    # Execution unavailable still wins over the owner.
    from custom_components.alpha_ems_manager import safety

    monkeypatch.setattr(safety, "CONTROL_EXECUTION_AVAILABLE", False)
    assert _start("manual").refusal == REFUSE_EXECUTION_UNAVAILABLE


def test_reset_and_release_allowed_under_manual() -> None:
    # Neither stop path takes an owner state, so manual ownership cannot refuse them.
    assert "owner_state" not in inspect.signature(authorize_reset).parameters
    assert "owner_state" not in inspect.signature(authorize_marker_release).parameters
    reset = authorize_reset(
        ownership=OWNERSHIP_OWNED,
        stopping_action="charge",
        stop_reason="target_reached",
        steps_planned=2,
    )
    assert reset.authorized is True
    release = authorize_marker_release(marker_is_stale=True, steps_planned=1)
    assert release.authorized is True


def test_reason_registered() -> None:
    assert REFUSE_OWNER_NOT_AUTOMATIC in CONTROL_REFUSAL_REASONS


def test_coordinator_passes_owner_state() -> None:
    # The coordinator's only production call hands the owner's state to the gate.
    src = inspect.getsource(AlphaEmsCoordinator._build_control_report)
    call = src[src.index("decision = authorize_start(") :]
    call = call[: call.index("state = CONTROL_STATE_INHIBITED")]
    assert "owner_state=" in call
    assert "self.battery_owner.state" in call
    assert coordinator_module.authorize_start is authorize_start
    assert "owner_state" in inspect.signature(authorize_start).parameters
