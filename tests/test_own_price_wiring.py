"""Own price source wiring in the coordinator (invented prices, no network)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.debounce import Debouncer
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
from custom_components.alpha_ems_manager.ems_price_store import PriceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from custom_components.alpha_ems_manager.frank_source import FrankCapability
from custom_components.alpha_ems_manager.price_forecast import (
    unavailable_price_forecast,
)
from custom_components.alpha_ems_manager.price_watch import (
    EntityPriceAdapter,
    PriceWatch,
    read_entity_days,
    read_store_days,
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

    async def async_refresh(self, now, *, recheck=False):
        self.calls += 1
        self.rechecks = getattr(self, "rechecks", 0) + int(recheck)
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
    c.price_capability = FrankCapability()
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


def _spiked_day(day: date):
    return build_price_day(
        day,
        "nordpool",
        {q: (50.0 if i == 3 else 0.1) for i, q in enumerate(market_day_quarters(day))},
        [],
    )


def _usable_supplier_forecast(c, day: date):
    """A usable (available) forecast standing in for a Frank result."""
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    donor_store = _FakeStore(_price_day(day))
    donor = _coordinator(donor_store, _FakeService(donor_store))
    forecast = donor._with_own_prices({}, now, day, MARKET_TZ)[day]
    assert forecast.available
    return forecast


def test_implausible_own_day_is_unavailable_not_frank() -> None:
    assert _spiked_day(TODAY).complete
    store = _FakeStore(_spiked_day(TODAY), _price_day(TOMORROW))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    frank_today = _usable_supplier_forecast(c, TODAY)
    frank = {TODAY: frank_today, TOMORROW: _frank_down(TOMORROW)}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert merged[TODAY] is not frank_today
    assert not merged[TODAY].available
    assert c.price_leading_source[TODAY] == "unavailable"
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


def test_missing_or_incomplete_day_is_unavailable_not_frank() -> None:
    store = _FakeStore(_price_day(TODAY), _price_day(TOMORROW, complete=False))
    c = _coordinator(store, _FakeService(store))
    now = datetime(2026, 6, 10, 9, 0, tzinfo=MARKET_TZ)
    frank_tomorrow = _usable_supplier_forecast(c, TOMORROW)
    frank = {TODAY: _frank_down(TODAY), TOMORROW: frank_tomorrow}
    merged = c._with_own_prices(frank, now, TODAY, MARKET_TZ)
    assert merged[TODAY].available
    assert merged[TOMORROW] is not frank_tomorrow
    assert not merged[TOMORROW].available
    assert c.price_leading_source == {TODAY: "own", TOMORROW: "unavailable"}
    # a missing day (not in the store at all) behaves the same
    c2_store = _FakeStore(_price_day(TODAY))
    c2 = _coordinator(c2_store, _FakeService(c2_store))
    frank2 = {TODAY: _frank_down(TODAY), TOMORROW: frank_tomorrow}
    merged2 = c2._with_own_prices(frank2, now, TODAY, MARKET_TZ)
    assert not merged2[TOMORROW].available
    assert "frank" not in c2.price_leading_source.values()


@pytest.mark.asyncio
async def test_timer_path_never_keeps_a_supplier_forecast() -> None:
    store = _FakeStore(_spiked_day(TODAY))
    service = _FakeService(store, add=[_price_day(TOMORROW)])
    c = _coordinator(store, service)
    frank_today = _usable_supplier_forecast(c, TODAY)
    c.price_forecasts = {TODAY: frank_today, TOMORROW: _frank_down(TOMORROW)}
    now = datetime(2026, 6, 10, 15, 0, tzinfo=UTC)
    with (
        patch.object(
            coord_mod.dt_util, "get_default_time_zone", return_value=MARKET_TZ
        ),
        patch.object(coord_mod, "async_track_point_in_utc_time"),
    ):
        await c._handle_own_price_timer(now)
    assert not c.price_forecasts[TODAY].available
    assert c.price_forecasts[TODAY] is not frank_today
    assert c.price_leading_source == {TODAY: "unavailable", TOMORROW: "own"}
    assert c.price_own_rejected == {TODAY: "out_of_bounds"}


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
    # both days held: poll again for corrections after the modest interval
    when = track.call_args.args[2]
    assert when == now + timedelta(minutes=30)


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
        assert not off._own_prices_active()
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


# --- PriceWatch wiring (price-source events) ---------------------------------


_CAP = FrankCapability(
    entry_selected=True,
    entry_found=True,
    country="NL",
    today_entity_id="sensor.t_today",
    tomorrow_entity_id="sensor.t_tomorrow",
    availability_entity_id="binary_sensor.t_published",
)


def _blocks(price: float) -> list[dict]:
    return [
        {"from": f"2026-06-11T{h:02d}:00:00+00:00", "market_price": price}
        for h in range(4)
    ]


class _Planned:
    """Records what each (debounced) refresh would plan with."""

    def __init__(self, c) -> None:
        self.c, self.calls = c, []

    async def refresh(self) -> None:
        self.calls.append(read_store_days(self.c.price_store))


def _wired(hass, store=None, service=None, frank=True):
    """Coordinator with a Frank entry configured (it must still never be watched)."""
    c = _coordinator(store, service)
    c.hass = hass
    c.entry = MagicMock()
    c.config = SimpleNamespace(supplier_id="", frank_entry_id="e1" if frank else None)
    planned = _Planned(c)
    c._price_refresh_debouncer = Debouncer(
        hass,
        coord_mod._LOGGER,
        cooldown=0.01,
        immediate=False,
        function=planned.refresh,
    )
    return c, planned


async def _settle(hass) -> None:
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()


def _publish_today(hass, price=0.2):
    hass.states.async_set("sensor.t_today", "0.2", {"prices": _blocks(price)})
    hass.states.async_set("sensor.t_tomorrow", "unavailable")
    hass.states.async_set("binary_sensor.t_published", "off")


@pytest.mark.asyncio
async def test_frank_entry_set_creates_exactly_one_own_store_watch(hass) -> None:
    from custom_components.alpha_ems_manager.diagnostics import _price_watch_block

    _publish_today(hass)
    store = PriceStore(hass, "entry_one")
    c, planned = _wired(hass, store, _FakeService(store))
    assert c.config.frank_entry_id == "e1"
    discover = MagicMock(return_value=_CAP)
    with patch.object(coord_mod, "discover_frank", discover):
        c._start_price_watch()
    discover.assert_not_called()
    assert len(c.price_watches) == 1
    assert len(c._price_watch_unsubs) == 1
    assert _price_watch_block(c)["watched_entities"] == []
    # No state listener on any Frank entity: their changes request nothing.
    hass.states.async_set("binary_sensor.t_published", "on")
    hass.states.async_set("sensor.t_tomorrow", "0.3", {"prices": _blocks(0.3)})
    hass.states.async_set("sensor.t_today", "0.9", {"prices": _blocks(0.9)})
    await _settle(hass)
    assert planned.calls == []
    assert c.price_watches[0].diagnostics()["events_seen"] == 0
    # A change in the own store still requests exactly one debounced refresh.
    store.put_day(_flat_day(TOMORROW, 0.1), datetime(2026, 6, 10, tzinfo=UTC))
    await _settle(hass)
    assert len(planned.calls) == 1
    c._stop_price_watch()


@pytest.mark.asyncio
async def test_ten_identical_store_puts_trigger_no_refresh(hass) -> None:
    store = PriceStore(hass, "entry_ten")
    now = datetime(2026, 6, 10, tzinfo=UTC)
    store.put_day(_flat_day(TOMORROW, 0.2), now)
    c, planned = _wired(hass, store, _FakeService(store))
    c._start_price_watch()
    for _ in range(10):
        store.put_day(_flat_day(TOMORROW, 0.2), now)
    await _settle(hass)
    assert planned.calls == []
    c._stop_price_watch()


@pytest.mark.asyncio
async def test_restart_with_tomorrow_present_plans_with_it_first(hass) -> None:
    store = PriceStore(hass, "entry_restart")
    store.put_day(_flat_day(TOMORROW, 0.3), datetime(2026, 6, 10, tzinfo=UTC))
    c, planned = _wired(hass, store, _FakeService(store))
    c._start_price_watch()
    # The very first refresh already sees tomorrow, and the primed watch does
    # not report the held day as news (no second refresh).
    await planned.refresh()
    assert TOMORROW.isoformat() in planned.calls[0]
    await _settle(hass)
    assert len(planned.calls) == 1
    c._stop_price_watch()


@pytest.mark.asyncio
async def test_generic_entity_new_day_triggers_one_refresh(hass) -> None:
    hass.states.async_set("sensor.supplier_prices", "1", {"prices": _blocks(0.1)})
    calls = []

    async def on_change() -> None:
        calls.append(1)

    ids = ["sensor.supplier_prices"]
    watch = PriceWatch(
        hass,
        partial(read_entity_days, hass, ids),
        on_change,
        dt_util.utcnow,
        EntityPriceAdapter(ids),
    )
    unsub = watch.start()
    hass.states.async_set("sensor.supplier_prices", "2", {"prices": _blocks(0.4)})
    await _settle(hass)
    assert calls == [1]
    unsub()
    hass.states.async_set("sensor.supplier_prices", "3", {"prices": _blocks(0.9)})
    await _settle(hass)
    assert calls == [1]


@pytest.mark.asyncio
async def test_own_store_new_day_and_correction_each_one_refresh(hass) -> None:
    store = PriceStore(hass, "entry_x")
    c, planned = _wired(hass, store, _FakeService(store), frank=False)
    c._start_price_watch()
    now = datetime(2026, 6, 10, 15, tzinfo=UTC)
    store.put_day(_flat_day(TOMORROW, 0.1), now)
    await _settle(hass)
    assert len(planned.calls) == 1
    store.put_day(_flat_day(TOMORROW, 0.1), now)  # identical re-fetch
    await _settle(hass)
    assert len(planned.calls) == 1
    store.put_day(_flat_day(TOMORROW, 0.15), now)  # correction
    await _settle(hass)
    assert len(planned.calls) == 2
    c._stop_price_watch()


def _flat_day(day: date, price: float):
    quarters = market_day_quarters(day)
    return build_price_day(day, "nordpool", dict.fromkeys(quarters, price), [])


@pytest.mark.asyncio
async def test_listeners_are_removed_on_stop_and_unload_registers_it(hass) -> None:
    store = PriceStore(hass, "entry_y")
    _publish_today(hass)
    c, planned = _wired(hass, store, _FakeService(store))
    c._start_price_watch()
    assert len(c._price_watch_unsubs) == 1
    c._stop_price_watch()
    assert c._price_watch_unsubs == []
    hass.states.async_set("binary_sensor.t_published", "on")
    hass.states.async_set("sensor.t_tomorrow", "0.3", {"prices": _blocks(0.3)})
    store.put_day(_flat_day(TOMORROW, 0.1), datetime(2026, 6, 10, tzinfo=UTC))
    await _settle(hass)
    assert planned.calls == []
    import inspect

    src = inspect.getsource(AlphaEmsCoordinator.async_start)
    assert "self._start_price_watch()" in src
    assert "self.entry.async_on_unload(self._stop_price_watch)" in src


@pytest.mark.asyncio
async def test_start_price_watch_fills_the_list_the_diagnostics_aggregate(
    hass,
) -> None:
    import json

    from custom_components.alpha_ems_manager.diagnostics import _price_watch_block

    store = PriceStore(hass, "entry_w")
    _publish_today(hass)
    c, _planned = _wired(hass, store, _FakeService(store))
    assert _price_watch_block(c) == {
        "last_price_update_seen_at": None,
        "last_signature": None,
        "watched_entities": [],
        "events_seen": 0,
        "events_ignored_identical": 0,
    }
    c._start_price_watch()
    assert len(c.price_watches) == 1
    # One real change on the own store (an identical re-fetch fires no event).
    store.put_day(_flat_day(TOMORROW, 0.1), datetime(2026, 6, 10, tzinfo=UTC))
    await _settle(hass)
    store.put_day(_flat_day(TOMORROW, 0.1), datetime(2026, 6, 10, tzinfo=UTC))
    await _settle(hass)
    # A Frank state change is not seen by the watch.
    hass.states.async_set("sensor.t_today", "9", {"prices": _blocks(0.2)})
    await _settle(hass)
    block = _price_watch_block(c)
    assert block["events_seen"] == 1
    assert block["events_ignored_identical"] == 0
    assert block["watched_entities"] == []
    assert block["last_price_update_seen_at"] is not None
    assert block["last_signature"].count(":") == 0  # one digest, one watch
    json.dumps(block)
    c._stop_price_watch()


def test_price_watch_block_aggregates_two_watches() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _price_watch_block

    def watch(ids, at, sig, seen, ignored):
        return SimpleNamespace(
            diagnostics=lambda: {
                "last_price_update_seen_at": at,
                "last_signature": sig,
                "watched_entities": ids,
                "events_seen": seen,
                "events_ignored_identical": ignored,
            }
        )

    c = SimpleNamespace(
        price_watches=[
            watch(["sensor.a"], "2027-01-01T10:00:00+00:00", "aaa", 3, 1),
            watch(["sensor.b"], "2027-01-01T11:00:00+00:00", "bbb", 2, 2),
        ]
    )
    assert _price_watch_block(c) == {
        "last_price_update_seen_at": "2027-01-01T11:00:00+00:00",
        "last_signature": "aaa:bbb",
        "watched_entities": ["sensor.a", "sensor.b"],
        "events_seen": 5,
        "events_ignored_identical": 3,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("reserve", ["off", "on_not_raised", "on_raised"])
async def test_price_event_leaves_floor_and_season_dwell_alone(hass, reserve) -> None:
    store = PriceStore(hass, "entry_floor")
    c, planned = _wired(hass, store, _FakeService(store))
    decision = (
        None
        if reserve == "off"
        else SimpleNamespace(
            enabled=True, current_season="raised" if reserve == "on_raised" else "base"
        )
    )
    c.emergency_reserve = decision
    runner = ShadowRunner()
    runner._solved_season = "base"
    dwell_start = datetime(2026, 6, 10, 12, tzinfo=UTC)
    runner._season_replan_at = dwell_start
    coordinator = SimpleNamespace(emergency_reserve=decision)
    season = ShadowRunner._current_season(coordinator)
    inside_dwell = dwell_start + timedelta(minutes=5)
    before = runner._season_events(season, inside_dwell)
    c._start_price_watch()
    store.put_day(_flat_day(TOMORROW, 0.3), datetime(2026, 6, 10, tzinfo=UTC))
    await _settle(hass)
    assert len(planned.calls) == 1  # the price event did refresh
    # The event neither moved the dwell clock nor the reserve decision, and a
    # raised season inside the dwell still does not replan.
    assert runner._season_replan_at == dwell_start
    assert c.emergency_reserve is decision
    assert runner._season_events(season, inside_dwell) == before == ()
    c._stop_price_watch()


@pytest.mark.asyncio
async def test_timer_rechecks_for_corrections_only_when_both_days_are_held() -> None:
    both = _FakeStore(_price_day(TODAY), _price_day(TOMORROW))
    service = _FakeService(both)
    c = _coordinator(both, service)
    c.price_forecasts = {}
    await _run_timer(c)
    assert service.rechecks == 1
    # A missing tomorrow is a normal fetch, not a correction poll.
    partial_store = _FakeStore(_price_day(TODAY))
    service = _FakeService(partial_store)
    c = _coordinator(partial_store, service)
    c.price_forecasts = {}
    await _run_timer(c)
    assert getattr(service, "rechecks", 0) == 0
