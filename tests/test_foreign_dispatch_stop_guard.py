"""A stop or release never writes to a dispatch Alpha EMS does not own.

Every test goes through a coordinator entry point (the physical tick or the
battery-owner release), never the stop helper alone, so the call-site wiring is
what is proven. The user's dispatch is an active dispatch whose marker is off and
whose causal record is gone; the plan's last row expires underneath it.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_ENABLE,
    DISPATCH_ENTITIES,
    DISPATCH_POWER,
    SENSOR_DISPATCH_START,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_OFF,
    CONTROL_MODE_SHADOW,
    QUARTER_END_EXPIRED,
)
from custom_components.alpha_ems_manager.execution import (
    OWNERSHIP_DEGRADED,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_RELEASING,
    OWNERSHIP_UNPROVEN,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import quarter_at
from .test_beta29_quarter_authority_lifecycle import orphan_the_quarter

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

EXPIRY = local(NORMAL, 11, 0)
REFUSED = (OWNERSHIP_FOREIGN, OWNERSHIP_UNPROVEN, OWNERSHIP_RELEASING)
LOG_MARK = "Dispatch stop for"


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def _written(live_surface: LiveSurface) -> list[str]:
    return [call.data["entity_id"] for call in live_surface.calls]


def _dispatch_state(hass: HomeAssistant) -> dict[str, str]:
    ids = (*DISPATCH_ENTITIES, BOOLEAN_EXECUTION_OWNER, SENSOR_DISPATCH_START)
    return {eid: str(getattr(hass.states.get(eid), "state", None)) for eid in ids}


def _users_dispatch(coordinator) -> None:
    """Turn the running dispatch into one the user armed: no marker, no record."""
    coordinator.hass.states.async_set(BOOLEAN_EXECUTION_OWNER, "off")
    coordinator.store.execution_record = None


async def _expiring_row(hass, config_data, frank, live_surface):
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    orphan_the_quarter(coordinator, quarter_at(10, 45, battery=2.0, authorised=2.0))
    return coordinator


async def test_users_dispatch_survives_the_last_row_expiring(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    _users_dispatch(coordinator)
    before = _dispatch_state(hass)
    live_surface.calls.clear()

    await coordinator._async_physical_tick(EXPIRY)

    assert _written(live_surface) == []
    assert _dispatch_state(hass) == before
    # The in-memory teardown still happened.
    assert coordinator._quarter is None
    assert coordinator._plan is None


@pytest.mark.parametrize("state", [OWNERSHIP_UNPROVEN, OWNERSHIP_RELEASING])
async def test_unproven_or_releasing_dispatch_is_not_written_on_expiry(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    state: str,
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    before = _dispatch_state(hass)
    live_surface.calls.clear()

    with patch.object(coordinator, "_ownership_now", return_value=state):
        await coordinator._async_physical_tick(EXPIRY)

    assert _written(live_surface) == []
    assert _dispatch_state(hass) == before
    assert coordinator._quarter is None


async def test_owned_dispatch_still_gets_stop_then_the_floor_hold(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    from .conftest import BATTERY_SOC, set_sensor

    # Near the reserve: well above it the stop releases instead (#2417).
    set_sensor(hass, BATTERY_SOC, 5, "%", "battery")

    await coordinator._async_physical_tick(EXPIRY)

    sent = _written(live_surface)
    # The setup is Live and a reserve floor applies, so after the stop the row end
    # writes the volatile floor hold (#1972) instead of the resting cleanup: the
    # dispatch is turned on again at power 0 with the floor as cutoff, and the
    # ownership marker is claimed again (never released) because the hold is
    # still ours (#2113). The stop comes first; the foreign-dispatch tests below
    # keep proving nothing is written without ownership.
    assert sent[0] == DISPATCH_ENABLE
    assert sent[-1] == DISPATCH_ENABLE
    marker = [
        call.service
        for call in live_surface.calls
        if call.data["entity_id"] == BOOLEAN_EXECUTION_OWNER
    ]
    assert marker == ["turn_on"]
    assert sent.index(BOOLEAN_EXECUTION_OWNER) == 1
    assert len(sent) > 2
    assert coordinator._floor_hold is not None
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert float(hass.states.get(DISPATCH_POWER).state) == 0.0
    assert hass.states.get(BOOLEAN_EXECUTION_OWNER).state == "on"
    row = list(coordinator._completed_quarters)[-1]
    assert row["completion_reason"] == QUARTER_END_EXPIRED


async def test_degraded_dispatch_gets_enable_off_only_on_expiry(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    live_surface.calls.clear()

    with patch.object(coordinator, "_ownership_now", return_value=OWNERSHIP_DEGRADED):
        await coordinator._async_physical_tick(EXPIRY)

    assert _written(live_surface) == [DISPATCH_ENABLE]
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    assert coordinator._quarter is None


@pytest.mark.parametrize("mode", [CONTROL_MODE_SHADOW, CONTROL_MODE_OFF])
async def test_shadow_and_off_mode_write_nothing(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    mode: str,
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    coordinator.set_control_mode(mode)
    live_surface.calls.clear()

    await coordinator._async_physical_tick(EXPIRY)

    assert _written(live_surface) == []


async def _release(coordinator, hass, live_surface, state=None):
    coordinator.battery_owner.start_manual(0.0, 900)
    live_surface.calls.clear()
    if state is None:
        await coordinator._async_release_for_owner(EXPIRY)
        return
    with patch.object(coordinator, "_ownership_now", return_value=state):
        await coordinator._async_release_for_owner(EXPIRY)


async def test_release_for_owner_does_not_write_a_foreign_dispatch(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    _users_dispatch(coordinator)
    before = _dispatch_state(hass)

    await _release(coordinator, hass, live_surface)

    assert _written(live_surface) == []
    assert _dispatch_state(hass) == before
    assert coordinator._plan is None


async def test_release_for_owner_does_not_write_an_unproven_dispatch(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    before = _dispatch_state(hass)

    await _release(coordinator, hass, live_surface, OWNERSHIP_UNPROVEN)

    assert _written(live_surface) == []
    assert _dispatch_state(hass) == before


async def test_release_for_owner_degraded_gets_enable_off_only(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)

    await _release(coordinator, hass, live_surface, OWNERSHIP_DEGRADED)

    assert _written(live_surface) == [DISPATCH_ENABLE]


async def test_release_for_owner_owned_still_gets_stop_then_cleanup(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)

    await _release(coordinator, hass, live_surface)

    sent = _written(live_surface)
    assert sent[0] == DISPATCH_ENABLE
    assert sent[-1] == BOOLEAN_EXECUTION_OWNER
    assert len(sent) > 2


async def test_refusal_logs_once_per_episode(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    caplog,
) -> None:
    coordinator = await _expiring_row(hass, config_data, frank, live_surface)
    _users_dispatch(coordinator)
    caplog.set_level(logging.WARNING, logger=coord_mod.__name__)
    caplog.clear()

    async def expire() -> None:
        orphan_the_quarter(coordinator, quarter_at(10, 45, battery=2.0, authorised=2.0))
        await coordinator._async_physical_tick(EXPIRY)

    await expire()
    await expire()
    assert caplog.text.count(LOG_MARK) == 1
    assert _written(live_surface) == []

    # The user's dispatch ends: the episode is over, the latch clears.
    hass.states.async_set(DISPATCH_ENABLE, "off")
    hass.states.async_set(SENSOR_DISPATCH_START, "0")
    await coordinator._async_physical_tick(EXPIRY + timedelta(minutes=1))
    # A new foreign dispatch, a new expiring row: logs again.
    hass.states.async_set(DISPATCH_ENABLE, "on")
    hass.states.async_set(SENSOR_DISPATCH_START, "1")
    await expire()
    assert caplog.text.count(LOG_MARK) == 2
