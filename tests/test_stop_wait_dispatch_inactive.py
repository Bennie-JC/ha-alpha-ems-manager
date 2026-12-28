"""Two-phase own stop: cleanup waits for Dispatch Start to read 0 (default off).

Synthetic values only. The stop is driven through the real
``_async_stop_dispatch`` and the tick hook; only the send site is a recorder, so
the written step lists are exactly what would reach the adapter. Time-dependent
cases pass an explicit ``now``: a far-past stop instant makes any sensor state
"newer than the stop", a far-future one makes it "older" (a stale reading).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    SENSOR_DISPATCH_START,
    CommandStep,
    is_stop_or_cleanup_steps,
    plan_dispatch_cleanup,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    LIFECYCLE_CLEANUP_COMPLETE,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_OWNED,
    STOP_SCOPE_ABORT,
    STOP_SCOPE_CAMPAIGN,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import stale_marker
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface, owned_live_charge

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

PAST = datetime(2020, 1, 1, 3, 0, tzinfo=UTC)
FUTURE = datetime(2100, 1, 1, 3, 0, tzinfo=UTC)
CUTOFF = 40
FULL_CLEANUP = plan_dispatch_cleanup(CUTOFF)
REDUCED = plan_dispatch_cleanup(values=False)
STOP = plan_dispatch_stop()
ALL_SCOPES = (STOP_SCOPE_ROW, STOP_SCOPE_CAMPAIGN, STOP_SCOPE_ABORT)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def _rig(hass, config_data, frank, live_surface, *, option: bool):
    """Return an owning coordinator whose send site records the step lists."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator.config = replace(
        coordinator.config, execution_stop_wait_dispatch_inactive=option
    )
    coordinator._ownership_now = lambda *_: OWNERSHIP_OWNED
    coordinator._resting_cutoff = lambda *_: CUTOFF
    sent: list[tuple[CommandStep, ...]] = []

    async def record(steps, *, now, verify, intent=None):
        sent.append(tuple(steps))
        return True

    coordinator._async_send_locked = record
    return coordinator, sent


def _flat(sent):
    return [step for steps in sent for step in steps]


def _ids(steps):
    return [step.entity_id for step in steps]


def _register(hass, value: str) -> None:
    hass.states.async_set(SENSOR_DISPATCH_START, value)


async def _stop(coordinator, hass, now=PAST, scope=STOP_SCOPE_ROW):
    return await coordinator._async_stop_dispatch(
        now,
        read_snapshot(hass),
        EXECUTION_STOP_TIMER_NOT_REFRESHED,
        scope=scope,
    )


# -- device layer -----------------------------------------------------------


def test_reduced_cleanup_is_duration_pv_marker_only() -> None:
    assert _ids(REDUCED) == [
        DISPATCH_DURATION,
        DISPATCH_PV_SWITCH,
        BOOLEAN_EXECUTION_OWNER,
    ]
    assert plan_dispatch_cleanup(CUTOFF) == plan_dispatch_cleanup(CUTOFF, values=True)
    assert DISPATCH_POWER in _ids(FULL_CLEANUP)
    assert DISPATCH_CUTOFF_SOC in _ids(FULL_CLEANUP)


def test_outage_gate_accepts_reduced_set_and_refuses_other_shapes() -> None:
    assert is_stop_or_cleanup_steps(REDUCED)
    assert is_stop_or_cleanup_steps(FULL_CLEANUP)
    assert not is_stop_or_cleanup_steps(REDUCED[:2])
    assert not is_stop_or_cleanup_steps(REDUCED[1:])
    assert not is_stop_or_cleanup_steps((*REDUCED, FULL_CLEANUP[0]))
    assert not is_stop_or_cleanup_steps((REDUCED[0], REDUCED[2]))
    assert not is_stop_or_cleanup_steps((FULL_CLEANUP[0],))


# -- AC-1: option off ---------------------------------------------------------


@pytest.mark.parametrize("scope", ALL_SCOPES)
async def test_option_off_writes_stop_then_full_cleanup_as_today(
    hass, config_data, source_entities, frank, live_surface, scope
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=False)
    battery_plan = coordinator.battery_plan

    assert await _stop(coordinator, hass, scope=scope)

    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None
    assert "cleanup_reason" not in coordinator.last_stop
    assert coordinator.battery_plan == battery_plan


# -- AC-2 / AC-8 / AC-11: no power or cutoff while the register is active -------


