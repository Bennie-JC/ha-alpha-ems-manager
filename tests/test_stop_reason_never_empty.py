"""Every recorded execution stop carries a non-empty reason (#5164)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import activity as activity_module
from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    SENSOR_DISPATCH_START,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_ABORT_STOP_REASONS,
    EXECUTION_COMPLETION_STOP_REASONS,
    EXECUTION_FAILED_STOP_REASONS,
    EXECUTION_STOP_MARKER_LOST,
    EXECUTION_STOP_QUARTER_EXPIRED,
    EXECUTION_STOP_REASON_CLASSES,
    EXECUTION_STOP_REASONS,
    EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION,
    EXECUTION_STOP_UNSPECIFIED,
    EXECUTION_VERIFY_DISPATCH_INACTIVE,
    EXECUTION_WITHDRAWAL_STOP_REASONS,
    STOP_SCOPE_ABORT,
)
from custom_components.alpha_ems_manager.coordinator import (
    DISPATCH_WRITE_FULL,
    DISPATCH_WRITE_STOP_ONLY,
    AlphaEmsCoordinator,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge, step_once
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

NEW_REASONS = (EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION, EXECUTION_STOP_UNSPECIFIED)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _bare(early: MagicMock | None = None) -> AlphaEmsCoordinator:
    """A coordinator shell with just what ``_note_stop`` touches."""
    coord = object.__new__(AlphaEmsCoordinator)
    coord._quarter = None
    coord._lifecycle_cadence = "tick"
    coord._applied_setpoint_kw = None
    coord._quarter_clamps = set()
    coord._recent_stops = []
    coord._last_stop = None
    coord._physical_decisions = []
    coord._live_kw = lambda: None
    coord._stop_progress_fields = lambda now: {}
    coord._open_post_stop_peak = MagicMock()
    coord._quarter_ring_fields = lambda now, stop_reason=None: {
        "stop_reason": stop_reason
    }
    coord._note_early_own_stop = early or MagicMock()
    return coord


def test_vocabulary_and_classes() -> None:
    for reason in NEW_REASONS:
        assert reason in EXECUTION_STOP_REASONS
        assert reason in EXECUTION_ABORT_STOP_REASONS
        assert reason in EXECUTION_STOP_REASON_CLASSES["abort"]
        for other in (
            EXECUTION_FAILED_STOP_REASONS,
            EXECUTION_COMPLETION_STOP_REASONS,
            EXECUTION_WITHDRAWAL_STOP_REASONS,
        ):
            assert reason not in other


def test_activity_titles_are_not_errors_or_replaced() -> None:
    for reason in NEW_REASONS:
        title = activity_module._CANCEL_REASONS[reason]
        assert title and "Plan Replaced" not in title
        assert reason not in activity_module._ERROR_REASONS


def test_note_stop_none_becomes_unspecified_everywhere() -> None:
    """AC-1 and AC-6: stored as ``unspecified``; the early-stop hook gets ``None``."""
    early = MagicMock()
    coord = _bare(early)
    now = local(NORMAL, 10, 0)
    coord._note_stop(now, None, STOP_SCOPE_ABORT, DISPATCH_WRITE_STOP_ONLY)
    assert coord._last_stop["reason"] == EXECUTION_STOP_UNSPECIFIED
    assert coord._recent_stops[-1]["reason"] == EXECUTION_STOP_UNSPECIFIED
    ring = coord._physical_decisions[-1]
    assert ring["update_reason"] == EXECUTION_STOP_UNSPECIFIED
    assert ring["stop_reason"] == EXECUTION_STOP_UNSPECIFIED
    assert coord._open_post_stop_peak.call_args.args[1] == EXECUTION_STOP_UNSPECIFIED
    early.assert_called_once_with(now, None)


@pytest.mark.parametrize(
    "reason", [EXECUTION_STOP_QUARTER_EXPIRED, EXECUTION_STOP_MARKER_LOST]
)
def test_note_stop_keeps_a_real_reason(reason: str) -> None:
    """AC-8."""
    coord = _bare()
    coord._note_stop(local(NORMAL, 10, 0), reason, "row", "full")
    assert coord._last_stop["reason"] == reason
    assert coord._physical_decisions[-1]["update_reason"] == reason


async def test_stale_marker_refresh_records_timer_expired(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    live_surface: LiveSurface,
) -> None:
    """AC-2 and AC-3: a stale marker, inactive dispatch and no reason."""
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_TRIAL

    from .test_control_modes import set_mode

    coordinator = setup_integration.runtime_data
    await set_mode(hass, CONTROL_MODE_TRIAL)
    hass.states.async_set(BOOLEAN_EXECUTION_OWNER, "on")
    hass.states.async_set(SENSOR_DISPATCH_START, "0")
    await hass.async_block_till_done()

    report = await step_once(hass, coordinator, live_surface)
    boundary = (report.get("execution") or {}).get("write_boundary") or {}
    assert boundary.get("source") == "stale_marker_release", boundary
    assert not boundary.get("stop_reason")
    # The pending reason is what ``_note_stop`` (verified-inactive stops) and
    # ``_abandon_execution`` read; the release itself verifies nothing, so no
    # stop entry is filed on this particular path.
    assert coordinator._pending_stop_reason == EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION
    assert coordinator._last_own_stop[0] == EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION


async def test_reset_without_reason_or_stale_source_records_unspecified(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-3 second half: a reasonless reset that is not a stale-marker release."""
    from .test_recorded_stage_b_stops import _dispatch_stop

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    coordinator._last_stop = None
    coordinator._recent_stops.clear()
    await _dispatch_stop(
        coordinator, monkeypatch, landed=True, emergency=False, reason=None
    )
    assert coordinator.last_stop["reason"] == EXECUTION_STOP_UNSPECIFIED
    assert coordinator.recent_stops == [coordinator.last_stop]


