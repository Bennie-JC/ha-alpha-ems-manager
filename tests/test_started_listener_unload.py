"""The one-time started and stop listeners are not unsubscribed after firing."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def test_unload_after_started_logs_no_error_and_syncs_once(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    hass.set_state(CoreState.not_running)
    mock_config_entry.add_to_hass(hass)
    sync = AsyncMock()
    with patch("custom_components.alpha_ems_manager.async_run_dashboard_sync", sync):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        assert sync.await_count == 1  # the setup sync
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()
        assert sync.await_count == 2  # exactly one more
        caplog.clear()
        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert "unknown job listener" not in caplog.text


async def test_unload_before_started_removes_the_listener(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> None:
    hass.set_state(CoreState.not_running)
    mock_config_entry.add_to_hass(hass)
    sync = AsyncMock()
    with patch("custom_components.alpha_ems_manager.async_run_dashboard_sync", sync):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        before = sync.await_count
        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass.async_block_till_done()
    assert sync.await_count == before
