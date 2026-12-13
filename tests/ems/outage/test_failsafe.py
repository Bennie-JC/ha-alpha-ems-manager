"""Pure tests of the outage failsafe latch."""

from __future__ import annotations

import ast
from pathlib import Path

from custom_components.alpha_ems_manager.ems.outage import failsafe
from custom_components.alpha_ems_manager.ems.outage.failsafe import (
    ACTUATION_FAILURE_LIMIT,
    REASON_EXCEPTION,
    REASON_INCONSISTENT_STATE,
    FailsafeState,
)


def test_trip_returns_latched_state_and_reason() -> None:
    state, reason = FailsafeState().trip(REASON_EXCEPTION)
    assert state.shadow_forced is True
    assert reason == REASON_EXCEPTION
    assert state.reason == REASON_EXCEPTION


def test_inconsistent_state_trips_and_first_reason_is_kept() -> None:
    state, _ = FailsafeState().trip(REASON_INCONSISTENT_STATE)
    again, reason = state.trip(REASON_EXCEPTION)
    assert again.shadow_forced is True
    assert again.reason == REASON_INCONSISTENT_STATE
    assert reason == REASON_EXCEPTION


def test_repeated_actuation_failure_trips_only_at_the_limit() -> None:
    state = FailsafeState()
    for _ in range(ACTUATION_FAILURE_LIMIT - 1):
        state, reason = state.record_actuation_failure()
        assert reason is None
        assert state.shadow_forced is False
    state, reason = state.record_actuation_failure()
    assert reason == failsafe.REASON_ACTUATION_FAILURE
    assert state.shadow_forced is True


def test_success_resets_counter_but_never_clears_the_latch() -> None:
    state, _ = FailsafeState(failures=2).trip(REASON_EXCEPTION)
    state = state.record_actuation_success()
    assert state.failures == 0
    assert state.shadow_forced is True


def test_module_is_pure() -> None:
    tree = ast.parse(Path(failsafe.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            assert not name.startswith(("homeassistant", "custom_components"))
            assert name not in {"os", "pathlib", "json", "logging", "asyncio"}
