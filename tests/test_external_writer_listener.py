"""The external-writer listener feeds the battery owner and does nothing else."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    BATTERY_OWNER_AUTOMATIC,
    BATTERY_OWNER_EXTERNAL,
    CONF_STEERING,
    DEFAULT_STEERING,
)

#: The retired option value, spelled out for these tests.
STEERING_LEGACY_DP = "legacy_dp"

FAMILIES = (
    ("family_a", "input_boolean.test_family_a"),
    ("family_b", "input_boolean.test_family_b"),
)
COMPANIONS = (
    "input_boolean.test_family_a_hold",
    "input_boolean.test_family_b_pause",
)
WATCHED = {eid for _, eid in FAMILIES} | set(COMPANIONS)


@pytest.fixture
async def listener_setup(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
):
    """Set up the integration with invented family ids; record the registrations."""
    registrations: list[tuple[list[str], object]] = []
    real = coordinator_module.async_track_state_change_event

    def spy(hass_, entity_ids, action, *args, **kwargs):
        registrations.append((list(entity_ids), action))
        return real(hass_, entity_ids, action, *args, **kwargs)

    with (
        patch.object(coordinator_module, "CONFLICTING_FAMILIES", FAMILIES),
        patch.object(coordinator_module, "CONFLICTING_COMPANIONS", COMPANIONS),
        patch.object(coordinator_module, "async_track_state_change_event", spy),
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    return mock_config_entry, registrations


async def _turn_on(hass: HomeAssistant, entity_id: str, context: Context) -> None:
    hass.states.async_set(entity_id, "off", context=context)
    await hass.async_block_till_done()
    hass.states.async_set(entity_id, "on", context=context)
    await hass.async_block_till_done()


async def test_setup_registers_one_listener_over_every_id(listener_setup):
    entry, registrations = listener_setup
    coord = entry.runtime_data
    mine = [r for r in registrations if r[1] == coord._handle_family_change]
    assert len(mine) == 1
    ids, _ = mine[0]
    assert len(ids) == len(set(ids)) == len(WATCHED)
    assert set(ids) == WATCHED
    assert all(isinstance(i, str) for i in ids)


@pytest.mark.parametrize(
    "entity_id", [FAMILIES[0][1], FAMILIES[1][1], COMPANIONS[0], COMPANIONS[1]]
)
async def test_user_change_makes_the_owner_external(
    hass: HomeAssistant, listener_setup, entity_id
):
    coord = listener_setup[0].runtime_data
    assert coord.battery_owner.state == BATTERY_OWNER_AUTOMATIC
    await _turn_on(hass, entity_id, Context(user_id="test-user"))
    assert coord.battery_owner.state == BATTERY_OWNER_EXTERNAL
    assert coord.battery_owner.sources == {f"user:{entity_id}"}


async def test_own_context_leaves_the_owner_automatic(
    hass: HomeAssistant, listener_setup
):
    coord = listener_setup[0].runtime_data
    own = coord.own_contexts.new_context()
    await _turn_on(hass, FAMILIES[0][1], own)
    assert coord.battery_owner.state == BATTERY_OWNER_AUTOMATIC
    assert coord.battery_owner.sources == frozenset()


async def test_context_without_ids_is_an_automation(
    hass: HomeAssistant, listener_setup
):
    coord = listener_setup[0].runtime_data
    context = Context()
    assert context.user_id is None and context.parent_id is None
    await _turn_on(hass, FAMILIES[1][1], context)
    assert coord.battery_owner.state == BATTERY_OWNER_EXTERNAL
    assert coord.battery_owner.sources == {f"automation:{FAMILIES[1][1]}"}


async def test_unload_removes_the_listener(hass: HomeAssistant, listener_setup):
    entry, _ = listener_setup
    coord = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    await _turn_on(hass, FAMILIES[0][1], Context(user_id="test-user"))
    assert coord.battery_owner.state == BATTERY_OWNER_AUTOMATIC


async def test_legacy_dp_registers_and_makes_no_service_call(
    hass: HomeAssistant, listener_setup
):
    entry, registrations = listener_setup
    assert entry.options.get(CONF_STEERING, DEFAULT_STEERING) == STEERING_LEGACY_DP
    coord = entry.runtime_data
    assert any(r[1] == coord._handle_family_change for r in registrations)
    calls: list[object] = []
    hass.bus.async_listen("call_service", calls.append)
    await _turn_on(hass, FAMILIES[0][1], Context(user_id="test-user"))
    assert calls == []
    assert coord.battery_owner.state == BATTERY_OWNER_EXTERNAL
