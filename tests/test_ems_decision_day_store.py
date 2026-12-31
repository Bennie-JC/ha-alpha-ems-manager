"""DecisionDayStore: retention, caps, migration, read-only, wiring."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager import ems_decision_day_store as mod
from custom_components.alpha_ems_manager.const import (
    DECISION_DAY_MAX_BYTES,
    DECISION_DAY_MAX_ROW_BYTES,
    DECISION_DAY_MIN_RETENTION_DAYS,
    DECISION_DAY_RETENTION_DAYS,
)
from custom_components.alpha_ems_manager.ems_decision_day_store import DecisionDayStore

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.decision_days"
START = date(2026, 1, 1)

# Frozen version-1 document: must keep loading unchanged.
FROZEN_V1: dict[str, Any] = {
    "version": 1,
    "minor_version": 1,
    "key": KEY,
    "data": {
        "days": {
            "2026-03-01": {"date": "2026-03-01", "cost_eur": 1.25, "mode": None},
            "2026-03-02": {"date": "2026-03-02", "cost_eur": 0.5, "mode": "idle"},
        }
    },
}


def _day(n: int) -> str:
    return (START + timedelta(days=n)).isoformat()


def _row(n: int) -> dict[str, Any]:
    return {"date": _day(n), "cost_eur": float(n), "mode": None}


async def _restart(hass: HomeAssistant, entry: str = ENTRY) -> DecisionDayStore:
    store = DecisionDayStore(hass, entry)
    await store.async_load()
    return store


async def test_keeps_newest_120_of_130_days(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    for n in range(130):
        assert store.put_row(_day(n), _row(n))
    assert DECISION_DAY_RETENTION_DAYS == 120
    assert store.days() == [_day(n) for n in range(10, 130)]
    await store.async_flush()
    again = await _restart(hass)
    assert again.days() == [_day(n) for n in range(10, 130)]


async def test_old_day_is_refused(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.put_row(_day(200), _row(200))
    assert not store.put_row(_day(0), _row(0))
    assert store.days() == [_day(200)]


async def test_oversized_row_refused_and_counted(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.put_row(_day(0), _row(0))
    before = store.rows()
    big = {"date": _day(1), "blob": "x" * DECISION_DAY_MAX_ROW_BYTES}
    assert not store.put_row(_day(1), big)
    assert store.refused == 1
    assert store.rows() == before
    # A late fill that grows a stored row beyond the cap is refused too.
    assert not store.put_row(_day(0), {"mode": "y" * DECISION_DAY_MAX_ROW_BYTES})
    assert store.refused == 2
    assert store.rows() == before


async def test_byte_cap_drops_oldest_but_not_below_minimum(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = await _restart(hass)
    for n in range(100):
        assert store.put_row(_day(n), {"date": _day(n), "pad": "p" * 100})
    cap = int(mod._size(store._data()) * 0.97)
    monkeypatch.setattr(mod, "DECISION_DAY_MAX_BYTES", cap)
    assert store.put_row(_day(100), {"date": _day(100), "pad": "p" * 100})
    assert len(store.days()) < 100
    assert len(store.days()) >= DECISION_DAY_MIN_RETENTION_DAYS
    assert store.days()[-1] == _day(100)
    assert mod._size(store._data()) <= cap
    # Cap so tight that even the minimum cannot hold: the new row is refused.
    monkeypatch.setattr(mod, "DECISION_DAY_MAX_BYTES", 1000)
    kept = store.days()
    assert not store.put_row(_day(101), {"date": _day(101)})
    assert store.days() == kept
    assert store.refused == 1


async def test_default_document_stays_within_byte_cap(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    for n in range(150):
        row = {"date": _day(n), "pad": "z" * (DECISION_DAY_MAX_ROW_BYTES - 60)}
        assert store.put_row(_day(n), row)
    await store.async_flush()
    assert len(json.dumps(hass_storage[KEY]["data"], separators=(",", ":"))) <= (
        DECISION_DAY_MAX_BYTES
    )
    assert len(store.days()) >= DECISION_DAY_MIN_RETENTION_DAYS


async def test_frozen_v1_document_loads_unchanged(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = json.loads(json.dumps(FROZEN_V1))
    store = await _restart(hass)
    assert not store.read_only
    assert store.rows() == list(FROZEN_V1["data"]["days"].values())


async def test_older_major_version_migrates_unchanged(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = json.loads(json.dumps(FROZEN_V1))
    doc["version"] = 0
    hass_storage[KEY] = doc
    store = await _restart(hass)
    assert not store.read_only
    assert store.rows() == list(FROZEN_V1["data"]["days"].values())


async def test_newer_major_version_is_read_only_and_untouched(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    doc = json.loads(json.dumps(FROZEN_V1))
    doc["version"] = 7
    hass_storage[KEY] = json.loads(json.dumps(doc))
    store = await _restart(hass)
    assert store.read_only and store.days() == []
    assert not store.put_row(_day(0), _row(0))
    await store.async_flush()
    assert hass_storage[KEY] == doc


async def test_unreadable_document_is_read_only(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"not-a-date": {}}},
    }
    store = await _restart(hass)
    assert store.read_only and store.days() == []
    hass_storage[KEY]["data"] = {"nodays": 1}
    store = await _restart(hass)
    assert store.read_only


async def test_late_completion_fills_only_none_fields(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.put_row("2026-03-01", {"a": 1, "b": None, "c": 0, "d": ""})
    assert store.put_row("2026-03-01", {"a": 99, "b": 5, "c": 7, "d": "x", "e": 3})
    assert store.get_row("2026-03-01") == {"a": 1, "b": 5, "c": 0, "d": "", "e": 3}
    # Nothing left to fill: accepted as a no-op.
    assert store.put_row("2026-03-01", {"a": 2, "b": 6})
    assert store.get_row("2026-03-01") == {"a": 1, "b": 5, "c": 0, "d": "", "e": 3}


async def test_flush_and_restart_roundtrip(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = await _restart(hass)
    for n in range(5):
        assert store.put_row(_day(n), _row(n))
    await store.async_flush()
    assert KEY in hass_storage
    assert (await _restart(hass)).rows() == [_row(n) for n in range(5)]


async def test_setup_loads_store_and_removal_deletes_document(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    entry_id = setup_integration.entry_id
    key = KEY.replace(ENTRY, entry_id)
    store = setup_integration.runtime_data.decision_day_store
    assert isinstance(store, DecisionDayStore)
    assert store.put_row(_day(0), _row(0))
    assert await hass.config_entries.async_unload(entry_id)
    assert _day(0) in hass_storage[key]["data"]["days"]
    await async_remove_entry(hass, setup_integration)
    assert key not in hass_storage


def _hold(n: int) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
        HoldDecision,
        HoldSettlement,
        encode_settlement,
    )

    decision = HoldDecision(f"q{n}", f"q{n + 1}", 50.0, 50.0, 1.0)
    return encode_settlement(HoldSettlement(decision, 1.0, 0.5, 0.5))


async def test_old_rows_decode_unchanged_with_holds_none(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_row import (
        decode_row,
    )

    hass_storage[KEY] = json.loads(json.dumps(FROZEN_V1))
    store = await _restart(hass)
    assert store.get_row("2026-03-01") == FROZEN_V1["data"]["days"]["2026-03-01"]
    old = {"date": "2026-03-01", "schema": 1, "cycles": 2.0, "reasons": {"a": "b"}}
    decoded = decode_row(old)
    assert decoded["holds"] is None
    # decode re-stamps the current schema; the new utilisation keys read None
    assert {k: v for k, v in decoded.items() if k != "holds" and v is not None} == {
        **old,
        "schema": 7,
    }
    assert decoded["utilisation_ratio"] is None


async def test_settled_hold_survives_flush_and_reload(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    assert store.put_holds(_day(0), [_hold(1)])
    assert store.put_holds(_day(0), [_hold(1), _hold(2)])
    await store.async_flush()
    again = await _restart(hass)
    row = again.get_row(_day(0))
    assert [h["start_quarter"] for h in row["holds"]] == ["q1", "q2"]
    assert row["holds"][0]["settlement_eur"] == 0.5


async def test_day_close_row_completes_a_holds_only_stub(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    store.put_holds(_day(0), [_hold(1)])
    assert store.put_row(_day(0), {"date": _day(0), "cycles": 1.5, "reasons": {}})
    row = store.get_row(_day(0))
    assert row["cycles"] == 1.5
    assert len(row["holds"]) == 1


async def test_put_holds_caps_and_respects_read_only(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    store.put_holds(_day(0), [_hold(n) for n in range(30)])
    assert len(store.get_row(_day(0))["holds"]) == 24
    store._read_only = True
    assert not store.put_holds(_day(1), [_hold(1)])


async def test_gap_counts_survive_a_restart_and_are_not_overwritten(
    hass: HomeAssistant,
) -> None:
    store = await _restart(hass)
    for _ in range(20):
        assert store.add_gap_count(_day(0), "early_stop", "r1")
    await store.async_flush()
    again = await _restart(hass)
    assert again.get_row(_day(0))["gap_counts"] == {"early_stop": {"r1": 20}}
    for _ in range(3):
        again.add_gap_count(_day(0), "early_stop", "r1")
    assert again.get_row(_day(0))["gap_counts"]["early_stop"]["r1"] == 23
    # the close-of-day row fills only None fields: the count stays
    again.put_row(_day(0), {"date": _day(0), "cycles": 1.0, "gap_counts": {"x": {}}})
    row = again.get_row(_day(0))
    assert row["gap_counts"]["early_stop"]["r1"] == 23 and row["cycles"] == 1.0


async def test_gap_counts_are_bounded_per_kind(hass: HomeAssistant) -> None:
    store = await _restart(hass)
    for n in range(20):
        store.add_gap_count(_day(0), "k", f"reason{n}")
    counts = store.get_row(_day(0))["gap_counts"]["k"]
    assert len(counts) == 17 and counts["other"] == 4


async def test_schema_4_document_restores_with_gap_counts_none(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems.insight.decision_row import (
        decode_row,
    )

    old = {"date": "2026-03-01", "schema": 4, "cycles": 2.0, "reasons": {"a": "b"}}
    hass_storage[KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": KEY,
        "data": {"days": {"2026-03-01": old}},
    }
    store = await _restart(hass)
    got = decode_row(store.get_row("2026-03-01"))
    assert got["gap_counts"] is None and got["error_register"] is None
    assert got["reasons"] == {"a": "b"}


async def test_minutes_below_reserve_accumulates_on_a_stub_row(hass) -> None:
    store = DecisionDayStore(hass, "e1")
    await store.async_load()
    day = date.today().isoformat()
    assert store.add_minutes_below_reserve(day, 0.0)
    assert store.get_row(day)["minutes_below_reserve"] == 0.0
    assert store.add_minutes_below_reserve(day, 10.0)
    assert store.add_minutes_below_reserve(day, 5.5)
    assert store.add_minutes_below_reserve(day, -3.0)  # never subtracts
    row = store.get_row(day)
    assert row["minutes_below_reserve"] == 15.5 and row["date"] == day
