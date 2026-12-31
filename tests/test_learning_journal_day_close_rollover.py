"""Learning journal day close at the year boundary (31-12-2026 / 1-1-2027)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.insight.deviation_journal import (
    record_entries,
)
from custom_components.alpha_ems_manager.ems_learning_journal_store import (
    LearningJournalStore,
)

ENTRY = "entry_rollover"
CET = timezone(timedelta(hours=1))
CLOSE_1231 = datetime(2026, 12, 31, 23, 59, tzinfo=CET)
CLOSE_0101 = datetime(2027, 1, 1, 0, 5, tzinfo=CET)
K1 = "2026-12-31:missed_export:not_commanded"
K2 = "2026-12-31:early_stop:not_executed"
K3 = "2027-01-01:fault_cause:hold_leak"


def _e(key: str, kind: str, cause: str, cls: str) -> dict:
    return {
        "key": key,
        "kind": kind,
        "class": cls,
        "cause": cause,
        "eur_effect": 0.5,
        "correction_ref": None,
    }


E1231 = [
    _e(K1, "missed_export", "not_commanded", "execution_error"),
    _e(K2, "early_stop", "not_executed", "execution_error"),
]
E0101 = [_e(K3, "fault_cause", "hold_leak", "execution_error")]


def _store(hass: HomeAssistant, now: datetime) -> LearningJournalStore:
    return LearningJournalStore(hass, ENTRY, now=lambda: now)


async def _close_1231(hass: HomeAssistant) -> None:
    store = _store(hass, CLOSE_1231)
    await store.async_load()
    assert record_entries(store, E1231) == 2
    await store.async_flush()


async def test_1231_lines_survive_flush_and_new_instance(hass: HomeAssistant) -> None:
    await _close_1231(hass)
    store = _store(hass, CLOSE_0101)
    await store.async_load()
    lines = store.lines()
    assert [ln["item"] for ln in lines] == [K1, K2]
    assert {ln["time"] for ln in lines} == {"2026-12-31T23:59:00+01:00"}


async def test_repeat_1231_close_adds_nothing(hass: HomeAssistant) -> None:
    await _close_1231(hass)
    store = _store(hass, CLOSE_0101)
    await store.async_load()
    assert record_entries(store, E1231) == 0
    assert [ln["item"] for ln in store.lines()] == [K1, K2]


async def test_0101_close_adds_only_new_entries(hass: HomeAssistant) -> None:
    await _close_1231(hass)
    store = _store(hass, CLOSE_0101)
    await store.async_load()
    before = [dict(ln) for ln in store.lines()[:2]]
    assert record_entries(store, E1231 + E0101) == 1
    lines = store.lines()
    assert [ln["item"] for ln in lines] == [K1, K2, K3]
    assert lines[:2] == before
    assert lines[2]["time"] == "2027-01-01T00:05:00+01:00"
    await store.async_flush()
    again = _store(hass, CLOSE_0101)
    await again.async_load()
    assert [ln["item"] for ln in again.lines()] == [K1, K2, K3]
