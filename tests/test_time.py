"""EV departure time entity: shows and writes the ``ev_departure_time`` option."""

from __future__ import annotations

from datetime import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_EV_DEPARTURE_TIME,
    DEFAULT_EV_DEPARTURE_TIME,
    PLATFORMS,
)
from custom_components.alpha_ems_manager.time import AlphaEmsEvDepartureTime


def _entity(options: dict) -> AlphaEmsEvDepartureTime:
    entry = SimpleNamespace(entry_id="e1", title="EMS", options=dict(options))
    hass = MagicMock()

    def update(target, *, options):
        target.options = dict(options)

    hass.config_entries.async_update_entry.side_effect = update
    ent = object.__new__(AlphaEmsEvDepartureTime)
    ent.coordinator = SimpleNamespace(entry=entry, hass=hass)
    return ent


def test_time_platform_registered():
    assert "time" in PLATFORMS


def test_shows_option_and_default():
    assert _entity({CONF_EV_DEPARTURE_TIME: "06:30:00"}).native_value == time(6, 30)
    assert _entity({}).native_value == time.fromisoformat(DEFAULT_EV_DEPARTURE_TIME)
    assert _entity({CONF_EV_DEPARTURE_TIME: "nope"}).native_value is None


@pytest.mark.asyncio
async def test_set_writes_option_once():
    ent = _entity({"other": 1})
    await ent.async_set_value(time(8, 15, 30, 999))
    update = ent.coordinator.hass.config_entries.async_update_entry
    assert update.call_count == 1
    assert ent.coordinator.entry.options == {
        "other": 1,
        CONF_EV_DEPARTURE_TIME: "08:15:30",
    }
    assert ent.native_value == time(8, 15, 30)
