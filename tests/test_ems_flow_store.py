"""NetReturnStore and the NetReturnAccumulator restore across a restart."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.ems_flow_store import (
    NET_RETURN_STORAGE_KEY,
    NET_RETURN_STORAGE_VERSION,
    NetReturnStore,
)
from custom_components.alpha_ems_manager.ems_runner import NetReturnAccumulator

AMS = ZoneInfo("Europe/Amsterdam")
ENTRY_ID = "entry1"
KEY = NET_RETURN_STORAGE_KEY.format(entry_id=ENTRY_ID)
PRICE = (0.30, 0.10)


def _flows(load_w: float = 1000.0) -> SimpleNamespace:
    return SimpleNamespace(
        house_load_w=load_w,
        pv_w=0.0,
        grid_import_w=load_w - 400.0,
        grid_export_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=400.0,
    )


def _run(acc: NetReturnAccumulator, start: datetime, steps: int):
    totals = (None, None)
    for i in range(steps):
        now = start + timedelta(minutes=5 * i)
        totals = acc.add(now, _flows(), 5.0 - 0.01 * i, PRICE, AMS, 0.0)
    return totals, start + timedelta(minutes=5 * steps)


def test_restart_continues_day_and_month_totals() -> None:
    start = datetime(2027, 3, 10, 9, 0, tzinfo=AMS)
    acc = NetReturnAccumulator()
    _run(acc, start, 6)
    next_now = start + timedelta(minutes=30)
    doc = json.loads(json.dumps(acc.to_dict(next_now, AMS)))

    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, next_now, AMS) is True
    expected = acc.add(next_now, _flows(), 4.9, PRICE, AMS, 0.0)
    got = fresh.add(next_now, _flows(), 4.9, PRICE, AMS, 0.0)
    assert got == expected
    assert got[0] is not None and got[0] != 0.0


def test_restart_without_restore_loses_the_totals() -> None:
    start = datetime(2027, 3, 10, 9, 0, tzinfo=AMS)
    acc = NetReturnAccumulator()
    _run(acc, start, 6)
    now = start + timedelta(minutes=30)
    saved = acc.add(now, _flows(), 4.9, PRICE, AMS, 0.0)
    empty = NetReturnAccumulator().add(now, _flows(), 4.9, PRICE, AMS, 0.0)
    assert empty != saved


def test_previous_month_document_is_discarded() -> None:
    start = datetime(2027, 2, 27, 12, 0, tzinfo=AMS)
    acc = NetReturnAccumulator()
    _run(acc, start, 6)
    doc = acc.to_dict(start + timedelta(minutes=30), AMS)
    now = datetime(2027, 3, 1, 0, 5, tzinfo=AMS)
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, now, AMS) is False
    # #5011 (#5003): the earlier month's streams are kept at restore so the first
    # ``add`` can seal the unsealed last day; the document is still not restored.
    assert fresh.restore_info["reason"] == "other_month"
    fresh.add(now, _flows(), 4.9, PRICE, AMS, 0.0)
    # After the first refresh the earlier month is discarded.
    assert all(
        datetime.fromisoformat(str(row[0])).astimezone(AMS).month == 3
        for row in fresh.to_dict(now, AMS)["flows"]
    )


def test_previous_day_flows_drop_out_of_the_day_total() -> None:
    start = datetime(2027, 3, 10, 23, 30, tzinfo=AMS)
    acc = NetReturnAccumulator()
    _run(acc, start, 6)
    now = datetime(2027, 3, 11, 0, 5, tzinfo=AMS)
    doc = acc.to_dict(now, AMS)
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, now, AMS) is True
    today, month = fresh.add(now, _flows(), 4.9, PRICE, AMS, 0.0)
    assert month is not None
    assert today is not None
    assert today != month  # the previous day is in the month, not in today


@pytest.mark.parametrize(
    "doc",
    [
        None,
        "text",
        [],
        {},
        {"version": 2, "month": "2027-03", "flows": [], "prices": []},
        {"version": 1, "month": "2027-03", "flows": [{"x": 1}], "prices": [[1, 2]]},
        {"version": 1, "month": "2027-03", "flows": "bad", "prices": []},
        {"version": 1, "month": "2027-03", "flows": [], "prices": [[1, 2]]},
        {"version": 1, "month": "2027-03", "flows": [], "prices": [], "last_at": "x"},
    ],
)
def test_missing_corrupt_or_unknown_document_yields_empty(doc: Any) -> None:
    now = datetime(2027, 3, 10, 9, 0, tzinfo=AMS)
    acc = NetReturnAccumulator()
    assert acc.restore(doc, now, AMS) is False
    assert acc.to_dict(now, AMS)["flows"] == []
    assert acc.restored is True
    acc.add(now, _flows(), 5.0, PRICE, AMS, 0.0)


async def test_store_saves_and_reloads(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    now = datetime(2027, 3, 10, 9, 30, tzinfo=UTC)
    acc = NetReturnAccumulator()
    _run(acc, now - timedelta(minutes=30), 6)
    store = NetReturnStore(hass, ENTRY_ID)
    store.schedule_save(acc.to_dict(now, AMS))
    await store.async_flush()
    assert hass_storage[KEY]["version"] == NET_RETURN_STORAGE_VERSION

    again = NetReturnStore(hass, ENTRY_ID)
    await again.async_load()
    assert again.loaded is not None
    fresh = NetReturnAccumulator()
    assert fresh.restore(again.loaded, now, AMS) is True


@pytest.mark.parametrize(
    "stored",
    [
        None,
        {"version": 1, "minor_version": 1, "key": KEY, "data": {"version": 99}},
        {"version": 1, "minor_version": 1, "key": KEY, "data": "junk"},
    ],
)
async def test_store_load_tolerates_bad_data(
    hass: HomeAssistant, hass_storage: dict[str, Any], stored: Any
) -> None:
    if stored is not None:
        hass_storage[KEY] = stored
    store = NetReturnStore(hass, ENTRY_ID)
    await store.async_load()
    now = datetime(2027, 3, 10, 9, 0, tzinfo=AMS)
    assert NetReturnAccumulator().restore(store.loaded, now, AMS) is False


async def test_flush_without_a_document_writes_nothing(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    await NetReturnStore(hass, ENTRY_ID).async_flush()
    assert KEY not in hass_storage


async def test_entry_removal_deletes_the_file(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = NetReturnStore(hass, ENTRY_ID)
    store.schedule_save({"version": 1})
    await store.async_flush()
    assert KEY in hass_storage
    await store.async_remove()
    assert KEY not in hass_storage
    assert callable(async_remove_entry)


def test_runner_restores_once_and_schedules_one_save_per_refresh() -> None:
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    now = datetime(2027, 3, 10, 9, 0, tzinfo=AMS)
    acc = NetReturnAccumulator()
    _run(acc, now - timedelta(minutes=30), 6)
    store = MagicMock()
    store.loaded = acc.to_dict(now, AMS)
    coordinator = SimpleNamespace(
        net_return_store=store,
        read_flows=_flows,
        read_soc_percent=lambda: 49.0,
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        priced_quarters=lambda: [
            (now + timedelta(minutes=15 * k) - timedelta(minutes=30), 0.0, *PRICE)
            for k in range(4)
        ],
    )
    runner = object.__new__(ShadowRunner)
    runner.net_return = NetReturnAccumulator()
    view = SimpleNamespace(tz=AMS)
    for step in range(2):
        runner.feed_net_return(coordinator, now + timedelta(minutes=5 * step), view)
    month = runner.net_totals[1]
    assert month is not None
    assert store.schedule_save.call_count == 2
    assert len(store.schedule_save.call_args[0][0]["flows"]) > 6


def test_runner_without_a_store_still_accounts() -> None:
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    runner = object.__new__(ShadowRunner)
    runner.net_return = NetReturnAccumulator()
    coordinator = SimpleNamespace(
        read_flows=_flows,
        read_soc_percent=lambda: 49.0,
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        priced_quarters=lambda: [],
    )
    now = datetime(2027, 3, 10, 9, 0, tzinfo=AMS)
    runner.feed_net_return(coordinator, now, SimpleNamespace(tz=AMS))
    assert runner.net_return.restored is True


def _daily_store(hass: HomeAssistant) -> NetReturnStore:
    return NetReturnStore(hass, ENTRY_ID)


def test_daily_rows_round_trip_and_are_never_pruned(hass: HomeAssistant) -> None:
    store = _daily_store(hass)
    first = datetime(2030, 1, 1).date()
    for i in range(3650):
        day = (first + timedelta(days=i)).isoformat()
        assert store.seal_daily_day(day, {"tot": {"load": 1.0 + i}, "bf": {"v": i}})
    daily = store.daily
    assert len(daily["days"]) == 3650
    assert daily["days"]["2030-01-01"]["tot"]["load"] == 1.0
    assert daily["sealed"]["through"] == (first + timedelta(days=3649)).isoformat()
    assert len(daily["sealed"]["bf"]) == 3650
    assert NetReturnStore._read_daily(json.loads(json.dumps(daily))) == daily


def test_seal_refuses_days_at_or_below_the_cursor(hass: HomeAssistant) -> None:
    store = _daily_store(hass)
    assert store.seal_daily_day("2031-05-10", {"tot": {"load": 1.0}, "bf": {"v": 1}})
    assert store.seal_daily_day("2031-05-10", {"tot": {"load": 9.0}}) is False
    assert store.seal_daily_day("2031-05-09", {"tot": {"load": 9.0}}) is False
    daily = store.daily
    assert daily["days"]["2031-05-10"]["tot"]["load"] == 1.0
    assert "2031-05-09" not in daily["days"]
    assert store.sealed_through == "2031-05-10"
    assert store.seal_daily_day("2031-05-11", {"tot": {"load": 2.0}}) is True
    assert store.sealed_through == "2031-05-11"


def test_bf_copy_survives_row_replacement(hass: HomeAssistant) -> None:
    store = _daily_store(hass)
    store.seal_daily_day("2031-05-10", {"bf": {"v": 7}})
    store._daily["days"]["2031-05-10"] = {}
    assert store.daily["sealed"]["bf"]["2031-05-10"] == {"v": 7}


def test_unused_daily_section_leaves_the_saved_document_unchanged(
    hass: HomeAssistant,
) -> None:
    store = _daily_store(hass)
    store.schedule_save({"version": 1, "month": "2031-05"})
    assert store._data_to_save() == {"version": 1, "month": "2031-05"}
    store.set_weeks({"2031-W20": [1.0]})
    assert store._data_to_save()["daily"]["weeks"] == {"2031-W20": [1.0]}


def test_unusable_daily_section_loads_empty() -> None:
    assert NetReturnStore._read_daily("junk") == {}
    assert NetReturnStore._read_daily({"days": {"d": 3}}) == {"days": {}}


def test_a_save_is_scheduled_only_when_the_document_changed(
    hass: HomeAssistant,
) -> None:
    """A changed value schedules exactly one save; an unchanged one none."""
    store = NetReturnStore(hass, ENTRY_ID)
    base = {"version": 1, "month": "2031-05", "flows": [], "last_at": "a"}
    with patch.object(store._store, "async_delay_save") as delay:
        store.schedule_save(base)
        assert delay.call_count == 1
        store.schedule_save(dict(base))
        assert delay.call_count == 1  # unchanged
        # The counters that move on every refresh do not schedule on their own.
        store.schedule_save({**base, "last_at": "b", "incomplete_minutes": {"d": 1}})
        assert delay.call_count == 1
        # A durable change does, and exactly once.
        changed = {**base, "flows": [[1, 2]]}
        store.schedule_save(changed)
        store.schedule_save(dict(changed))
        assert delay.call_count == 2
        # A sealed daily row is durable too.
        store.seal_daily_day("2031-05-01", {"total_eur": 1.0})
        store.schedule_save(dict(changed))
        store.schedule_save(dict(changed))
        assert delay.call_count == 3
