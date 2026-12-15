"""PriceService with the real parsers and real fixtures: a primary outage still
leaves a complete 96-quarter day from the fallback, in both directions."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager import ems_price_service as svc
from custom_components.alpha_ems_manager.const import (
    PRICE_SOURCE_ENERGYCHARTS,
    PRICE_SOURCE_NORDPOOL,
)
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems_price_client import FetchResult

FIXTURES = Path(__file__).parent / "ems" / "prices" / "fixtures"
NORDPOOL_TEXT = (FIXTURES / "nordpool_real_96.json").read_text(encoding="utf-8")
ENERGYCHARTS_TEXT = (FIXTURES / "energycharts_real_1day_96.json").read_text(
    encoding="utf-8"
)
_NORDPOOL = json.loads(NORDPOOL_TEXT)
_ENERGYCHARTS = json.loads(ENERGYCHARTS_TEXT)

TODAY = date.fromisoformat(_NORDPOOL["deliveryDateCET"])
NOW = datetime(TODAY.year, TODAY.month, TODAY.day, 13, 0, tzinfo=MARKET_TZ)

# Raw EUR/MWh values in quarter order, from the documents themselves.
NORDPOOL_RAW = [e["entryPerArea"]["NL"] for e in _NORDPOOL["multiAreaEntries"]]
ENERGYCHARTS_RAW = list(_ENERGYCHARTS["price"])

OK_NORDPOOL = FetchResult(ok=True, status=200, body=NORDPOOL_TEXT)
OK_ENERGYCHARTS = FetchResult(ok=True, status=200, body=ENERGYCHARTS_TEXT)
DOWN = FetchResult(ok=False, status=503, error="http_503")
EMPTY_204 = FetchResult(ok=True, status=204, body="")


class RealClient:
    def __init__(self, routes: dict[str, FetchResult]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    async def fetch(self, url, *, params=None, headers=None) -> FetchResult:
        self.calls.append(url)
        for key, result in self.routes.items():
            if key in url:
                return result
        return FetchResult(ok=False, error="no_route")


class FakeStore:
    def __init__(self) -> None:
        self.days: dict[date, tuple] = {}

    def missing_days(self, window):
        return [d for d in window if d not in self.days]

    def put_day(self, day, fetched_at) -> bool:
        if not day.complete:
            return False
        self.days[day.day] = (day, fetched_at)
        return True


def test_fixtures_share_today() -> None:
    first = datetime.fromtimestamp(_ENERGYCHARTS["unix_seconds"][0], MARKET_TZ)
    assert first.date() == TODAY
    assert len(NORDPOOL_RAW) == len(ENERGYCHARTS_RAW) == 96


def test_real_parsers_are_not_patched() -> None:
    assert svc.parse_nordpool.__module__.endswith("ems.prices.parse_nordpool")
    assert svc.parse_energycharts.__module__.endswith("ems.prices.parse_energycharts")


def _assert_stored(store: FakeStore, source: str, raw: list[float]) -> None:
    day, fetched_at = store.days[TODAY]
    assert day.complete
    assert day.source == source
    assert fetched_at == NOW
    assert [q for q, _ in day.prices] == list(market_day_quarters(TODAY))
    assert len(day.prices) == 96
    assert [p for _, p in day.prices] == pytest.approx([v / 1000 for v in raw])


async def test_nordpool_503_falls_back_to_energycharts() -> None:
    store = FakeStore()
    client = RealClient({"nordpool": DOWN, "energy-charts": OK_ENERGYCHARTS})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(NOW)
    _assert_stored(store, PRICE_SOURCE_ENERGYCHARTS, ENERGYCHARTS_RAW)
    assert service.active_source == PRICE_SOURCE_ENERGYCHARTS
    assert not status.all_sources_down
    assert [e.kind for e in service.fallback_history] == ["fallback"]
    health = {h.source: h for h in service.source_health}
    # Tomorrow is also tried (and unpublished), so the streak may exceed one.
    assert health[PRICE_SOURCE_NORDPOOL].consecutive_failures >= 1
    assert health[PRICE_SOURCE_NORDPOOL].last_failure == NOW
    assert health[PRICE_SOURCE_ENERGYCHARTS].last_success == NOW


async def test_nordpool_204_falls_back_without_recording_a_failure() -> None:
    store = FakeStore()
    client = RealClient({"nordpool": EMPTY_204, "energy-charts": OK_ENERGYCHARTS})
    service = svc.PriceService(store, client)
    await service.async_refresh(NOW)
    _assert_stored(store, PRICE_SOURCE_ENERGYCHARTS, ENERGYCHARTS_RAW)
    health = {h.source: h for h in service.source_health}
    assert health[PRICE_SOURCE_NORDPOOL].consecutive_failures == 0
    assert health[PRICE_SOURCE_NORDPOOL].last_failure is None
    assert health[PRICE_SOURCE_ENERGYCHARTS].last_success == NOW


async def test_reverse_order_energycharts_503_falls_back_to_nordpool() -> None:
    store = FakeStore()
    client = RealClient({"nordpool": OK_NORDPOOL, "energy-charts": DOWN})
    service = svc.PriceService(
        store,
        client,
        source_order=(PRICE_SOURCE_ENERGYCHARTS, PRICE_SOURCE_NORDPOOL),
    )
    await service.async_refresh(NOW)
    _assert_stored(store, PRICE_SOURCE_NORDPOOL, NORDPOOL_RAW)
    assert service.active_source == PRICE_SOURCE_NORDPOOL
    assert [e.kind for e in service.fallback_history] == ["fallback"]
    health = {h.source: h for h in service.source_health}
    assert health[PRICE_SOURCE_ENERGYCHARTS].consecutive_failures >= 1
    assert health[PRICE_SOURCE_NORDPOOL].last_success == NOW


async def test_both_503_stores_nothing_and_flags_all_down() -> None:
    store = FakeStore()
    client = RealClient({"nordpool": DOWN, "energy-charts": DOWN})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(NOW)
    assert status.all_sources_down
    assert TODAY not in store.days
    assert [e.kind for e in service.fallback_history] == ["all_down"]
