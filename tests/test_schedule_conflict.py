"""The inverter's own time schedule, reported as a conflict (read only)."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.const import (
    CONF_SCHEDULE_CHARGE_START,
    CONF_SCHEDULE_CHARGE_STOP,
    CONF_SCHEDULE_DISCHARGE_START,
    CONF_SCHEDULE_DISCHARGE_STOP,
    CONF_SCHEDULE_ENABLED,
)

from . import test_beta24_live_charge as live_module
from .forecast_helpers import frozen, local
from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    drive_live_charge,
    live_surface,
)

DAY = date(2026, 8, 19)
CHARGE_START = "input_datetime.test_charge_start"
CHARGE_STOP = "input_datetime.test_charge_stop"
DISCHARGE_START = "input_datetime.test_discharge_start"
DISCHARGE_STOP = "input_datetime.test_discharge_stop"

OPTIONS = {
    CONF_SCHEDULE_ENABLED: True,
    CONF_SCHEDULE_CHARGE_START: CHARGE_START,
    CONF_SCHEDULE_CHARGE_STOP: CHARGE_STOP,
    CONF_SCHEDULE_DISCHARGE_START: DISCHARGE_START,
    CONF_SCHEDULE_DISCHARGE_STOP: DISCHARGE_STOP,
}


def _set_windows(hass: HomeAssistant, charge: tuple[str, str], discharge=None) -> None:
    hass.states.async_set(CHARGE_START, charge[0])
    hass.states.async_set(CHARGE_STOP, charge[1])
    if discharge is not None:
        hass.states.async_set(DISCHARGE_START, discharge[0])
        hass.states.async_set(DISCHARGE_STOP, discharge[1])


def _active(hass: HomeAssistant, hour: int, minute: int, options) -> tuple[str, ...]:
    with frozen(local(DAY, hour, minute)):
        return read_snapshot(hass, options=options).conflicting_active


def test_charge_window_is_active_inside_and_not_at_its_stop(hass) -> None:
    _set_windows(hass, ("22:00:00", "06:00:00"))
    assert "scheduled_charge" in _active(hass, 23, 30, OPTIONS)
    assert "scheduled_charge" not in _active(hass, 6, 0, OPTIONS)


def test_discharge_window_is_reported_separately(hass) -> None:
    _set_windows(hass, ("22:00:00", "06:00:00"), ("17:00:00", "20:00:00"))
    active = _active(hass, 18, 0, OPTIONS)
    assert "scheduled_discharge" in active
    assert "scheduled_charge" not in active


def test_disabled_or_no_options_never_conflicts(hass) -> None:
    _set_windows(hass, ("22:00:00", "06:00:00"))
    disabled = {**OPTIONS, CONF_SCHEDULE_ENABLED: False}
    with frozen(local(DAY, 23, 30)):
        plain = read_snapshot(hass)
        assert read_snapshot(hass, options=None) == plain
        assert read_snapshot(hass, options={}) == plain
        assert read_snapshot(hass, options=disabled) == plain
    assert plain.conflicting_active == ()


@pytest.mark.parametrize("state", [None, "unavailable", "unknown", "garbage"])
def test_a_missing_or_unusable_entity_is_no_conflict(hass, state) -> None:
    if state is not None:
        hass.states.async_set(CHARGE_START, state)
        hass.states.async_set(CHARGE_STOP, state)
    assert _active(hass, 23, 30, OPTIONS) == ()


def test_a_half_configured_window_is_no_conflict(hass) -> None:
    hass.states.async_set(CHARGE_START, "22:00:00")
    assert _active(hass, 23, 30, OPTIONS) == ()
    assert _active(hass, 23, 30, {CONF_SCHEDULE_ENABLED: True}) == ()


async def test_an_active_window_stops_the_coordinator_arming(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the window active a plan that would arm authorises and writes nothing."""
    _set_windows(hass, ("09:00:00", "12:00:00"))
    original = live_module.live_coordinator

    async def with_schedule(hass, config_data):
        coordinator = await original(hass, config_data)
        coordinator._schedule_options = dict(OPTIONS)
        return coordinator

    monkeypatch.setattr(live_module, "live_coordinator", with_schedule)
    with patch.object(
        coordinator_module.AlphaEmsCoordinator,
        "_async_dispatch",
        autospec=True,
        side_effect=coordinator_module.AlphaEmsCoordinator._async_dispatch,
    ) as spy:
        coordinator, _trace = await drive_live_charge(
            hass, config_data, frank, live_surface, quarters=4
        )

    # ``_async_dispatch`` runs on every refresh; what matters is that no call
    # carries an authorised command and nothing reached the control surface.
    assert spy.call_count > 0
    for call in spy.call_args_list:
        report = call.args[1] or {}
        assert not (report.get("authorization") or {}).get("authorized"), report
    assert live_surface.calls == []
    snapshot = None
    with frozen(local(DAY, 10, 0)):
        snapshot = read_snapshot(hass, options=coordinator._schedule_options)
    assert "scheduled_charge" in coordinator._blocking_conflicts(snapshot)
    device = (coordinator.control_report or {}).get("device") or {}
    assert "scheduled_charge" in device.get("conflicting_active", []), device
