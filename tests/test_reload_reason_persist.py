"""The unload reason survives in the restart-marker document (#3619)."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    LAST_RELOAD_REASON_DATA_KEY,
    RESTART_MARKER_STORAGE_KEY,
)
from custom_components.alpha_ems_manager.ems_restart_marker_store import (
    RestartMarkerStore,
    async_load_reload_reason,
    async_save_reload_reason,
)
from custom_components.alpha_ems_manager.reload_reason import build_record

from .test_init import START, setup_at

T0 = datetime(2027, 1, 5, 10, 0, 0, tzinfo=UTC)
ENTRY = "e1"
KEY = RESTART_MARKER_STORAGE_KEY.format(entry_id=ENTRY)


async def test_save_and_load_round_trip_and_ignore_an_unknown_reason(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    rec = build_record("ha_stop", T0)
    await async_save_reload_reason(hass, ENTRY, rec)
    assert await async_load_reload_reason(hass, ENTRY) == rec
    hass_storage[KEY]["data"]["reload_reason"]["reason"] = "crash"
    assert await async_load_reload_reason(hass, ENTRY) is None
    await async_save_reload_reason(hass, ENTRY, None)
    assert "reload_reason" not in hass_storage[KEY]["data"]


async def test_every_existing_save_carries_the_reason_forward(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    rec = build_record("entry_reload", T0)
    await async_save_reload_reason(hass, ENTRY, rec)
    # A fresh instance that never loaded the reason writes each document kind.
    for write in ("async_save_marker", "async_save_plan"):
        await getattr(RestartMarkerStore(hass, ENTRY), write)({"x": 1})
        assert hass_storage[KEY]["data"]["reload_reason"] == rec
        assert hass_storage[KEY]["data"]["x"] == 1
    await RestartMarkerStore(hass, ENTRY).async_save_recovery({"r": 1})
    assert hass_storage[KEY]["data"]["reload_reason"] == rec
    assert hass_storage[KEY]["data"]["recovery"] == {"r": 1}


async def test_reason_write_keeps_the_recovery_record(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    await RestartMarkerStore(hass, ENTRY).async_save_recovery({"r": 1})
    await async_save_reload_reason(hass, ENTRY, build_record("ha_stop", T0))
    assert hass_storage[KEY]["data"]["recovery"] == {"r": 1}


async def test_stop_event_persists_ha_stop_and_the_next_cold_boot_reports_it(
    hass: HomeAssistant, freezer, mock_config_entry: MockConfigEntry, hass_storage
) -> None:
    await setup_at(hass, freezer, mock_config_entry, START)
    first = mock_config_entry.runtime_data.last_reload_reason
    assert (first["reason"], first["start"]) == ("startup", "cold")
    key = RESTART_MARKER_STORAGE_KEY.format(entry_id=mock_config_entry.entry_id)

    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert hass_storage[key]["data"]["reload_reason"]["reason"] == "ha_stop"

    # A process restart loses the in-memory record; the persisted one remains
    # (the test's own unload is not a stop, so put the stop record back).
    stop_record = hass_storage[key]["data"]["reload_reason"]
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    hass.data.pop(LAST_RELOAD_REASON_DATA_KEY, None)
    await async_save_reload_reason(hass, mock_config_entry.entry_id, stop_record)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    second = mock_config_entry.runtime_data.last_reload_reason
    assert (second["reason"], second["start"]) == ("ha_stop", "cold")
    # Consumed once: the following cold boot is an unexplained startup again.
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    hass.data.pop(LAST_RELOAD_REASON_DATA_KEY, None)
    await async_save_reload_reason(hass, mock_config_entry.entry_id, None)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    third = mock_config_entry.runtime_data.last_reload_reason
    assert third["reason"] == "startup"


async def test_options_update_reload_is_warm_and_names_only_the_keys(
    hass: HomeAssistant, freezer, mock_config_entry: MockConfigEntry
) -> None:
    await setup_at(hass, freezer, mock_config_entry, START)
    options = dict(mock_config_entry.options)
    changed = next(k for k, v in options.items() if isinstance(v, bool))
    options[changed] = not options[changed]
    hass.config_entries.async_update_entry(mock_config_entry, options=options)
    await hass.async_block_till_done()
    rec = mock_config_entry.runtime_data.last_reload_reason
    assert rec["reason"] == "options_update"
    assert rec["start"] == "warm"
    assert rec["changed_keys"] == [changed]


async def test_diagnostics_carry_the_last_reload_reason_block(
    hass: HomeAssistant, freezer, mock_config_entry: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    await setup_at(hass, freezer, mock_config_entry, START)
    block = (await async_get_config_entry_diagnostics(hass, mock_config_entry))[
        "last_reload_reason"
    ]
    assert set(block) == {"reason", "changed_keys", "at", "start"}
    assert block["reason"] == "startup"


async def test_unload_keeps_the_reason_and_removal_deletes_the_marker_store(
    hass: HomeAssistant, freezer, mock_config_entry: MockConfigEntry, hass_storage
) -> None:
    from custom_components.alpha_ems_manager import async_remove_entry

    await setup_at(hass, freezer, mock_config_entry, START)
    key = RESTART_MARKER_STORAGE_KEY.format(entry_id=mock_config_entry.entry_id)

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    # An unload without removal persists the reason.
    assert "reload_reason" in hass_storage[key]["data"]

    await async_remove_entry(hass, mock_config_entry)
    await hass.async_block_till_done()
    assert key not in hass_storage
