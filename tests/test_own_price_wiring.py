"""Own price source wiring in the coordinator (invented prices, no network)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.const import DOMAIN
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
        self.fetched = datetime(2026, 6, 9, 20, 0, tzinfo=UTC)
        self.saves = 0
        self.read_only = True  # persistence of realized days has its own tests

    def fetched_at(self, day):
        return self.fetched if day in self._days else None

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
    c._price_refresh_debouncer = SimpleNamespace(
        async_call=AsyncMock(), async_shutdown=MagicMock()
    )
    c.price_leading_source = {}
    c.price_own_rejected = {}
    c.config = SimpleNamespace(supplier_id="")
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


def test_own_forecast_carries_the_store_fetch_time_into_the_guard() -> None:
    from custom_components.alpha_ems_manager.ems_runner import _source_updated_at

    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    own = c._with_own_prices({}, now, TODAY, MARKET_TZ)
    assert own[TODAY].provenance.source_updated_at == store.fetched
    assert _source_updated_at(own.values()) == store.fetched


def test_own_engine_leads_and_replaces_frank() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    own = c._with_own_prices({}, now, TODAY, MARKET_TZ)
    assert own[TODAY].available and own[TOMORROW].available
    frank = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert merged[TODAY].available and merged[TOMORROW].available
    assert c.price_leading_source == {TODAY: "own", TOMORROW: "own"}


def test_implausible_own_day_falls_back_to_frank() -> None:
    bad = _price_day(TODAY)
    spiked = build_price_day(
        TODAY,
        "nordpool",
        {
            q: (50.0 if i == 3 else 0.1)
            for i, q in enumerate(market_day_quarters(TODAY))
        },
        [],
    )
    assert spiked.complete and bad.complete
    store = _FakeStore(spiked, _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    frank_today = c._with_own_prices({}, now, TODAY, MARKET_TZ)[TOMORROW]
    frank = {TODAY: frank_today, TOMORROW: _frank_down(TOMORROW)}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert merged[TODAY] is frank_today
    assert c.price_leading_source[TODAY] == "frank"
    assert c.price_own_rejected == {TODAY: "out_of_bounds"}
    assert c.price_leading_source[TOMORROW] == "own"


def test_rejected_own_and_no_frank_reports_unavailable_without_raising() -> None:
    spiked = build_price_day(
        TODAY,
        "nordpool",
        dict.fromkeys(market_day_quarters(TODAY), 50.0),
        [],
    )
    store = _FakeStore(spiked)
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    frank = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert not merged[TODAY].available and not merged[TOMORROW].available
    assert c.price_leading_source == {TODAY: "unavailable", TOMORROW: "unavailable"}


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


def test_timer_arms_only_with_a_service() -> None:
    """Prove arming happens when on, then that nothing arms when off."""
    on = _coordinator(_FakeStore(), _FakeService(_FakeStore()))
    when = datetime(2026, 6, 10, 9, 0, tzinfo=UTC)
    with patch.object(coord_mod, "async_track_point_in_utc_time") as track:
        on._arm_own_price_timer(when)
    track.assert_called_once()
    assert on._own_price_unsub is track.return_value

    off = _coordinator()
    entry = MagicMock()
    off.entry = entry
    with patch.object(coord_mod, "async_track_point_in_utc_time") as track:
        off._cancel_own_price_timer()
        assert off._with_own_prices({}, when, TODAY, MARKET_TZ) == {}
    track.assert_not_called()
    assert off._own_price_unsub is None


def test_start_arms_timer_and_registers_unload_with_a_service() -> None:
    c = _coordinator(_FakeStore(), _FakeService(_FakeStore()))
    c.entry = MagicMock()
    with patch.object(coord_mod, "async_track_point_in_utc_time") as track:
        c._start_own_price_timer()
    track.assert_called_once()
    registered = [call.args[0] for call in c.entry.async_on_unload.call_args_list]
    assert registered == [
        c._cancel_own_price_timer,
        c._price_refresh_debouncer.async_shutdown,
    ]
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


def _evidence_coordinator(frank_entry_id):
    c = _coordinator()
    c.config = MagicMock(frank_entry_id=frank_entry_id)
    c.history = MagicMock()
    c.history.async_ensure_days = AsyncMock()
    c.history.add_price_snapshot = MagicMock(return_value=True)
    return c


@pytest.mark.asyncio
async def test_evidence_capture_runs_without_frank_entry() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    own = c._with_own_prices({}, now, TODAY, MARKET_TZ)
    c = _evidence_coordinator(None)
    await c._async_record_price_evidence(forecasts=own, now=now, tz=MARKET_TZ)
    assert c.history.add_price_snapshot.call_count == 2
    c.history.schedule_save.assert_called_once()


@pytest.mark.asyncio
async def test_no_frank_entry_skips_unavailable_days() -> None:
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    c = _evidence_coordinator(None)
    down = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    await c._async_record_price_evidence(forecasts=down, now=now, tz=MARKET_TZ)
    c.history.add_price_snapshot.assert_not_called()


@pytest.mark.asyncio
async def test_frank_entry_still_records_every_day() -> None:
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    c = _evidence_coordinator("entry-1")
    down = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    await c._async_record_price_evidence(forecasts=down, now=now, tz=MARKET_TZ)
    assert c.history.add_price_snapshot.call_count == 2


def test_price_forecasts_without_frank_reports_not_configured() -> None:
    c = _coordinator()
    c.config = SimpleNamespace(frank_entry_id=None, supplier_id="")
    c.hass = MagicMock()
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    out = c._price_forecasts(now=now, today=TODAY, tz=MARKET_TZ)
    assert not out[TODAY].available
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    c.price_store, c.price_service = store, _FakeService(store)
    merged = c._with_own_prices(out, now, TODAY, MARKET_TZ)
    assert merged[TODAY].available and merged[TOMORROW].available


@pytest.mark.asyncio
async def test_timer_raises_the_price_issue_when_all_sources_are_down() -> None:
    from custom_components.alpha_ems_manager.ems_runtime.price_notice import (
        PriceNotice,
    )

    store = _FakeStore()
    service = _FakeService(store)
    service.last_status = SimpleNamespace(all_sources_down=True)
    c = _coordinator(store, service)
    c.ems_price_notice = PriceNotice()
    now = datetime(2026, 6, 10, 16, 0, tzinfo=MARKET_TZ).astimezone(UTC)
    with (
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
        patch.object(coord_mod, "async_track_point_in_utc_time"),
        patch("custom_components.alpha_ems_manager.ems_runtime.price_notice.ir") as ir,
    ):
        await c._handle_own_price_timer(now)
    assert ir.async_create_issue.call_args.args[2] == "all_prices_unavailable"


async def _run_timer(c, now=None):
    now = now or datetime(2026, 6, 10, 15, 0, tzinfo=UTC)
    with (
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
        patch.object(coord_mod, "async_track_point_in_utc_time") as track,
        patch.object(coord_mod, "sync_price_issue") as notice,
    ):
        await c._handle_own_price_timer(now)
    return track, notice


def _new_day_case(add=True):
    store = _FakeStore(_price_day(TODAY))
    service = _FakeService(store, add=[_price_day(TOMORROW)] if add else [])
    c = _coordinator(store, service)
    c.price_forecasts = {TODAY: _frank_down(TODAY), TOMORROW: _frank_down(TOMORROW)}
    return c, store, service


@pytest.mark.asyncio
async def test_new_complete_day_requests_exactly_one_refresh() -> None:
    c, _store, _service = _new_day_case()
    track, notice = await _run_timer(c)
    c._price_refresh_debouncer.async_call.assert_awaited_once()
    # re-arm and price notice unchanged
    track.assert_called_once()
    notice.assert_called_once()


@pytest.mark.asyncio
async def test_no_new_complete_day_requests_no_refresh() -> None:
    c, _store, _service = _new_day_case(add=False)
    await _run_timer(c)
    c._price_refresh_debouncer.async_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_incomplete_new_day_requests_no_refresh() -> None:
    store = _FakeStore(_price_day(TODAY))
    service = _FakeService(store, add=[_price_day(TOMORROW, complete=False)])
    c = _coordinator(store, service)
    await _run_timer(c)
    c._price_refresh_debouncer.async_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_day_with_unchanged_merge_requests_no_refresh() -> None:
    c, _store, _service = _new_day_case()
    with patch.object(c, "_with_own_prices", return_value=c.price_forecasts):
        track, _notice = await _run_timer(c)
    c._price_refresh_debouncer.async_call.assert_not_awaited()
    track.assert_called_once()


@pytest.mark.asyncio
async def test_refresh_failure_requests_nothing_and_rearms() -> None:
    c, _store, service = _new_day_case()
    service.async_refresh = AsyncMock(side_effect=RuntimeError("boom"))
    track, notice = await _run_timer(c)
    c._price_refresh_debouncer.async_call.assert_not_awaited()
    track.assert_called_once()
    notice.assert_called_once()


@pytest.mark.asyncio
async def test_merge_failure_requests_nothing_and_rearms() -> None:
    c, _store, _service = _new_day_case()
    with patch.object(c, "_with_own_prices", side_effect=RuntimeError("boom")):
        track, _notice = await _run_timer(c)
    c._price_refresh_debouncer.async_call.assert_not_awaited()
    track.assert_called_once()


@pytest.mark.asyncio
async def test_two_timer_runs_collapse_in_the_coordinators_own_debouncer(
    hass,
) -> None:
    """The coordinator's own debouncer, fake clock: two runs, one update."""
    entry = MockConfigEntry(domain=DOMAIN, title="ems", data={}, options={})
    entry.add_to_hass(hass)
    real = AlphaEmsCoordinator(hass, entry)
    c, store, service = _new_day_case()
    c._price_refresh_debouncer = real._price_refresh_debouncer
    update = AsyncMock()
    start = dt_util.utcnow()
    with patch.object(AlphaEmsCoordinator, "_async_update_data", update):
        await _run_timer(c)
        store._days.pop(TOMORROW)
        c.price_forecasts = {
            TODAY: _frank_down(TODAY),
            TOMORROW: _frank_down(TOMORROW),
        }
        service.add = [_price_day(TOMORROW)]
        await _run_timer(c)
        await hass.async_block_till_done()
        assert update.await_count == 0
        async_fire_time_changed(hass, start + timedelta(seconds=30))
        await hass.async_block_till_done()
    assert update.await_count == 1


