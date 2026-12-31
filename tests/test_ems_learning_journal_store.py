"""LearningJournalStore: fields, bounds, read-only, wiring, diagnostics."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import (
    LEARNING_JOURNAL_MAX_BYTES,
    LEARNING_JOURNAL_MAX_LINES,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems_learning_journal_store import (
    FIELDS,
    LearningJournalStore,
)

ENTRY = "entry1"
KEY = f"alpha_ems_manager.{ENTRY}.learning_journal"
FIXED = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)


def _store(hass: HomeAssistant, entry: str = ENTRY) -> LearningJournalStore:
    return LearningJournalStore(hass, entry, now=lambda: FIXED)


async def test_line_has_all_fields_and_amsterdam_time(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    assert store.append_line(
        "solar",
        "pv_scale",
        old_value=1.0,
        new_value=0.9,
        evidence_days=14,
        error_24h_before=0.4,
        error_24h_after=0.3,
        error_7d_before=0.5,
        error_7d_after=0.35,
        eur_effect=1.2,
        would_change_strategy=False,
        status="shadow",
    )
    (line,) = store.lines()
    assert tuple(line) == FIELDS
    assert line["time"] == "2026-07-01T12:00:00+02:00"
    assert line["would_change_strategy"] is False


async def test_invalid_lines_are_refused(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    assert not store.append_line("nope", "x")
    assert not store.append_line("ev", "")
    assert not store.append_line("ev", "x", status="weird")
    assert not store.append_line("ev", "x", new_value=float("nan"))
    assert not store.append_line("ev", "x", new_value="y" * 5000)
    assert not store.append_line("ev", "x", new_value=object())
    assert store.lines() == [] and store.refused == 6


async def test_bounded_in_lines_and_bytes(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    for n in range(LEARNING_JOURNAL_MAX_LINES + 20):
        assert store.append_line("ev", f"i{n}")
    lines = store.lines()
    assert len(lines) == LEARNING_JOURNAL_MAX_LINES
    assert lines[-1]["item"] == f"i{LEARNING_JOURNAL_MAX_LINES + 19}"
    big = _store(hass, "big")
    await big.async_load()
    for n in range(400):
        assert big.append_line("ev", f"i{n}", new_value="z" * 1500)
    import json

    kept = big.lines()
    assert len(json.dumps(kept, separators=(",", ":"))) <= LEARNING_JOURNAL_MAX_BYTES
    assert kept[-1]["item"] == "i399" and len(kept) < 400


async def test_missing_document_loads_empty_and_touches_nothing(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    hass_storage["alpha_ems_manager.entry1.other"] = {"version": 1, "data": {"a": 1}}
    before = dict(hass_storage)
    store = _store(hass)
    await store.async_load()
    assert store.lines() == [] and not store.read_only
    await store.async_flush()
    assert hass_storage == before


async def test_round_trip(hass: HomeAssistant, hass_storage: dict) -> None:
    store = _store(hass)
    await store.async_load()
    store.append_line("boiler", "x", status="active")
    await store.async_flush()
    assert KEY in hass_storage
    again = _store(hass)
    await again.async_load()
    assert again.lines() == store.lines()
    assert again.counts()["by_status"] == {"active": 1}


async def test_newer_version_is_read_only_and_untouched(
    hass: HomeAssistant, hass_storage: dict
) -> None:
    doc = {"version": 2, "minor_version": 1, "key": KEY, "data": {"lines": [{"a": 1}]}}
    hass_storage[KEY] = doc
    store = _store(hass)
    await store.async_load()
    assert store.read_only and store.lines() == []
    assert not store.append_line("ev", "x")
    await store.async_flush()
    await store.async_remove()
    assert hass_storage[KEY] == doc


async def test_setup_flush_diagnostics_and_removal(
    hass: HomeAssistant, setup_integration: MockConfigEntry, hass_storage: dict
) -> None:
    entry_id = setup_integration.entry_id
    key = KEY.replace(ENTRY, entry_id)
    coordinator = setup_integration.runtime_data
    store = coordinator.learning_journal_store
    assert isinstance(store, LearningJournalStore)
    empty = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning_journal"
    ]
    assert empty["lines"] == [] and empty["reason"] == "no learning journal lines yet"
    assert store.append_line("financial", "tariff", eur_effect=0.5)
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "learning_journal"
    ]
    assert block["lines_stored"] == 1 and block["reason"] is None
    assert block["counts"]["by_category"] == {"financial": 1}
    assert block["lines"][0]["item"] == "tariff"
    assert await hass.config_entries.async_unload(entry_id)
    assert hass_storage[key]["data"]["lines"][0]["item"] == "tariff"
    await async_remove_entry(hass, setup_integration)
    assert key not in hass_storage
