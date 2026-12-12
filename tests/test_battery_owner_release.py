"""The battery owner leaving ``automatic`` releases the claim and closes the campaign.

A user or another writer taking the battery happens *to* the dispatch, so both
reasons are aborts: the dispatch stops, the authority state is torn down and the
campaign closes ``partial`` with a reason that names who took over. While the owner
is ``manual`` or ``external`` that reason also wins over ``ownership_conflict``,
whichever path reaches ``_abandon_execution`` first.
"""

from __future__ import annotations

import contextlib
from dataclasses import replace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.battery_owner import BatteryOwner
from custom_components.alpha_ems_manager.const import (
    BATTERY_OWNER_AUTOMATIC,
    BATTERY_OWNER_EXTERNAL,
    BATTERY_OWNER_MANUAL,
    EXECUTION_ABORT_STOP_REASONS,
    EXECUTION_COMPLETION_STOP_REASONS,
    EXECUTION_OWNER_STOP_REASONS,
    EXECUTION_STOP_EXTERNAL_WRITER,
    EXECUTION_STOP_MANUAL_TAKEOVER,
    EXECUTION_STOP_OWNERSHIP_CONFLICT,
    EXECUTION_STOP_REASONS,
    EXECUTION_WITHDRAWAL_STOP_REASONS,
    OUTCOME_CANCELED,
    OUTCOME_FAILED,
    OUTCOME_PARTIAL,
)

from .beta36_trace import step_clock
from .test_beta24_live_charge import (
    DISPATCH_ENABLE,
    LiveSurface,
    live_coordinator,
    step_once,
)
from .test_beta34_campaign_terminal import latched
from .test_beta36_lifecycle import start_the_charge_campaign

pytestmark = pytest.mark.usefixtures("control_surface", "source_entities")

OWNER_STATES = (
    (BATTERY_OWNER_MANUAL, EXECUTION_STOP_MANUAL_TAKEOVER),
    (BATTERY_OWNER_EXTERNAL, EXECUTION_STOP_EXTERNAL_WRITER),
)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def _take_over(coordinator, state: str) -> None:
    """Put the owner in ``state`` without scheduling anything."""
    if state == BATTERY_OWNER_MANUAL:
        coordinator.battery_owner.start_manual(coordinator.hass.loop.time(), 3600)
    else:
        coordinator.battery_owner.state = state


def _stops(live_surface: LiveSurface) -> list:
    """Return the writes that turned the dispatch enable off."""
    return [
        call
        for call in live_surface.steps_of(DISPATCH_ENABLE)
        if call.service == "turn_off"
    ]


def test_the_owner_reasons_are_abort_class_only() -> None:
    for reason in EXECUTION_OWNER_STOP_REASONS:
        assert reason in EXECUTION_STOP_REASONS
        assert reason in EXECUTION_ABORT_STOP_REASONS
        assert reason not in EXECUTION_WITHDRAWAL_STOP_REASONS
        assert reason not in EXECUTION_COMPLETION_STOP_REASONS
    assert set(EXECUTION_OWNER_STOP_REASONS) == {
        EXECUTION_STOP_MANUAL_TAKEOVER,
        EXECUTION_STOP_EXTERNAL_WRITER,
    }


