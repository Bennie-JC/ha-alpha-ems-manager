"""The price store always exists; realized days persist (synthetic prices)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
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


def _own_forecast_with(hass, days: list[date], complete: bool = True):
    c = _coord(hass, option_on=True)
    c.price_own_rejected = {}
    for d in days:
        c.price_store.put_day(_own_day(d, complete=complete or d == TODAY), NOW)
    with patch.object(c, "_all_in_forecast", side_effect=lambda f, tz: f):
        return c._own_price_forecast(TODAY, MARKET_TZ, NOW)


async def test_own_forecast_flags_missing_tomorrow(hass) -> None:
    f = _own_forecast_with(hass, [TODAY])
    assert f is not None and f.available
    assert f.tomorrow_available is False
    assert f.tomorrow_reason == coord_mod.PRICE_NEXT_DAY_NOT_PUBLISHED
    assert f.next_day_available is False
    assert f.next_day_reason == coord_mod.PRICE_NEXT_DAY_NOT_PUBLISHED


async def test_own_forecast_flags_incomplete_tomorrow(hass) -> None:
    f = _own_forecast_with(hass, [TODAY, TODAY + timedelta(days=1)], complete=False)
    assert f is not None and f.tomorrow_available is False
    assert f.tomorrow_reason == coord_mod.PRICE_NEXT_DAY_NOT_PUBLISHED
    assert f.next_day_available is False
    assert f.next_day_reason == coord_mod.PRICE_NEXT_DAY_NOT_PUBLISHED


async def test_own_forecast_with_tomorrow_complete_has_no_reason(hass) -> None:
    both = _own_forecast_with(hass, [TODAY, TODAY + timedelta(days=1)])
    only = _own_forecast_with(hass, [TODAY])
    assert both is not None and only is not None
    assert both.tomorrow_available is True and both.tomorrow_reason is None
    assert both.next_day_available is True and both.next_day_reason is None
    # Intervals and availability do not depend on tomorrow.
    assert both.intervals == only.intervals
    assert both.available == only.available


async def test_tomorrow_target_agrees_with_the_tomorrow_block(hass) -> None:
    """AC-1: the tomorrow forecast is priced, so the alias says so too."""
    c = _coord(hass, option_on=True)
    c.price_own_rejected = {}
    tomorrow = TODAY + timedelta(days=1)
    for d in (TODAY, tomorrow):
        c.price_store.put_day(_own_day(d), NOW)
    with patch.object(c, "_all_in_forecast", side_effect=lambda f, tz: f):
        today_f = c._own_price_forecast(TODAY, MARKET_TZ, NOW)
        tomorrow_f = c._own_price_forecast(tomorrow, MARKET_TZ, NOW)
    assert today_f is not None and tomorrow_f is not None
    assert tomorrow_f.available is True
    # Deprecated alias: "the day after today is priced" is the same for both.
    assert today_f.tomorrow_available is tomorrow_f.tomorrow_available is True
    # Per target day: tomorrow's own next day (the day after tomorrow) is not held.
    assert today_f.next_day_available is True
    assert tomorrow_f.next_day_available is False
    assert tomorrow_f.next_day_reason == coord_mod.PRICE_NEXT_DAY_NOT_PUBLISHED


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
        tasks: list[Any] = []

        def _bg(hass: Any, coro: Any, name: str, _t: list[Any] = tasks) -> None:
            _t.append(name)
            coro.close()

        c.entry = SimpleNamespace(entry_id="x", async_create_background_task=_bg)
        c.config = SimpleNamespace(
            own_price_source_enabled=option,
            price_retention_days=400,
            own_price_source_order=(),
            entsoe_token="",
            probe_hub="",
            probe_unit=1,
            probe_interval=900.0,
        )
        c.price_store = c.price_service = None
        loaded = []

        async def _load(self=None, _l=loaded):
            _l.append(1)

        seeded = MagicMock()
        c._seed_own_prices = seeded
        for name in ("store", "history", "runtime_store", "evidence_store"):
            setattr(
                c,
                name,
                SimpleNamespace(
                    async_load=_load, execution_revisions={}, get=lambda _key: None
                ),
            )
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
        # The backfill starts in the background with the option on or off.
        assert tasks == ["alpha_ems_price_backfill"]
        assert c.price_backfill is not None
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
    assert _price_source_report(coord) == {
        "enabled": False,
        "backfilled_days": 0,
        "backfill_last_run": None,
        "backfill_reason": None,
    }
    coord.price_backfill = SimpleNamespace(
        backfilled_days=2, last_run=NOW, reason="source_has_no_history"
    )
    report = _price_source_report(coord)
    assert report["backfill_reason"] == "source_has_no_history"
    assert report["backfilled_days"] == 2
    assert report["backfill_last_run"] == "2026-06-10T07:00:00+00:00"
    price_notice.sync_price_issue(coord, NOW)
    coord.ems_price_notice.update.assert_not_called()
    store.get_day.assert_not_called()


# --- through the real refresh (option off, real Home Assistant setup) ---------


async def _setup_option_off(hass, mock_config_entry):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.const import (
        CONF_OWN_PRICE_SOURCE_ENABLED,
    )

    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={CONF_OWN_PRICE_SOURCE_ENABLED: False},
        version=mock_config_entry.version,
        entry_id="always-store-entry",
    )
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def _external_forecasts(coord, price: float):
    """Real ``PriceForecast`` objects, built the way an external source would."""
    from homeassistant.util import dt as dt_util

    now = dt_util.now()
    tz = dt_util.get_default_time_zone()
    scratch = PriceStore(coord.hass, "scratch", 400)
    out = {}
    saved = coord.price_store, coord.price_service
    coord.price_service = object()  # only while the helper builds forecasts
    coord.price_store = scratch
    try:
        for d in (now.date(), now.date() + timedelta(days=1)):
            quarters = market_day_quarters(d)
            scratch.put_day(
                build_price_day(d, "scratch", dict.fromkeys(quarters, price), []), now
            )
            out[d] = coord._own_price_forecast(d, tz, now)
    finally:
        coord.price_store, coord.price_service = saved
    assert all(f is not None and f.available for f in out.values())
    return out


def _observable(coord):
    return (
        coord.price_forecasts,
        coord.priced_quarters(),
        coord.market_quarters(),
    )


async def test_refresh_persists_external_days_with_option_off(
    hass, mock_config_entry, source_entities
) -> None:
    coord = await _setup_option_off(hass, mock_config_entry)
    assert coord.price_service is None and coord.price_store is not None
    forecasts = _external_forecasts(coord, 0.1)
    with patch.object(coord, "_price_forecasts_safely", return_value=forecasts):
        await coord._async_update_data()
    for day in forecasts:
        stored = coord.price_store.get_day(day)
        assert stored is not None and stored.complete
        assert stored.source == "external"


async def test_refresh_option_off_equals_store_none(
    hass, mock_config_entry, source_entities
) -> None:
    """AC-5: a populated store changes nothing the option-off refresh produces."""
    from homeassistant.util import dt as dt_util

    coord = await _setup_option_off(hass, mock_config_entry)
    today = dt_util.now().date()
    forecasts = _external_forecasts(coord, 0.1)

    # Before the change: no store at all.
    coord.price_store = None
    with patch.object(coord, "_price_forecasts_safely", return_value=forecasts):
        await coord._async_update_data()
    before = _observable(coord)

    # After: a store that holds a complete own day with other prices.
    store = PriceStore(hass, "e-eq", 400)
    own = _own_day(today)
    store.put_day(own, NOW)
    coord.price_store = store
    coord.price_forecasts = {}
    with (
        patch.object(coord, "_price_forecasts_safely", return_value=forecasts),
        patch.object(
            AlphaEmsCoordinator, "_with_own_prices", side_effect=AssertionError
        ) as with_own,
    ):
        await coord._async_update_data()
    after = _observable(coord)

    assert not with_own.called
    assert after == before
    assert after[0] == forecasts
    # the own day was neither read into planning nor overwritten
    assert store.get_day(today) is own
