"""EV departure time entity: shows and writes the ``ev_departure_time`` option."""

from __future__ import annotations

from datetime import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import custom_components.alpha_ems_manager as integ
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


@pytest.mark.asyncio
async def test_write_reaches_the_real_listener_and_reloads_once():
    """AC-3: the option write goes through the real update listener."""
    ent = _entity({"a": 1})
    entry = ent.coordinator.entry
    entry.entry_id = "e1"
    entry.data = {}
    listener = integ._reload_unless_mode_only(dict(entry.options), {})
    pending: list = []

    def update(target, *, options):
        target.options = dict(options)
        pending.append(listener(SimpleNamespace(data={}), target))

    ent.coordinator.hass.config_entries.async_update_entry.side_effect = update
    with patch.object(integ, "async_reload_entry", new=AsyncMock()) as reload:
        await ent.async_set_value(time(6, 45))
        for task in pending:
            await task
    assert reload.await_count == 1
    assert entry.options[CONF_EV_DEPARTURE_TIME] == "06:45:00"


def test_entity_translations_exist_in_en_and_nl():
    import json
    from pathlib import Path

    base = Path(integ.__file__).parent / "translations"
    for lang in ("en", "nl"):
        entity = json.loads((base / f"{lang}.json").read_text())["entity"]
        assert entity["time"]["ev_departure_time"]["name"]
        assert "ev_target_soc" not in entity.get("number", {})