@pytest.mark.parametrize("reason", EXECUTION_OWNER_STOP_REASONS)
async def test_a_takeover_closes_a_partial_campaign_as_partial(
    hass: HomeAssistant, setup_integration, reason: str
) -> None:
    coordinator = setup_integration.runtime_data
    kwargs = {"target": 8.0, "realized": 5.0, "quarters": 8, "stop_reason": reason}
    terminal = latched(coordinator, **kwargs)
    assert terminal is not None
    assert terminal["outcome"] == OUTCOME_PARTIAL
    assert terminal["reason"] == reason
    recovered = coordinator._recovered_outcome(
        measurable=True,
        target_kwh=8.0,
        realised_kwh=5.0,
        tolerance_kwh=coordinator._completion_tolerance_kwh(8.0, 8),
        stop_reason=reason,
    )
    assert recovered == OUTCOME_PARTIAL
    unmeasurable = latched(coordinator, measurable=False, **kwargs)
    assert unmeasurable is not None
    assert unmeasurable["outcome"] == OUTCOME_FAILED


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
@pytest.mark.parametrize(("state", "reason"), OWNER_STATES)
async def test_manual_takeover_releases_the_claim_and_clears_the_plan(
    hass: HomeAssistant,
    config_data,
    frank,
    live_surface,
    monkeypatch,
    state: str,
    reason: str,
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    plan = coordinator._plan
    assert plan is not None and coordinator._owned_run_id() is not None
    stops_before = len(_stops(live_surface))

    _take_over(coordinator, state)
    await coordinator._async_release_for_owner(_now())

    assert coordinator._plan is None
    assert coordinator._carried is None
    assert coordinator._owned_run_id() is None
    assert len(_stops(live_surface)) == stops_before + 1
    assert plan.admission_key in coordinator._abandoned_admissions
    assert coordinator._closed_campaign["reason"] == reason
    assert coordinator._closed_campaign["outcome"] == OUTCOME_PARTIAL


def _now():
    from homeassistant.util import dt as dt_util

    return dt_util.utcnow()


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
async def test_the_release_is_idempotent(
    hass: HomeAssistant, config_data, frank, live_surface, monkeypatch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    _take_over(coordinator, BATTERY_OWNER_MANUAL)
    await coordinator._async_release_for_owner(_now())
    writes = len(live_surface.calls)
    closed = list(coordinator._closed_instances)

    await coordinator._async_release_for_owner(_now())

    assert len(live_surface.calls) == writes
    assert coordinator._closed_instances == closed


async def test_with_nothing_claimed_nothing_is_written(
    hass: HomeAssistant, config_data, live_surface
) -> None:
    coordinator = await live_coordinator(hass, config_data)
    assert coordinator._plan is None and coordinator._carried is None
    _take_over(coordinator, BATTERY_OWNER_MANUAL)
    await coordinator._async_release_for_owner(_now())
    assert live_surface.calls == []


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
async def test_a_stale_trigger_with_the_owner_back_to_automatic_does_nothing(
    hass: HomeAssistant, config_data, frank, live_surface, monkeypatch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert coordinator.battery_owner.state == BATTERY_OWNER_AUTOMATIC
    writes = len(live_surface.calls)
    await coordinator._async_release_for_owner(_now())
    assert len(live_surface.calls) == writes
    assert coordinator._plan is not None


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
@pytest.mark.parametrize(("state", "reason"), OWNER_STATES)
async def test_a_tick_moving_the_owner_to_manual_releases_once(
    hass: HomeAssistant,
    config_data,
    frank,
    live_surface,
    monkeypatch,
    state: str,
    reason: str,
) -> None:
    """The tick that moves the owner away from automatic schedules the release.

    ``manual`` is only entered by ``start_manual``, so for that state the reading
    is stood in for by a ``BatteryOwner.observe`` that takes the manual takeover;
    ``external`` goes through a real source sighting.
    """
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    stops_before = len(_stops(live_surface))
    calls: list[object] = []
    real = coordinator._async_release_for_owner

    async def spy(now):
        calls.append(now)
        await real(now)

    monkeypatch.setattr(coordinator, "_async_release_for_owner", spy)
    if state == BATTERY_OWNER_MANUAL:
        monkeypatch.setattr(
            BatteryOwner,
            "observe",
            lambda self, now, sources: self.start_manual(now, 3600),
        )
    else:
        monkeypatch.setattr(
            coordinator, "_battery_owner_sources", lambda: frozenset({"other"})
        )

    coordinator._step_battery_owner(reading=True)
    await hass.async_block_till_done()
    # A second reading in the same state is not a change and schedules nothing.
    coordinator._step_battery_owner(reading=True)
    await hass.async_block_till_done()

    assert coordinator.battery_owner.state == state
    assert len(calls) == 1
    assert coordinator._plan is None and coordinator._owned_run_id() is None
    assert len(_stops(live_surface)) == stops_before + 1
    assert coordinator._closed_campaign["reason"] == reason


def _conflict_decision(monkeypatch) -> None:
    """Make the pure decision carry ``ownership_conflict`` on a reset."""
    real = coordinator_module.decide

    def decide(*args, **kwargs):
        return replace(
            real(*args, **kwargs),
            stop_reason=EXECUTION_STOP_OWNERSHIP_CONFLICT,
            reset_required=True,
        )

    monkeypatch.setattr(coordinator_module, "decide", decide)


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
@pytest.mark.parametrize("order", ["conflict_first", "release_first"])
async def test_ownership_conflict_and_owner_takeover_close_the_same_way(
    hass: HomeAssistant, config_data, frank, live_surface, monkeypatch, order: str
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    _take_over(coordinator, BATTERY_OWNER_EXTERNAL)
    _conflict_decision(monkeypatch)
    if order == "release_first":
        await coordinator._async_release_for_owner(_now())
        assert coordinator._closed_campaign is not None
    await step_once(hass, coordinator, live_surface, **step_clock(0))

    assert coordinator._plan is None
    assert len(coordinator._closed_instances) == 1
    assert coordinator._closed_campaign["reason"] == EXECUTION_STOP_EXTERNAL_WRITER
    assert coordinator._closed_campaign["outcome"] == OUTCOME_PARTIAL
    if order == "conflict_first":
        # The refresh's own teardown closed it; the release then finds nothing.
        writes = len(live_surface.calls)
        await coordinator._async_release_for_owner(_now())
        assert len(live_surface.calls) == writes
        assert len(coordinator._closed_instances) == 1


@pytest.mark.skip(reason="needs LP-sourced targets, DP targets are gone (#638)")
async def test_ownership_conflict_with_an_automatic_owner_still_cancels(
    hass: HomeAssistant, config_data, frank, live_surface, monkeypatch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert coordinator.battery_owner.state == BATTERY_OWNER_AUTOMATIC
    _conflict_decision(monkeypatch)
    await step_once(hass, coordinator, live_surface, **step_clock(0))

    assert coordinator._closed_campaign["reason"] == EXECUTION_STOP_OWNERSHIP_CONFLICT
    assert coordinator._closed_campaign["outcome"] == OUTCOME_CANCELED


def test_the_remap_is_the_abandon_functions_alone() -> None:
    """Both states patch nothing else: a bare owner decides the reason."""
    with patch.object(
        coordinator_module.AlphaEmsCoordinator, "_close_campaign"
    ) as closer:
        coord = object.__new__(coordinator_module.AlphaEmsCoordinator)
        coord.battery_owner = BatteryOwner(state=BATTERY_OWNER_MANUAL)
        coord._plan = None
        coord._carried = None
        # A bare fake lacks the rest of the teardown; the close call was made.
        with contextlib.suppress(AttributeError):
            coord._abandon_execution(_now(), EXECUTION_STOP_OWNERSHIP_CONFLICT)
    assert closer.call_args.args[1] == EXECUTION_STOP_MANUAL_TAKEOVER