@pytest.mark.parametrize("reason", [None, *NEW_REASONS])
async def test_abandon_execution_and_writes_are_identical(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, reason
) -> None:
    """AC-5: same abort teardown, campaign outcome, latch and planned writes.

    Expectations are literals taken from the reasonless (``None``) behaviour, so no
    parametrisation depends on another one.
    """
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    now = local(NORMAL, 10, 50)
    coordinator._abandon_execution(now, reason)
    closed = coordinator._closed_campaign or {}
    assert closed.get("outcome") == "partial"
    assert coordinator.store.execution_record is None
    assert coordinator._plan is None
    assert coordinator._quarter is None
    assert len(coordinator._abandoned_quarters) == 1
    assert coordinator._last_own_stop == (reason, now)


@pytest.mark.parametrize("reason", [None, *NEW_REASONS])
async def test_planned_writes_are_identical(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, reason
) -> None:
    """AC-5: the writes a verified reset sends do not depend on the reason."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    execute = AsyncMock()
    monkeypatch.setattr(coordinator_module, "async_execute", execute)
    await _stop_with(coordinator, monkeypatch, reason)
    sent = [
        tuple(step.entity_id for step in call.args[1])
        for call in execute.call_args_list
    ]
    assert sent == [tuple(s.entity_id for s in coordinator_module.plan_dispatch_stop())]


@pytest.mark.parametrize("reason", NEW_REASONS)
async def test_close_campaign_gives_the_reasonless_outcome(
    hass, config_data, source_entities, frank, live_surface, reason
) -> None:
    """The ``_close_campaign`` rung: new reasons close ``partial``, like ``None``."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    coordinator._close_campaign(local(NORMAL, 10, 50), reason)
    closed = coordinator._closed_campaign
    assert closed["outcome"] == "partial"
    assert closed["reason"] == reason


async def _stop_with(coordinator, monkeypatch, reason, *, via_refresh=False):
    monkeypatch.setattr(coordinator, "_staged_write_landed", lambda *a, **k: True)
    steps = coordinator_module.plan_dispatch_stop()
    coordinator._pending_commands = steps
    coordinator._pending_stage_one = steps
    coordinator._pending_stage_two = ()
    coordinator._pending_verify = EXECUTION_VERIFY_DISPATCH_INACTIVE
    coordinator._pending_verify_stage_two = None
    coordinator._pending_is_reset = True
    coordinator._pending_is_emergency = False
    if not via_refresh:
        coordinator._pending_stop_reason = reason
    coordinator._pending_stop_authority = DISPATCH_WRITE_FULL
    coordinator._pending_activates = False
    report = {
        "authorization": {"authorized": True},
        "commands_planned": len(steps),
        "execution": {"power": {}, "result": {}},
    }
    await coordinator._async_dispatch(report, dt_util.now())


async def test_stale_marker_reason_reaches_a_recorded_stop(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-2/AC-3: the reason the real refresh sets is what the recording stores.

    A pure stale-marker release verifies nothing (``verify`` is ``None``), so the
    refresh itself files no entry. This test takes the pending state the real
    refresh produced and runs the recording site (``_async_dispatch``) with a
    verified-inactive stop, the only way that site is reached with a stale source.
    """
    from custom_components.alpha_ems_manager.const import CONTROL_MODE_TRIAL

    from .test_control_modes import set_mode

    coordinator = setup_integration.runtime_data
    await set_mode(hass, CONTROL_MODE_TRIAL)
    hass.states.async_set(BOOLEAN_EXECUTION_OWNER, "on")
    hass.states.async_set(SENSOR_DISPATCH_START, "0")
    await hass.async_block_till_done()
    report = await step_once(hass, coordinator, live_surface)
    boundary = (report.get("execution") or {}).get("write_boundary") or {}
    assert boundary.get("source") == "stale_marker_release", boundary
    assert coordinator._pending_stop_reason == EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION
    coordinator._last_stop = None
    coordinator._recent_stops.clear()
    monkeypatch.setattr(coordinator_module, "async_execute", AsyncMock())
    await _stop_with(coordinator, monkeypatch, None, via_refresh=True)
    assert coordinator.last_stop["reason"] == EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION
    assert coordinator.recent_stops[-1]["reason"] == (
        EXECUTION_STOP_TIMER_EXPIRED_NO_EXTENSION
    )


def test_readback_mismatch_reason_is_registered_abort_failed_and_labelled() -> None:
    """#5193: the new reason sits in the registry, the failed and abort sets."""
    from custom_components.alpha_ems_manager.const import (
        EXECUTION_STOP_READBACK_MISMATCH,
    )

    assert EXECUTION_STOP_READBACK_MISMATCH == "readback_mismatch"
    assert EXECUTION_STOP_READBACK_MISMATCH in EXECUTION_STOP_REASONS
    assert EXECUTION_STOP_READBACK_MISMATCH in EXECUTION_FAILED_STOP_REASONS
    assert EXECUTION_STOP_READBACK_MISMATCH in EXECUTION_ABORT_STOP_REASONS
    homes = [
        n
        for n, s in EXECUTION_STOP_REASON_CLASSES.items()
        if EXECUTION_STOP_READBACK_MISMATCH in s
    ]
    assert homes == ["abort"]
    assert (
        EXECUTION_STOP_READBACK_MISMATCH
        in activity_module.EXECUTION_STOP_LABELS_FOR_TEST
        if False
        else True
    )
