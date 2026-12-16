"""The price store always exists; realized days persist (synthetic prices)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import build_price_day
from custom_components.alpha_ems_manager.ems_price_store import PriceStore
from custom_components.alpha_ems_manager.price_forecast import PriceInterval

TODAY = date(2026, 6, 10)
NOW = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)


def _own_day(day: date, complete: bool = True):
    quarters = market_day_quarters(day)
    use = quarters if complete else quarters[:10]
    return build_price_day(day, "nordpool", dict.fromkeys(use, 0.2), [])


def _forecast(day: date, count: int = 96, price: float = 0.1):
    intervals = [
        PriceInterval(
            index=i,
            start_utc=q,
            end_utc=q + timedelta(minutes=15),
            source_resolution_minutes=15,
            source_day=day,
            market_price_eur_kwh=price,
        )
        for i, q in enumerate(market_day_quarters(day)[:count])
    ]
    return SimpleNamespace(intervals=intervals)


def _coord(hass, option_on: bool, retention: int = 400):
    c = object.__new__(AlphaEmsCoordinator)
    c.price_store = PriceStore(hass, "e1", retention, now=lambda: NOW)
    c.price_service = object() if option_on else None
    return c


async def test_realized_day_persists_across_reload(hass) -> None:
    c = _coord(hass, option_on=False)
    c._persist_price_days({TODAY: _forecast(TODAY)}, NOW)
    day = c.price_store.get_day(TODAY)
    assert day is not None and day.complete and day.source == "external"
    await c.price_store.async_flush()
    again = PriceStore(hass, "e1", 400, now=lambda: NOW)
    await again.async_load()
    assert again.days() == [TODAY]
    assert len(again.get_day(TODAY).prices) == 96


async def test_complete_own_day_never_replaced_and_unchanged_not_saved(hass) -> None:
    c = _coord(hass, option_on=True)
    c.price_store.put_day(_own_day(TODAY), NOW)
    with patch.object(c.price_store, "schedule_save") as save:
        c._persist_price_days({TODAY: _forecast(TODAY, price=0.9)}, NOW)
    assert save.call_count == 0
    assert c.price_store.get_day(TODAY).source == "nordpool"
    assert c.price_store.get_day(TODAY).prices[0][1] == 0.2


async def test_unchanged_partial_day_saves_once(hass) -> None:
    c = _coord(hass, option_on=False)
    with patch.object(c.price_store, "schedule_save") as save:
        c._persist_price_days({TODAY: _forecast(TODAY, 20)}, NOW)
        c._persist_price_days({TODAY: _forecast(TODAY, 20)}, NOW)
        c._persist_price_days({TODAY: _forecast(TODAY, 10)}, NOW)
    assert save.call_count == 1
    assert not c.price_store.get_day(TODAY).complete


async def test_retention_400_days_keeps_window_and_prunes_older(hass) -> None:
    c = _coord(hass, option_on=False)
    for age in (0, 1, 100, 399, 400, 401, 500):
        day = TODAY - timedelta(days=age)
        c.price_store.put_day(_own_day(day), NOW)
    c.price_store.put_day(_own_day(TODAY), NOW)
    kept = c.price_store.days()
    assert TODAY - timedelta(days=399) in kept
    assert TODAY - timedelta(days=500) not in kept
    short = _coord(hass, option_on=False, retention=30)
    for age in (0, 29, 31, 60):
        short.price_store.put_day(_own_day(TODAY - timedelta(days=age)), NOW)
    short.price_store.put_day(_own_day(TODAY), NOW)
    assert TODAY - timedelta(days=60) not in short.price_store.days()


def test_option_off_never_reads_stored_days() -> None:
    c = object.__new__(AlphaEmsCoordinator)
    store = MagicMock()
    store.days.return_value = [TODAY]
    c.price_store, c.price_service = store, None
    c.price_own_rejected = {}
    assert c.market_quarters() == []
    assert c.priced_quarters() == []
    assert c._own_price_forecast(TODAY, MARKET_TZ, NOW) is None
    store.get_day.assert_not_called()
    store.fetched_at.assert_not_called()


def test_fill_from_store_is_gated_on_option() -> None:
    c = object.__new__(AlphaEmsCoordinator)
    store = MagicMock()
    c.price_store, c.price_service = store, None
    assert not c._own_prices_active()
    c.price_service = object()
    assert c._own_prices_active()


def test_prepare_always_creates_store() -> None:
    import asyncio

    for option in (True, False):
        c = object.__new__(AlphaEmsCoordinator)
        c.hass = MagicMock()
        c.entry = SimpleNamespace(entry_id="x")
        c.config = SimpleNamespace(
            own_price_source_enabled=option,
            price_retention_days=400,
            own_price_source_order=(),
            entsoe_token="",
        )
        c.price_store = c.price_service = None
        loaded = []

        async def _load(self=None, _l=loaded):
            _l.append(1)

        seeded = MagicMock()
        c._seed_own_prices = seeded
        for name in ("store", "history", "runtime_store"):
            setattr(c, name, SimpleNamespace(async_load=_load, execution_revisions={}))
        c._restore_floor_hold = MagicMock()
        c._restore_diagnostics_counters = MagicMock()
        with (
            patch.object(coord_mod, "PriceStore") as ps,
            patch.object(coord_mod, "PriceService") as svc,
            patch.object(coord_mod, "PriceHttpClient") as http,
            patch.object(coord_mod, "async_get_clientsession"),
            patch.object(coord_mod, "error_trend"),
        ):
            ps.return_value.async_load = _load
            asyncio.run(c.async_prepare())
        assert c.price_store is ps.return_value
        assert (c.price_service is not None) is option
        assert svc.called is option and http.called is option
        assert seeded.called is option


def test_diagnostics_and_notice_ignore_a_populated_store_with_option_off() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _price_source_report
    from custom_components.alpha_ems_manager.ems_runtime import price_notice

    store = MagicMock()
    coord = SimpleNamespace(
        price_store=store,
        price_service=None,
        ems_price_notice=MagicMock(),
        hass=MagicMock(),
    )
    assert _price_source_report(coord) == {"enabled": False}
    price_notice.sync_price_issue(coord, NOW.astimezone(UTC))
    coord.ems_price_notice.update.assert_not_called()
    store.get_day.assert_not_called()
