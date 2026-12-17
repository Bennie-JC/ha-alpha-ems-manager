"""Tests for the generic PriceWatch module (synthetic data only)."""

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.alpha_ems_manager import price_watch as pw
from custom_components.alpha_ems_manager.price_watch import PriceWatch, day_signature


def _day(vals, avail=True):
    return {
        "blocks": [{"start": i, "price": v} for i, v in enumerate(vals)],
        "available": avail,
    }


class _Adapter:
    def __init__(self, ids):
        self._ids = ids

    def watched_entity_ids(self):
        return list(self._ids)


def _make(days, adapter=None):
    on_change = AsyncMock()
    hass = MagicMock()
    watch = PriceWatch(hass, lambda: days, on_change, lambda: "t", adapter)
    return watch, on_change, hass


def test_signature_ignores_unrelated_and_float_noise():
    a = day_signature(_day([0.1, 0.2]))
    assert a == day_signature(_day([0.1 + 1e-12, 0.2]))
    assert a != day_signature(_day([0.1, 0.25]))
    assert a != day_signature(_day([0.1, 0.2], avail=False))


async def test_diagnostics_counters_and_json_before_and_after_events():
    import json
    from datetime import UTC, datetime

    days = {"d1": _day([0.1])}
    on_change = AsyncMock()
    watch = PriceWatch(
        MagicMock(),
        lambda: days,
        on_change,
        lambda: datetime(2027, 1, 1, tzinfo=UTC),
        _Adapter(["sensor.a"]),
    )
    before = watch.diagnostics()
    assert before["last_price_update_seen_at"] is None
    assert before["last_signature"] is None
    assert before["events_seen"] == before["events_ignored_identical"] == 0
    with patch.object(pw, "async_track_state_change_event"):
        watch.start()
    await watch.async_handle_event()
    days["d1"] = _day([0.5])
    await watch.async_handle_event()
    after = watch.diagnostics()
    assert after["watched_entities"] == ["sensor.a"]
    assert after["events_seen"] == 2
    assert after["events_ignored_identical"] == 1
    assert after["last_price_update_seen_at"].startswith("2027-01-01")
    assert after["last_signature"] != before["last_signature"]
    json.dumps(after)


async def test_identical_updates_ignored():
    days = {"d1": _day([0.1, 0.2])}
    watch, on_change, _ = _make(days)
    await watch.async_start()
    for _ in range(10):
        await watch.async_handle_event()  # only last_attempt would differ
    on_change.assert_not_awaited()
    assert watch.events_ignored_identical == 10
    assert watch.events_seen == 10
    assert watch.last_update_seen == "t"


async def test_new_day_and_changed_value_call_once_each():
    days = {"d1": _day([0.1])}
    watch, on_change, _ = _make(days)
    await watch.async_start()
    days["d2"] = _day([0.3])
    await watch.async_handle_event()
    assert on_change.await_count == 1
    await watch.async_handle_event()
    assert on_change.await_count == 1
    days["d2"] = _day([0.4])
    await watch.async_handle_event()
    assert on_change.await_count == 2


async def test_first_event_without_baseline_fires_for_new_day():
    watch, on_change, _ = _make({"d1": _day([0.1])})
    await watch.async_handle_event()
    assert on_change.await_count == 1


async def test_generic_and_frank_style_adapters_register_and_unsubscribe():
    for ids in (["sensor.synthetic_price"], ["sensor.frank_a", "sensor.frank_b"]):
        watch, _, _hass = _make({"d1": _day([0.1])}, _Adapter(ids))
        unsub = MagicMock()
        with patch.object(
            pw, "async_track_state_change_event", return_value=unsub
        ) as reg:
            result = await watch.async_start()
        reg.assert_called_once()
        assert reg.call_args.args[1] == ids
        assert result is unsub


async def test_no_entities_returns_noop_unsubscribe():
    watch, _, _ = _make({})
    assert (await watch.async_start())() is None


async def test_notify_store_changed_schedules_handling():
    watch, _, hass = _make({"d1": _day([0.1])})
    hass.async_create_task = MagicMock(side_effect=lambda c: c.close())
    watch.notify_store_changed()
    hass.async_create_task.assert_called_once()


def test_module_has_no_write_or_notification_calls():
    src = Path(pw.__file__).read_text()
    for token in (
        "async_save",
        "async_delay_save",
        "services.async_call",
        "persistent_notification",
    ):
        assert token not in src


def test_frank_adapter_watches_today_tomorrow_and_availability():
    from custom_components.alpha_ems_manager.frank_source import (
        FrankCapability,
        FrankPriceAdapter,
    )

    cap = FrankCapability(
        today_entity_id="sensor.a",
        tomorrow_entity_id="sensor.b",
        availability_entity_id="binary_sensor.c",
    )
    assert FrankPriceAdapter(cap).watched_entity_ids() == [
        "sensor.a",
        "sensor.b",
        "binary_sensor.c",
    ]
    assert FrankPriceAdapter(FrankCapability()).watched_entity_ids() == []


def test_store_listener_fires_on_new_or_changed_day_only_and_unsubscribes():
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.prices.quarters import (
        market_day_quarters,
    )
    from custom_components.alpha_ems_manager.ems.prices.types import build_price_day
    from custom_components.alpha_ems_manager.ems_price_store import PriceStore

    store = PriceStore(MagicMock(), "e")
    store.schedule_save = MagicMock()
    seen = []
    unsub = store.add_change_listener(lambda: seen.append(1))
    day = date(2026, 6, 11)

    def put(price):
        points = dict.fromkeys(market_day_quarters(day), price)
        return store.put_day(
            build_price_day(day, "nordpool", points, []),
            datetime(2026, 6, 10, tzinfo=UTC),
        )

    put(0.1)
    put(0.1)
    assert seen == [1]
    put(0.2)
    assert seen == [1, 1]
    unsub()
    put(0.3)
    assert seen == [1, 1]
    days = pw.read_store_days(store)
    assert list(days) == [day.isoformat()]
