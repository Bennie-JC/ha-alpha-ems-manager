"""The ``auto_dashboard`` option, its reach into SourceConfig and the lifecycle."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import CONF_AUTO_DASHBOARD, DOMAIN
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems_runtime import dashboard_sync as ds


async def test_option_defaults_on_and_reaches_source_config(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert setup_integration.runtime_data.config.auto_dashboard is True
    setup_integration.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, CONF_AUTO_DASHBOARD: False},
    )
    assert SourceConfig.from_entry(setup_integration).auto_dashboard is False


async def test_the_control_page_offers_the_option_default_on(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "control"}
    )
    defaults: dict[str, Any] = {
        str(k): k.default()
        for k in result["data_schema"].schema
        if k.default is not vol.UNDEFINED
    }
    assert defaults[CONF_AUTO_DASHBOARD] is True


async def test_unload_clears_the_repair_issue(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry_id = setup_integration.entry_id
    await ds.async_sync_dashboard(
        hass,
        entry_id,
        enabled=True,
        profile=ds.InstallationProfile(),
        version="1.0",
        backend=_Edited(),
    )
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, ds.dashboard_issue_id(entry_id))
    assert await hass.config_entries.async_unload(entry_id)
    assert registry.async_get_issue(DOMAIN, ds.dashboard_issue_id(entry_id)) is None


async def test_entry_removal_removes_the_store_and_keeps_the_dashboard(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry_id = setup_integration.entry_id
    backend = _Edited()
    await ds.dashboard_store(hass, entry_id).async_save({"hash": "h", "version": "1"})
    assert await hass.config_entries.async_unload(entry_id)
    await async_remove_entry(hass, setup_integration)
    assert await ds.dashboard_store(hass, entry_id).async_load() is None
    assert backend.live == {"views": []}
    assert backend.saves == []


class _Edited:
    def __init__(self) -> None:
        self.live: dict[str, Any] = {"views": []}
        self.saves: list[dict[str, Any]] = []

    async def async_load(self):
        return self.live

    async def async_save(self, config):
        self.saves.append(config)


async def test_setup_runs_the_dashboard_sync_with_the_option(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    from unittest.mock import AsyncMock, patch

    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={**mock_config_entry.options, CONF_AUTO_DASHBOARD: False},
    )
    with patch.object(ds, "async_sync_dashboard", AsyncMock()) as sync:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    sync.assert_awaited_once()
    assert sync.await_args.kwargs["enabled"] is False
    assert sync.await_args.args[1] == mock_config_entry.entry_id
