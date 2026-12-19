"""Shared helpers of the start cooldown tests (#2113). Synthetic values only.

They drive the real coordinator, authorisation and staged send against a control
surface that answers what is written to it.
"""

from __future__ import annotations

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_STATE_EXECUTING,
    OWNERSHIP_FOREIGN,
    REFUSE_COOLDOWN,
)

from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import LiveSurface, charge_now_price, live_coordinator
from .test_economic_published import allow_trading


async def _coordinator(hass, config_data, frank, monkeypatch):
    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    return coordinator


def _snapshot(hass, coordinator):
    return coord_mod.read_snapshot(hass, options=coordinator._schedule_options)


async def _refresh(hass, coordinator, surface: LiveSurface, moment) -> dict:
    surface.at(moment)
    await refresh_at(coordinator, moment)
    await hass.async_block_till_done()
    return coordinator.control_report or {}


def _charge_writes(surface: LiveSurface, since: int) -> list[float]:
    return [
        float(call.data["value"])
        for call in surface.calls[since:]
        if call.data["entity_id"] == DISPATCH_POWER and float(call.data["value"]) < 0.0
    ]


def _assert_started(hass, report: dict, surface: LiveSurface, since: int) -> None:
    authorization = report.get("authorization") or {}
    assert authorization.get("refusal") != REFUSE_COOLDOWN, authorization
    assert authorization.get("authorized") is True, authorization
    # Stage one claimed the marker, stage two wrote the charge power.
    assert hass.states.get(BOOLEAN_EXECUTION_OWNER).state == "on"
    assert _charge_writes(surface, since), surface.calls[since:]
    assert report.get("state") == CONTROL_STATE_EXECUTING
    execution = report.get("execution") or {}
    assert (execution.get("ownership") or {}).get("state") != OWNERSHIP_FOREIGN


async def _admitted(hass, coordinator, surface: LiveSurface) -> None:
    """The two refreshes before the campaign's charge quarter: nothing armed."""
    for minute in (0, 15):
        report = await _refresh(hass, coordinator, surface, local(NORMAL, 10, minute))
        assert (report.get("authorization") or {}).get("authorized") is False
    assert coordinator.store.execution_record is None
