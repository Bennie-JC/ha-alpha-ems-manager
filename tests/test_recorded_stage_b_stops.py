"""Stage-B resets, the degraded stop and the self-stop are recorded (#2862).

Also: a published net-export quarter that ends undelivered is filed (#2864).
"""

from __future__ import annotations

import dataclasses
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_STOP_MARKER_LOST,
    EXECUTION_STOP_SWITCHED_OFF,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    EXECUTION_STOP_WINDOW_ENDED,
    EXECUTION_VERIFY_DISPATCH_INACTIVE,
    QUARTER_END_EXPIRED,
    QUARTER_END_EXPORT_UNDELIVERED,
    STOP_SCOPE_ABORT,
    STOP_SCOPE_CAMPAIGN,
)
from custom_components.alpha_ems_manager.coordinator import (
    DISPATCH_WRITE_FULL,
    DISPATCH_WRITE_STOP_ONLY,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def _dispatch_stop(coordinator, monkeypatch, *, landed, emergency, reason):
    monkeypatch.setattr(coordinator_module, "async_execute", AsyncMock())
    monkeypatch.setattr(coordinator, "_staged_write_landed", lambda *a, **k: landed)
    steps = coordinator_module.plan_dispatch_stop()
    coordinator._pending_commands = steps
    coordinator._pending_stage_one = steps
    coordinator._pending_stage_two = ()
    coordinator._pending_verify = EXECUTION_VERIFY_DISPATCH_INACTIVE
    coordinator._pending_verify_stage_two = None
    coordinator._pending_is_reset = not emergency
    coordinator._pending_is_emergency = emergency
    coordinator._pending_stop_reason = reason
    coordinator._pending_stop_authority = (
        DISPATCH_WRITE_STOP_ONLY if emergency else DISPATCH_WRITE_FULL
    )
    coordinator._pending_activates = False
    report = {
        "authorization": {"authorized": True},
        "commands_planned": len(steps),
        "execution": {"power": {}, "result": {}},
    }
    await coordinator._async_dispatch(report, dt_util.now())


@pytest.mark.parametrize(
    ("emergency", "reason", "scope", "authority"),
    [
        (False, EXECUTION_STOP_WINDOW_ENDED, STOP_SCOPE_CAMPAIGN, DISPATCH_WRITE_FULL),
        (False, EXECUTION_STOP_SWITCHED_OFF, STOP_SCOPE_CAMPAIGN, DISPATCH_WRITE_FULL),
        (
            True,
            EXECUTION_STOP_MARKER_LOST,
            STOP_SCOPE_ABORT,
            DISPATCH_WRITE_STOP_ONLY,
        ),
    ],
)
async def test_verified_reset_or_degraded_stop_is_recorded(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
    emergency,
    reason,
    scope,
    authority,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    coordinator._last_stop = None
    coordinator._recent_stops.clear()

    await _dispatch_stop(
        coordinator, monkeypatch, landed=True, emergency=emergency, reason=reason
    )

    stop = coordinator.last_stop
    assert stop is not None
    assert (stop["reason"], stop["scope"], stop["authority"]) == (
        reason,
        scope,
        authority,
    )
    assert stop["quarter_start"] is not None  # recorded before the teardown
    assert coordinator.recent_stops == [stop]


async def test_unverified_reset_is_not_recorded(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    coordinator._last_stop = None
    coordinator._recent_stops.clear()

    await _dispatch_stop(
        coordinator,
        monkeypatch,
        landed=False,
        emergency=False,
        reason=EXECUTION_STOP_WINDOW_ENDED,
    )

    assert coordinator.last_stop is None and coordinator.recent_stops == []


async def test_emergency_self_stop_is_recorded(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    coordinator._last_stop = None
    coordinator._recent_stops.clear()
    monkeypatch.setattr(
        coordinator_module,
        "authorize_emergency_self_stop",
        lambda **kw: type("D", (), {"authorized": True})(),
    )
    monkeypatch.setattr(coordinator, "_async_send_locked", AsyncMock(return_value=True))
    snapshot = read_snapshot(hass, options=coordinator._schedule_options)

    await coordinator._async_emergency_self_stop(dt_util.now(), snapshot)

    stop = coordinator.last_stop
    assert stop is not None
    assert stop["reason"] == EXECUTION_STOP_MARKER_LOST
    assert stop["scope"] == STOP_SCOPE_ABORT
    assert coordinator.recent_stops == [stop]


async def test_unlanded_self_stop_is_not_recorded(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._last_stop = None
    coordinator._recent_stops.clear()
    monkeypatch.setattr(
        coordinator_module,
        "authorize_emergency_self_stop",
        lambda **kw: type("D", (), {"authorized": True})(),
    )
    monkeypatch.setattr(
        coordinator, "_async_send_locked", AsyncMock(return_value=False)
    )
    snapshot = read_snapshot(hass, options=coordinator._schedule_options)

    await coordinator._async_emergency_self_stop(dt_util.now(), snapshot)

    assert coordinator.last_stop is None


def _export_quarter(target: float):
    return dataclasses.replace(
        quarter_at(10, 45),
        intent=EXECUTION_INTENT_NET_EXPORT,
        grid_export_target_kwh=target,
    )


async def test_undelivered_export_quarter_is_filed_with_a_reason(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = _export_quarter(0.5)
    install(coordinator, quarter)
    coordinator._admission_refusal = None
    coordinator._quarter_grid_export_kwh = 0.0

    coordinator._record_completed_quarter(quarter, QUARTER_END_EXPIRED)

    record = coordinator._export_refusals[quarter.quarter_start.isoformat()]
    assert record["kind"] == "export_not_armed"
    assert record["reason"] == QUARTER_END_EXPORT_UNDELIVERED
    assert record["source"] == "quarter_end"


async def test_undelivered_export_keeps_the_first_refusal_code(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = _export_quarter(0.5)
    install(coordinator, quarter)
    coordinator._admission_refusal = "admission_abandoned"
    coordinator._quarter_grid_export_kwh = 0.0

    coordinator._record_completed_quarter(quarter, QUARTER_END_EXPIRED)

    key = quarter.quarter_start.isoformat()
    assert coordinator._export_refusals[key]["reason"] == "admission_abandoned"


async def test_delivered_or_unpublished_export_is_not_filed(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    delivered = _export_quarter(0.5)
    install(coordinator, delivered)
    # Within METER_AUDIT_TOLERANCE_KWH of the 0.5 target: delivered (#4915).
    coordinator._quarter_grid_export_kwh = 0.495
    coordinator._record_completed_quarter(delivered, QUARTER_END_EXPIRED)
    zero_target = _export_quarter(0.0)
    install(coordinator, zero_target)
    coordinator._quarter_grid_export_kwh = 0.0
    coordinator._record_completed_quarter(zero_target, QUARTER_END_EXPIRED)
    charge = quarter_at(11, 0)
    install(coordinator, charge)
    coordinator._record_completed_quarter(charge, QUARTER_END_EXPIRED)

    assert coordinator._export_refusals == {}


async def test_deadman_reset_stamps_post_stop_cleanup_through_the_real_handler(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
) -> None:
    """#5054 AC-6: the staged reset lands stop and cleanup in one sequence."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45))
    coordinator.config = dataclasses.replace(
        coordinator.config, execution_post_stop_peak_shadow=True
    )

    await _dispatch_stop(
        coordinator,
        monkeypatch,
        landed=True,
        emergency=False,
        reason=EXECUTION_STOP_TIMER_NOT_REFRESHED,
    )

    rec = coordinator._post_stop_pending
    assert rec is not None
    assert rec["stop_kind"] == "deadman_expiry"
    assert rec["seconds_stop_to_cleanup"] == 0.0
    assert rec["cleanup_kind"] == "full"
    coordinator._cancel_post_stop_peak_timer()
