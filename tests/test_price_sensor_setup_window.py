"""Price sensors at add time after a real setup with a populated price store.

#2663 / #2664. All data is invented. The store is preloaded through the
Home Assistant storage mock, so the real ``async_prepare``, first refresh and
platform forwarding run in their real order.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_OWN_PRICE_SOURCE_ENABLED,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    PRICE_STORAGE_KEY,
    PRICE_STORAGE_VERSION,
)

STEP = timedelta(minutes=15)
ENTRY_ID = "price_window_entry"
KEYS = ("import_price", "export_price")


def _quarter_floor(now: datetime) -> datetime:
    return now - timedelta(
        minutes=now.minute % 15, seconds=now.second, microseconds=now.microsecond
    )


def _stored_day(start: datetime, count: int) -> dict:
    prices = {(start + STEP * i).isoformat(): 0.10 + 0.01 * i for i in range(count)}
    return {
        "source": "invented",
        "fetched_at": datetime.now(UTC).isoformat(),
        "complete": False,
        "reason": None,
        "resolution": "quarter",
        "quarter_count": len(prices),
        "prices": prices,
    }


async def _setup(
    hass,
    config_data,
    hass_storage,
):
    now = dt_util.utcnow()
    floor = _quarter_floor(now)
    # Covers the current quarter: from one quarter back to seven ahead.
    start = floor - STEP
    day = start.astimezone(UTC).date()
    hass_storage[PRICE_STORAGE_KEY.format(entry_id=ENTRY_ID)] = {
        "version": PRICE_STORAGE_VERSION,
        "key": PRICE_STORAGE_KEY.format(entry_id=ENTRY_ID),
        "data": {"days": {day.isoformat(): _stored_day(start, 9)}},
    }
    first_states: dict[str, object] = {}

    def _record(event) -> None:
        new = event.data.get("new_state")
        if new is not None and new.entity_id not in first_states:
            first_states[new.entity_id] = new

    hass.bus.async_listen(EVENT_STATE_CHANGED, _record)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Alpha EMS",
        data=config_data,
        options={CONF_OWN_PRICE_SOURCE_ENABLED: True},
        version=CONFIG_ENTRY_VERSION,
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    ids = {
        key: registry.async_get_entity_id("sensor", DOMAIN, f"{ENTRY_ID}_{key}")
        for key in KEYS
    }
    return ids, first_states


@pytest.mark.parametrize("key", KEYS)
async def test_the_first_state_written_at_add_already_carries_the_stored_price(
    hass: HomeAssistant, config_data, source_entities, frank, hass_storage, key
) -> None:
    """No add-time window: the first refresh precedes the platform forwarding.

    With a populated store covering the current quarter the very first state
    write of each price sensor is numeric, so a restored state would add nothing
    (#2664 AC-1).
    """
    ids, first_states = await _setup(hass, config_data, hass_storage)
    first = first_states[ids[key]]
    assert first.state not in ("unknown", "unavailable")
    assert float(first.state) > 0
    assert float(hass.states.get(ids[key]).state) > 0
