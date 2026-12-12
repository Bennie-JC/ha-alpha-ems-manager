"""The start gate refuses a battery run while the owner is not automatic."""

from __future__ import annotations

import inspect
import itertools
from unittest.mock import patch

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
from custom_components.alpha_ems_manager.safety import (
    ControlContext,
    SafetyVerdict,
    authorize_marker_release,
    authorize_reset,
    authorize_start,
)

from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    """A control surface that responds to writes (as in the beta.24 tests)."""
    return LiveSurface(hass)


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


async def _drive_live_refreshes(hass, config_data, frank, live_surface, owner_state):
    """Run real Live refreshes (one campaign) with the owner in ``owner_state``.

    Returns the per-refresh authorizations and the ``owner_state`` every call of
    ``authorize_start`` received (a spy that still calls the real gate).
    """
    from custom_components.alpha_ems_manager.const import BATTERY_OWNER_AUTOMATIC

    from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
    from .frank_capture import synthetic_day
    from .test_beta24_live_charge import charge_now_price, live_coordinator
    from .test_economic_published import allow_trading

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    if owner_state != BATTERY_OWNER_AUTOMATIC:
        coordinator.battery_owner.start_manual(coordinator.hass.loop.time(), 3600.0)

    seen: list[str | None] = []
    real = coordinator_module.authorize_start

    def spy(*args, **kwargs):
        seen.append(kwargs.get("owner_state"))
        return real(*args, **kwargs)

    # Lift the control layer's exception guard so a crash cannot pass as a refusal.
    kind = type(coordinator)
    guarded = kind._build_control_report_safely
    kind._build_control_report_safely = kind._build_control_report
    authorizations = []
    try:
        with patch.object(coordinator_module, "authorize_start", spy):
            for quarter in range(8):
                moment = local(NORMAL, 10 + quarter // 4, (quarter % 4) * 15)
                live_surface.at(moment)
                await refresh_at(coordinator, moment)
                await hass.async_block_till_done()
                report = coordinator.control_report or {}
                authorizations.append(report.get("authorization") or {})
                assert coordinator.battery_owner.state == owner_state
    finally:
        kind._build_control_report_safely = guarded
    return authorizations, seen


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
async def test_coordinator_passes_owner_state(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """Real refreshes hand the owner's state to the gate and are refused for it."""
    authorizations, seen = await _drive_live_refreshes(
        hass, config_data, frank, live_surface, "manual"
    )
    assert seen and set(seen) == {"manual"}, seen
    refusals = [a.get("refusal") for a in authorizations]
    assert REFUSE_OWNER_NOT_AUTOMATIC in refusals, refusals
    assert not any(a.get("authorized") for a in authorizations)
    assert live_surface.calls == []


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
async def test_coordinator_automatic_owner_still_runs(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """Control: the same campaign with an automatic owner is authorized and writes."""
    authorizations, seen = await _drive_live_refreshes(
        hass, config_data, frank, live_surface, "automatic"
    )
    assert seen and set(seen) == {"automatic"}, seen
    assert any(a.get("authorized") for a in authorizations), authorizations
    assert REFUSE_OWNER_NOT_AUTOMATIC not in [a.get("refusal") for a in authorizations]
    assert live_surface.calls
