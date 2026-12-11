"""A conflict family turning on mid-quarter stands the coordinator down at once."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    OWNERSHIP_FOREIGN,
    OWNERSHIP_UNPROVEN,
)
from custom_components.alpha_ems_manager.safety import authorize_reset

FAMILIES = (
    ("family_a", "input_boolean.test_family_a"),
    ("family_b", "input_boolean.test_family_b"),
    ("family_c", "input_boolean.test_family_c"),
)
COMPANIONS = ("input_boolean.test_family_a_hold",)


@pytest.fixture
async def coord(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
):
    """Set up the integration with invented family ids and return its coordinator."""
    with (
        patch.object(coordinator_module, "CONFLICTING_FAMILIES", FAMILIES),
        patch.object(coordinator_module, "CONFLICTING_COMPANIONS", COMPANIONS),
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        yield mock_config_entry.runtime_data


class _Gate:
    """Wrap ``async_refresh``: count calls and optionally hold the first one."""

    def __init__(self, coord, *, hold: bool = False) -> None:
        self.calls = 0
        self.release = asyncio.Event()
        if not hold:
            self.release.set()
        self._real = coord.async_refresh
        coord.async_refresh = self

    async def __call__(self) -> None:
        self.calls += 1
        await self.release.wait()
        await self._real()


async def _set(hass: HomeAssistant, entity_id: str, state: str) -> None:
    hass.states.async_set(entity_id, state, context=Context(user_id="test-user"))
    await hass.async_block_till_done()


async def test_family_on_runs_the_real_update_and_arms_nothing(
    hass: HomeAssistant, coord
):
    update_calls: list[int] = []
    real_update = coord._async_update_data

    async def update_spy():
        update_calls.append(1)
        return await real_update()

    with (
        patch.object(coord, "_async_update_data", update_spy),
        patch.object(coord, "_arm_entry") as arm_entry,
        patch.object(coord, "_arm_plan_block") as arm_block,
    ):
        await _set(hass, FAMILIES[0][1], "off")
        before = len(update_calls)
        await _set(hass, FAMILIES[0][1], "on")
        await hass.async_block_till_done()
        assert len(update_calls) == before + 1
        assert arm_entry.call_count == 0
        assert arm_block.call_count == 0


async def test_the_first_on_transition_refreshes_at_once(hass: HomeAssistant, coord):
    gate = _Gate(coord, hold=True)
    await _set(hass, FAMILIES[0][1], "off")
    assert gate.calls == 0
    hass.states.async_set(FAMILIES[0][1], "on")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # Started without waiting for any debounce cooldown.
    assert gate.calls == 1
    gate.release.set()
    await hass.async_block_till_done()


async def test_three_families_while_one_refresh_runs_give_two_in_total(
    hass: HomeAssistant, coord
):
    gate = _Gate(coord, hold=True)
    for _, eid in FAMILIES:
        await _set(hass, eid, "off")
    for _, eid in FAMILIES:
        hass.states.async_set(eid, "on")
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert gate.calls == 1
    gate.release.set()
    await hass.async_block_till_done()
    assert gate.calls == 2
    assert coord._family_refresh_running is False
    assert coord._family_refresh_pending is False


async def test_companion_on_and_family_off_trigger_no_refresh(
    hass: HomeAssistant, coord
):
    await _set(hass, FAMILIES[0][1], "on")
    gate = _Gate(coord)
    await _set(hass, COMPANIONS[0], "off")
    await _set(hass, COMPANIONS[0], "on")
    await _set(hass, FAMILIES[0][1], "off")
    await hass.async_block_till_done()
    assert gate.calls == 0


async def test_a_reset_of_the_own_dispatch_stays_allowed_during_a_conflict(
    hass: HomeAssistant, coord
):
    await _set(hass, FAMILIES[0][1], "on")
    assert coord._blocking_conflicts(None) == ()  # no snapshot: no veto here
    decision = authorize_reset(
        ownership=coord_owned(),
        stopping_action="charge",
        stop_reason="target_reached",
        steps_planned=6,
    )
    assert decision.authorized is True
    for other in (OWNERSHIP_FOREIGN, OWNERSHIP_UNPROVEN):
        assert (
            authorize_reset(
                ownership=other,
                stopping_action="charge",
                stop_reason="target_reached",
                steps_planned=6,
            ).authorized
            is False
        )


def coord_owned() -> str:
    from custom_components.alpha_ems_manager.const import OWNERSHIP_OWNED

    return OWNERSHIP_OWNED
