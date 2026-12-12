"""EmsQuarterStore: month partitions, dirty tracking, retention, corrupt file."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util.dt import utcnow
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.alpha_ems_manager.ems_quarter_store import EmsQuarterStore
from custom_components.alpha_ems_manager.storage_layout import (
    canonical_bytes,
    convert_learning,
)

ENTRY = "entry1"
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _key(month: str) -> str:
    return f"alpha_ems_manager.{ENTRY}.q.{month}"


def _now() -> datetime:
    return NOW


def _store(hass: HomeAssistant, retention: int = 400) -> EmsQuarterStore:
    return EmsQuarterStore(hass, ENTRY, retention, now=_now)


def _record(i: int) -> dict[str, Any]:
    return {"m": [0.1 * i] * 96, "p": [0.0] * 96, "tz": "Europe/Amsterdam", "n": 96}


def _legacy(days: list[str]) -> dict[str, Any]:
    return {
        "days": {
            d: {"m": [0.1] * 96, "p": [0.2] * 96, "tz": "Europe/Amsterdam", "n": 96}
            for d in days
        },
        "sealed": {},
    }


async def test_round_trip_is_byte_identical_to_converter(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    converted = convert_learning(_legacy(["2026-05-30", "2026-06-01", "2026-06-02"]))
    store = _store(hass)
    await store.async_load()
    for doc in converted["s1"].values():
        for day, record in doc["days"].items():
            assert store.put_day(day, record)
    await store.async_flush()

    fresh = _store(hass)
    await fresh.async_load()
    for month, doc in converted["s1"].items():
        assert hass_storage[_key(month)]["version"] == 1
        assert canonical_bytes(fresh.get_month(month)) == canonical_bytes(doc)
        assert canonical_bytes(hass_storage[_key(month)]["data"]) == canonical_bytes(
            doc
        )


async def test_only_current_month_is_rewritten(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    store.put_day("2026-05-31", _record(1))
    store.put_day("2026-06-01", _record(2))
    await store.async_flush()
    may_before = json.dumps(hass_storage[_key("2026-05")], sort_keys=True)
    del hass_storage[_key("2026-05")]  # a rewrite would bring it back

    store.put_day("2026-06-02", _record(3))
    async_fire_time_changed(hass, utcnow() + timedelta(seconds=120))
    await hass.async_block_till_done()
    assert _key("2026-05") not in hass_storage
    assert set(hass_storage[_key("2026-06")]["data"]["days"]) == {
        "2026-06-01",
        "2026-06-02",
    }
    assert may_before  # the May partition had been written before


async def test_retention_prunes_old_days_default_400(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    old = (NOW.date() - timedelta(days=401)).isoformat()
    edge = (NOW.date() - timedelta(days=400)).isoformat()
    hass_storage[_key(old[:7])] = {
        "version": 1,
        "minor_version": 1,
        "key": _key(old[:7]),
        "data": {"days": {old: _record(1), edge: _record(2)}},
    }
    store = _store(hass)
    await store.async_load()
    assert old in store.days() and edge in store.days()
    assert store.put_day("2026-06-15", _record(3))
    assert store.days() == [edge, "2026-06-15"]
    assert not store.put_day(old, _record(9))
    await store.async_flush()
    assert set(hass_storage[_key(old[:7])]["data"]["days"]) == {edge}


async def test_retention_configurable_and_empty_partition_removed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[_key("2026-05")] = {
        "version": 1,
        "minor_version": 1,
        "key": _key("2026-05"),
        "data": {"days": {"2026-05-01": _record(1)}},
    }
    store = _store(hass, retention=30)
    await store.async_load()
    assert store.days() == ["2026-05-01"]
    await store.async_prune()
    assert store.days() == []
    assert _key("2026-05") not in hass_storage


async def test_corrupt_partition_is_empty_read_only_and_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    bad = {
        "version": 1,
        "minor_version": 1,
        "key": _key("2026-05"),
        "data": {"days": "garbage"},
    }
    hass_storage[_key("2026-05")] = bad
    snapshot = json.dumps(bad, sort_keys=True)
    store = _store(hass)
    await store.async_load()
    assert store.read_only
    assert store.read_only_months() == ["2026-05"]
    assert store.get_month("2026-05") == {"days": {}}
    assert not store.put_day("2026-05-20", _record(1))
    assert store.put_day("2026-06-01", _record(2))  # other months still work
    await store.async_flush()
    await store.async_prune()
    assert json.dumps(hass_storage[_key("2026-05")], sort_keys=True) == snapshot


async def test_day_in_wrong_month_marks_partition_corrupt(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[_key("2026-05")] = {
        "version": 1,
        "minor_version": 1,
        "key": _key("2026-05"),
        "data": {"days": {"2026-04-01": _record(1)}},
    }
    store = _store(hass)
    await store.async_load()
    assert store.read_only_months() == ["2026-05"]


async def test_remove_deletes_all_months(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    store.put_day("2026-05-31", _record(1))
    store.put_day("2026-06-01", _record(2))
    await store.async_flush()
    assert _key("2026-05") in hass_storage and _key("2026-06") in hass_storage
    await store.async_remove()
    assert not [k for k in hass_storage if ".q." in k]
    assert store.days() == []
