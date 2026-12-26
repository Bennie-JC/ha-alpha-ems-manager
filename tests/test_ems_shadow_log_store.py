"""ShadowLogStore: round trip, retention, size cap, protected loads, wiring."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import SHADOW_LOG_MAX_BYTES
from custom_components.alpha_ems_manager.ems.insight.shadow_log import build_row
from custom_components.alpha_ems_manager.ems_shadow_log_store import ShadowLogStore

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.shadow_log"
T0 = datetime(2030, 1, 1, 0, 0, tzinfo=UTC)


def _row(i: int, component: str = "boiler") -> dict[str, Any]:
    return build_row(
        T0 + timedelta(minutes=15 * i), component, 0.123456, 0.234567, 0.1234
    )


async def _store(hass: HomeAssistant, **kw: Any) -> ShadowLogStore:
    store = ShadowLogStore(hass, ENTRY, **kw)
    await store.async_load()
    return store


async def test_round_trip(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    store = await _store(hass)
    rows = [_row(i) for i in range(4)] + [build_row(T0, "ev", None, 0.1, 0.2)]
    for row in rows:
        assert store.put(row)
    await store.async_flush()
    assert KEY in hass_storage
    again = await _store(hass)
    assert sorted(again.rows, key=lambda r: (r["q"], r["c"])) == sorted(
        rows, key=lambda r: (r["q"], r["c"])
    )
    assert again.summary()["unknown"] == {"no_plan": 1}


async def test_same_quarter_and_component_is_replaced(hass: HomeAssistant) -> None:
    store = await _store(hass)
    store.put(build_row(T0, "boiler", None, None, None))
    store.put(build_row(T0, "boiler", 1.0, 1.0, 0.1))
    assert len(store.rows) == 1 and store.rows[0]["r"] is None


async def test_rows_older_than_14_days_are_dropped(hass: HomeAssistant) -> None:
    store = await _store(hass)
    store.put(_row(0))
    store.put(_row(96 * 14 + 1))
    assert [r["q"] for r in store.rows] == [_row(96 * 14 + 1)["q"]]
    assert store.retention_days_effective == 14.0


async def test_full_14_days_fit_the_cap(hass: HomeAssistant) -> None:
    store = await _store(hass)
    for i in range(14 * 96):
        for c in ("ev", "climate", "boiler"):
            store.put(_row(i, c))
    assert len(store.rows) == 4032
    assert len(json.dumps(store._data(), separators=(",", ":"))) <= SHADOW_LOG_MAX_BYTES
    assert store.retention_days_effective == 14


async def test_cap_drops_oldest_first_and_reports_it(hass: HomeAssistant) -> None:
    store = await _store(hass, max_bytes=20_000)
    for i in range(14 * 96):
        store.put(_row(i))
    rows = store.rows
    assert 0 < len(rows) < 14 * 96
    assert rows[-1]["q"] == _row(14 * 96 - 1)["q"]
    assert [r["q"] for r in rows] == sorted(r["q"] for r in rows)
    assert len(json.dumps(store._data(), separators=(",", ":"))) <= 20_000
    assert store.retention_days_effective < 14
    assert store.summary()["retention_days_effective"] < 14


async def test_corrupt_and_newer_documents_load_empty_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    for doc in (
        {"version": 1, "minor_version": 1, "key": KEY, "data": {"rows": "x"}},
        {"version": 9, "minor_version": 1, "key": KEY, "data": {"rows": []}},
    ):
        hass_storage[KEY] = dict(doc)
        store = await _store(hass)
        assert store.read_only and store.rows == []
        assert not store.put(_row(0))
        await store.async_flush()
        assert hass_storage[KEY] == doc


async def test_flushed_on_ha_stop_and_unload_and_removed_with_entry(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    entry_id = setup_integration.entry_id
    key = KEY.replace(ENTRY, entry_id)
    store = setup_integration.runtime_data.shadow_log_store
    assert isinstance(store, ShadowLogStore)
    store.put(_row(0))
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert len(hass_storage[key]["data"]["rows"]) == 1
    store.put(_row(1))
    assert await hass.config_entries.async_unload(entry_id)
    assert len(hass_storage[key]["data"]["rows"]) == 2
    await async_remove_entry(hass, setup_integration)
    assert key not in hass_storage


async def test_ev_q_rows_are_pruned_by_the_same_retention(
    hass: HomeAssistant,
) -> None:
    store = await _store(hass)
    store.put(_row(0, "ev_q"))
    store.put(_row(0, "boiler"))
    fresh = 96 * 14 + 1
    store.put(_row(fresh, "ev_q"))
    store.put(_row(fresh, "boiler"))
    assert sorted((r["c"], r["q"]) for r in store.rows) == sorted(
        (c, _row(fresh, c)["q"]) for c in ("ev_q", "boiler")
    )
    assert store.retention_days_effective == 14.0