@pytest.mark.parametrize("scope", ALL_SCOPES)
async def test_active_register_defers_cleanup_no_power_or_cutoff_write(
    hass, config_data, source_entities, frank, live_surface, scope
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")

    assert await _stop(coordinator, hass, scope=scope)

    assert sent == [STOP]
    written = _ids(_flat(sent))
    assert DISPATCH_POWER not in written and DISPATCH_CUTOFF_SOC not in written
    assert coordinator._pending_cleanup is not None
    assert coordinator._pending_cleanup["scope"] == scope


async def test_replay_stop_at_soc_79_reserve_40_waits_for_register(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """The 28-12 pattern: cutoff 40 under SoC 79 would discharge at maximum."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    hass.states.async_set("sensor.alphaess_battery_soc", "79.2")
    _register(hass, "40500")
    await _stop(coordinator, hass)
    for step in range(3):
        await coordinator._async_pending_stop_cleanup(
            PAST + timedelta(seconds=step), read_snapshot(hass)
        )
    cutoff_writes = [s for s in _flat(sent) if s.entity_id == DISPATCH_CUTOFF_SOC]
    assert cutoff_writes == []
    assert DISPATCH_POWER not in _ids(_flat(sent))

    _register(hass, "0")
    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=4), read_snapshot(hass)
    )
    assert _flat(sent)[-len(FULL_CLEANUP) :] == list(FULL_CLEANUP)


# -- AC-3: site A ---------------------------------------------------------------


async def test_site_a_register_already_zero_runs_full_cleanup_now(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "0")
    notes = []
    coordinator._note_lifecycle = lambda state, now: notes.append(state)

    assert await _stop(coordinator, hass)

    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None
    assert LIFECYCLE_CLEANUP_COMPLETE in notes
    assert coordinator.last_stop["cleanup_reason"] == "start_register_inactive"


async def test_site_a_stale_zero_from_before_the_stop_does_not_pass(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "0")

    await _stop(coordinator, hass, now=FUTURE)

    assert sent == [STOP]
    assert coordinator._pending_cleanup is not None


# -- AC-4: site B ---------------------------------------------------------------


async def test_site_b_tick_sends_full_cleanup_when_register_reads_zero(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)
    notes = []
    coordinator._note_lifecycle = lambda state, now: notes.append(state)
    _register(hass, "0")

    await coordinator._async_physical_tick(PAST + timedelta(seconds=5))

    assert sent == [STOP, FULL_CLEANUP]
    assert notes == [LIFECYCLE_CLEANUP_COMPLETE]
    assert coordinator._pending_cleanup is None
    assert coordinator.last_stop["cleanup_reason"] == "start_register_inactive"
    assert coordinator.recent_stops[-1]["cleanup_reason"] == "start_register_inactive"


async def test_pending_cleanup_waits_while_register_active_before_deadline(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)

    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=9), read_snapshot(hass)
    )

    assert sent == [STOP]
    assert coordinator._pending_cleanup is not None


# -- AC-5 / AC-9: site C --------------------------------------------------------


async def test_site_c_deadline_sends_reduced_cleanup_and_records_timeout(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)
    notes = []
    coordinator._note_lifecycle = lambda state, now: notes.append(state)

    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=10), read_snapshot(hass)
    )

    assert sent == [STOP, REDUCED]
    assert _ids(REDUCED) == [
        DISPATCH_DURATION,
        DISPATCH_PV_SWITCH,
        BOOLEAN_EXECUTION_OWNER,
    ]
    assert _ids(_flat(sent)) == [DISPATCH_ENABLE, *_ids(REDUCED)]
    assert notes == [LIFECYCLE_CLEANUP_COMPLETE]
    assert coordinator._pending_cleanup is None
    assert coordinator.last_stop["cleanup_reason"] == "start_register_timeout"


# -- AC-6: ownership while pending ------------------------------------------------


async def test_pending_record_dropped_without_write_when_new_dispatch_armed(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)
    coordinator.store.execution_record = {"run_id": "new"}
    _register(hass, "0")

    await coordinator._async_pending_stop_cleanup(PAST, read_snapshot(hass))

    assert sent == [STOP]
    assert coordinator._pending_cleanup is None


async def test_pending_record_dropped_without_write_when_authority_lost(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)
    coordinator._ownership_now = lambda *_: OWNERSHIP_FOREIGN

    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=30), read_snapshot(hass)
    )

    assert sent == [STOP]
    assert coordinator._pending_cleanup is None


async def test_pending_state_is_not_evidence_and_marker_stays_on(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)

    assert BOOLEAN_EXECUTION_OWNER not in _ids(_flat(sent))
    assert coordinator.store.execution_record is None
    assert coordinator._owned_run_id() is None


async def test_restart_while_pending_leaves_no_pending_and_stale_marker_applies(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, _ = await _rig(hass, config_data, frank, live_surface, option=True)
    _register(hass, "40500")
    await _stop(coordinator, hass)
    assert coordinator._pending_cleanup is not None

    restarted = AlphaEmsCoordinator(hass, coordinator.config_entry)
    assert restarted._pending_cleanup is None

    hass.states.async_set(BOOLEAN_EXECUTION_OWNER, "on")
    _register(hass, "0")
    evidence = restarted._evidence_for(read_snapshot(hass), PAST)
    assert stale_marker(evidence)


# -- AC-7: emergency self stop ----------------------------------------------------


@pytest.mark.parametrize("option", [True, False])
async def test_emergency_self_stop_unchanged_and_sets_no_pending(
    monkeypatch, hass, config_data, source_entities, frank, live_surface, option
) -> None:
    coordinator, _sent = await _rig(
        hass, config_data, frank, live_surface, option=option
    )
    coordinator._async_send_locked = AsyncMock(return_value=True)
    monkeypatch.setattr(coord_mod, "emergency_self_stop_authorized", lambda **_: True)

    await coordinator._async_emergency_self_stop(PAST, read_snapshot(hass))

    steps = [c.args[0] for c in coordinator._async_send_locked.await_args_list]
    assert steps == [plan_dispatch_stop()]
    assert coordinator._pending_cleanup is None