# --- persistence call sites and the hole-fill gate (through the real methods) --


def test_seed_hands_the_seeded_forecasts_to_persistence() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    with (
        patch.object(coord_mod.dt_util, "now", return_value=now),
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
        patch.object(c, "_persist_price_days") as persist,
    ):
        c._seed_own_prices()
    persist.assert_called_once()
    assert persist.call_args.args[0] == c.price_forecasts
    assert set(persist.call_args.args[0]) == {TODAY, TOMORROW}


@pytest.mark.asyncio
async def test_timer_hands_the_merged_forecasts_to_persistence() -> None:
    c, _store, _service = _new_day_case()
    with patch.object(c, "_persist_price_days") as persist:
        await _run_timer(c)
    persist.assert_called_once()
    assert persist.call_args.args[0] == c.price_forecasts
    assert persist.call_args.args[0][TOMORROW].available


def _hole_case(option_on: bool):
    store = _FakeStore(_price_day(TODAY))
    c = _coordinator(store, _FakeService(store) if option_on else None)
    c._price_index_resolver = lambda day, tz: (
        lambda at: int((at - market_day_quarters(day)[0]) / timedelta(minutes=15))
    )
    return c, store


def test_hole_fill_reads_the_store_only_with_the_option_on() -> None:
    with patch.object(
        coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
    ):
        on, _ = _hole_case(True)
        buy, sell = [None] * 96, [None] * 96
        on._fill_price_holes_from_store(TODAY, buy, sell)
        assert all(v is not None for v in buy)  # arming: the store does fill

        off, store = _hole_case(False)
        store.get_day = MagicMock(side_effect=AssertionError("store read"))
        buy, sell = [None] * 96, [None] * 96
        off._fill_price_holes_from_store(TODAY, buy, sell)
        assert buy == [None] * 96 and sell == [None] * 96
        store.get_day.assert_not_called()
