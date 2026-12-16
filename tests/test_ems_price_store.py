"""PriceStore: round trip, retention, completeness rule and corrupt file."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems_price_store import PriceStore

ENTRY_ID = "entry1"
KEY = f"alpha_ems_manager.{ENTRY_ID}.prices"
TODAY = date(2026, 6, 15)
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
FETCHED = datetime(2026, 6, 14, 13, 5, tzinfo=UTC)


def _now() -> datetime:
    return NOW


def _day(d: date, complete: bool = True, source: str = "test") -> PriceDay:
    quarters = market_day_quarters(d)
    if not complete:
        quarters = quarters[:10]
    prices = tuple((q, 0.1 + i / 1000) for i, q in enumerate(quarters))
    return PriceDay(
        day=d,
        source=source,
        prices=prices,
        complete=complete,
        reason=None if complete else "missing quarters",
    )


def _store(hass: HomeAssistant, retention: int = 400) -> PriceStore:
    return PriceStore(hass, ENTRY_ID, retention, now=_now)


async def test_round_trip_after_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    days = [_day(TODAY), _day(TODAY + timedelta(days=1), complete=False)]
    for d in days:
        store.put_day(d, FETCHED)
    await store.async_flush()
    assert hass_storage[KEY]["version"] == 1

    fresh = _store(hass)
    await fresh.async_load()
    assert fresh.days() == [d.day for d in days]
    for d in days:
        assert fresh.get_day(d.day) == d
        assert fresh.fetched_at(d.day) == FETCHED
    assert not fresh.read_only


async def test_missing_days_counts_incomplete(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    tomorrow = TODAY + timedelta(days=1)
    store.put_day(_day(TODAY), FETCHED)
    store.put_day(_day(tomorrow, complete=False), FETCHED)
    after = TODAY + timedelta(days=2)
    assert store.missing_days([TODAY, tomorrow, after]) == [tomorrow, after]


async def test_incomplete_never_overwrites_complete(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    good = _day(TODAY)
    assert store.put_day(good, FETCHED)
    assert not store.put_day(_day(TODAY, complete=False, source="other"), NOW)
    assert store.get_day(TODAY) == good
    assert store.fetched_at(TODAY) == FETCHED


async def test_complete_replaces_incomplete_and_complete_replaces_complete(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    await store.async_load()
    store.put_day(_day(TODAY, complete=False), FETCHED)
    full = _day(TODAY)
    assert store.put_day(full, FETCHED)
    assert store.get_day(TODAY) == full
    newer = _day(TODAY, source="newer")
    assert store.put_day(newer, NOW)
    assert store.get_day(TODAY) == newer


async def test_retention_prunes_old_days(hass: HomeAssistant) -> None:
    store = _store(hass, retention=30)
    await store.async_load()
    old = TODAY - timedelta(days=31)
    edge = TODAY - timedelta(days=30)
    store.put_day(_day(old), FETCHED)
    store.put_day(_day(edge), FETCHED)
    store.put_day(_day(TODAY), FETCHED)
    assert store.days() == [edge, TODAY]


async def test_retention_zero_keeps_everything(hass: HomeAssistant) -> None:
    store = _store(hass, retention=0)
    await store.async_load()
    ancient = TODAY - timedelta(days=3000)
    store.put_day(_day(ancient), FETCHED)
    store.put_day(_day(TODAY), FETCHED)
    assert store.days() == [ancient, TODAY]


async def test_last_14_days_are_never_pruned(hass: HomeAssistant) -> None:
    store = _store(hass, retention=3)
    await store.async_load()
    recent = TODAY - timedelta(days=14)
    older = TODAY - timedelta(days=15)
    store.put_day(_day(older), FETCHED)
    store.put_day(_day(recent), FETCHED)
    store.put_day(_day(TODAY), FETCHED)
    assert store.days() == [recent, TODAY]


async def test_corrupt_file_starts_empty_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-06-15": {"source": "x"}}},
    }
    before = json.dumps(hass_storage[KEY], sort_keys=True)
    store = _store(hass)
    await store.async_load()
    assert store.read_only
    assert store.days() == []
    store.put_day(_day(TODAY), FETCHED)
    await store.async_flush()
    assert json.dumps(hass_storage[KEY], sort_keys=True) == before


async def test_newer_version_starts_empty_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {"version": 99, "key": KEY, "data": {"days": {}}}
    store = _store(hass)
    await store.async_load()
    assert store.read_only
    await store.async_flush()
    assert hass_storage[KEY]["version"] == 99


async def test_remove_deletes_file(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    store.put_day(_day(TODAY), FETCHED)
    await store.async_flush()
    assert KEY in hass_storage
    await store.async_remove()
    assert KEY not in hass_storage
    assert store.days() == []


async def test_resolution_round_trips_and_old_documents_read_as_quarter(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    await store.async_load()
    hourly = PriceDay(
        TODAY,
        "backfill_recorder",
        _day(TODAY).prices,
        True,
        resolution="hour",
    )
    store.put_day(hourly, FETCHED)
    store.put_day(_day(TODAY + timedelta(days=1)), FETCHED)
    await store.async_flush()
    doc = hass_storage[KEY]["data"]["days"]
    assert doc[TODAY.isoformat()]["resolution"] == "hour"
    for entry in doc.values():
        if entry["resolution"] == "quarter":
            del entry["resolution"]  # an old document has no such field
    fresh = _store(hass)
    await fresh.async_load()
    assert not fresh.read_only
    assert fresh.get_day(TODAY).resolution == "hour"
    assert fresh.get_day(TODAY + timedelta(days=1)).resolution == "quarter"
