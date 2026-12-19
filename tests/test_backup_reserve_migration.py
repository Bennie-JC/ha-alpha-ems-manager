"""A saved entry without the managed backup reserve option loads unchanged."""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager.const import (
    CONF_MANAGED_BACKUP_RESERVE,
    CONF_PROBE_HUB,
    DEFAULT_MANAGED_BACKUP_RESERVE,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)


class FakeHub:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def async_pb_call(self, slave, address, value, use_call):
        self.calls.append((slave, address, value, use_call))
        return SimpleNamespace(registers=[7] * value)


async def _setup(hass, entry, options=None, hub=None) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    if hub is not None:
        hass.data["modbus"] = {"hub_a": hub}
    entry.add_to_hass(hass)
    if options is not None:
        hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def test_the_option_is_off_by_default() -> None:
    assert DEFAULT_MANAGED_BACKUP_RESERVE is False


async def test_saved_entry_without_the_option_loads_unchanged(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    assert CONF_MANAGED_BACKUP_RESERVE not in mock_config_entry.options
    before = dict(mock_config_entry.options)
    await _setup(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    assert coordinator.config.managed_backup_reserve is False
    assert CONF_MANAGED_BACKUP_RESERVE not in mock_config_entry.options
    assert all(mock_config_entry.options[k] == v for k, v in before.items())
    block = (await async_get_config_entry_diagnostics(hass, mock_config_entry))[
        "backup_reserve"
    ]
    assert block["armed"] is False
    assert block["reason"] == "option_off"
    assert block["writes_total"] == 0


async def test_option_on_with_the_register_unconfirmed_never_touches_the_hub(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    monkeypatch,
) -> None:
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", None)
    hub = FakeHub()
    options = {
        **mock_config_entry.options,
        CONF_PROBE_HUB: "hub_a",
        CONF_MANAGED_BACKUP_RESERVE: True,
    }
    await _setup(hass, mock_config_entry, options, hub)
    coordinator = mock_config_entry.runtime_data
    assert coordinator.config.managed_backup_reserve is True
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    block = (await async_get_config_entry_diagnostics(hass, mock_config_entry))[
        "backup_reserve"
    ]
    assert block["armed"] is False
    assert block["reason"] == "register_unconfirmed"
    assert block["writes_total"] == 0
    # Only the read-only probe (function code 03) may have used the hub.
    assert all(call[3] == "holding" for call in hub.calls)
