"""The own price store and service: construction, load, flush and removal."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import (
    CONF_OWN_PRICE_SOURCE_ENABLED,
    CONFIG_ENTRY_MINOR_VERSION,
    PRICE_STORAGE_KEY,
)
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems_price_service import PriceService
from custom_components.alpha_ems_manager.ems_price_store import PriceStore

DAY = date(2027, 3, 10)
FETCHED = datetime(2027, 3, 9, 13, 5, tzinfo=UTC)


def _day() -> PriceDay:
    start = datetime(2027, 3, 9, 23, 0, tzinfo=UTC)
    prices = tuple(
        (datetime.fromtimestamp(start.timestamp() + 900 * i, UTC), 0.1)
        for i in range(96)
    )
    return PriceDay(day=DAY, source="nordpool", prices=prices, complete=True)


async def _seed(hass: HomeAssistant, entry_id: str) -> None:
    store = PriceStore(hass, entry_id, now=lambda: FETCHED)
    store.put_day(_day(), FETCHED)
    await store.async_flush()


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _with_option(entry: MockConfigEntry, on: bool) -> MockConfigEntry:
    return MockConfigEntry(
        domain=entry.domain,
        title=entry.title,
        data=entry.data,
        options={CONF_OWN_PRICE_SOURCE_ENABLED: on},
        version=entry.version,
        entry_id="own-price-entry",
    )


async def test_stored_false_option_still_builds_the_service(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    """AC-2: a stored ``false`` is migrated away and the service is built."""
    entry = _with_option(mock_config_entry, False)
    await _seed(hass, entry.entry_id)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    assert isinstance(coordinator.price_service, PriceService)
    assert coordinator._own_prices_active() is True
    assert CONF_OWN_PRICE_SOURCE_ENABLED not in entry.options
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    assert coordinator.price_store.days() == [DAY]
    assert len(coordinator.priced_quarters()) > 0


async def test_current_minor_entry_with_false_bypasses_the_migration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    """AC-4: an entry already at the current minor keeps its ``false``, still on."""
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={CONF_OWN_PRICE_SOURCE_ENABLED: False},
        version=mock_config_entry.version,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        entry_id="own-price-entry",
    )
    await _seed(hass, entry.entry_id)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator.config.own_price_source_enabled is False
    assert isinstance(coordinator.price_service, PriceService)
    assert len(coordinator.priced_quarters()) > 0


async def test_unset_option_builds_the_service(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={},
        version=mock_config_entry.version,
        entry_id="own-price-entry",
    )
    await _setup(hass, entry)
    assert isinstance(entry.runtime_data.price_service, PriceService)


async def test_option_on_loads_saved_days_and_flushes_once(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    entry = _with_option(mock_config_entry, True)
    await _seed(hass, entry.entry_id)
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    assert isinstance(coordinator.price_service, PriceService)
    assert coordinator.price_store.days() == [DAY]
    with patch.object(PriceStore, "async_flush", AsyncMock(), create=False) as flush:
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert flush.await_count == 1


async def test_corrupt_store_does_not_fail_setup(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    entry = _with_option(mock_config_entry, True)
    hass_storage[PRICE_STORAGE_KEY.format(entry_id=entry.entry_id)] = {
        "version": 1,
        "minor_version": 1,
        "key": PRICE_STORAGE_KEY.format(entry_id=entry.entry_id),
        "data": {"days": "garbage"},
    }
    await _setup(hass, entry)
    assert entry.runtime_data.price_store.days() == []
    assert entry.runtime_data.price_store.read_only


async def test_entry_removal_deletes_the_store_file(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    key = PRICE_STORAGE_KEY.format(entry_id=mock_config_entry.entry_id)
    await _seed(hass, mock_config_entry.entry_id)
    assert key in hass_storage
    await async_remove_entry(hass, mock_config_entry)
    assert key not in hass_storage


async def test_service_and_store_expose_diagnostic_state(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = PriceStore(hass, "e", 30)
    assert store.retention_days == 30
    service = PriceService(store, AsyncMock())
    assert service.last_status is None
    status = await service.async_refresh(datetime(2027, 3, 10, 9, 0, tzinfo=UTC))
    assert service.last_status is status
