"""Own price source wiring in the coordinator (invented prices, no network)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import build_price_day
from custom_components.alpha_ems_manager.price_forecast import (
    unavailable_price_forecast,
)

TODAY = date(2026, 6, 10)
TOMORROW = TODAY + timedelta(days=1)


def _price_day(day: date, complete: bool = True):
    quarters = market_day_quarters(day)
    use = quarters if complete else quarters[:10]
    return build_price_day(
        day, "nordpool", {q: 0.10 + 0.001 * i for i, q in enumerate(use)}, []
    )


class _FakeStore:
    def __init__(self, *days) -> None:
        self._days = {d.day: d for d in days}
        self.saves = 0

    def get_day(self, day):
        return self._days.get(day)

    def days(self):
        return sorted(self._days)

    def schedule_save(self):
        self.saves += 1


class _FakeService:
    def __init__(self, store, add=()) -> None:
        self.store, self.add, self.failures, self.calls = store, add, 0, 0

    async def async_refresh(self, now):
        self.calls += 1
        for day in self.add:
            self.store._days[day.day] = day


def _coordinator(store=None, service=None):
    c = object.__new__(AlphaEmsCoordinator)
    c.hass = MagicMock()
    c.price_store, c.price_service = store, service
    c.price_forecasts = {}
    c.price_history = {}
    c._day_prices = {}
    c._own_price_unsub = None
    return c


def _frank_down(day):
    return unavailable_price_forecast(
        tz_key="Europe/Amsterdam", reason="source_unavailable", target_day=day
    )


def test_seed_from_store_before_any_fetch() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    service = _FakeService(store)
    c = _coordinator(store, service)
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    with (
        patch.object(coord_mod.dt_util, "now", return_value=now),
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
    ):
        c._seed_own_prices()
    assert service.calls == 0
    assert c.price_forecasts[TODAY].available
    assert len(c.price_forecasts[TODAY].intervals) == 96
    assert c.price_history
    assert len(c._day_prices[TODAY]) == 96


def test_frank_stays_authoritative_and_own_fills_gaps() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    own = c._with_own_prices({}, now, TODAY, MARKET_TZ)
    assert own[TODAY].available and own[TOMORROW].available
    frank = {TODAY: own[TODAY], TOMORROW: _frank_down(TOMORROW)}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert merged[TODAY] is own[TODAY]
    assert merged[TOMORROW].available


def test_missing_or_incomplete_day_leaves_frank_in_charge() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW, complete=False))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    frank = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert merged[TODAY].available
    assert merged[TOMORROW] is frank[TOMORROW]


@pytest.mark.asyncio
async def test_refresh_updates_forecasts_saves_and_rearms() -> None:
    store = _FakeStore(_price_day(TODAY))
    service = _FakeService(store, add=[_price_day(TOMORROW)])
    c = _coordinator(store, service)
    c.price_forecasts = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    now = datetime(2026, 6, 10, 15, 0, tzinfo=UTC)
    with (
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
        patch.object(coord_mod, "async_track_point_in_utc_time") as track,
    ):
        await c._handle_own_price_timer(now)
    assert service.calls == 1 and store.saves == 1
    assert c.price_forecasts[TOMORROW].available
    assert c._day_prices[TOMORROW]
    # both days held: next attempt is the first attempt of tomorrow (market clock)
    when = track.call_args.args[2]
    assert when > now
    assert when.astimezone(MARKET_TZ).date() == TOMORROW


def test_start_arms_timer_and_registers_unload_with_a_service() -> None:
    c = _coordinator(_FakeStore(), _FakeService(_FakeStore()))
    c.entry = MagicMock()
    with patch.object(coord_mod, "async_track_point_in_utc_time") as track:
        c._start_own_price_timer()
    track.assert_called_once()
    c.entry.async_on_unload.assert_called_once_with(c._cancel_own_price_timer)
    assert c._own_price_unsub is track.return_value


def test_start_arms_nothing_when_the_option_is_off() -> None:
    c = _coordinator()
    c.entry = MagicMock()
    with patch.object(coord_mod, "async_track_point_in_utc_time") as track:
        c._start_own_price_timer()
    track.assert_not_called()
    c.entry.async_on_unload.assert_not_called()
    assert c._own_price_unsub is None


def test_async_start_calls_the_start_hook() -> None:
    import inspect

    assert "self._start_own_price_timer()" in inspect.getsource(
        AlphaEmsCoordinator.async_start
    )
