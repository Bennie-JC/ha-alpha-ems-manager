"""LedgerStore: weekly shadow ledger persistence, merge rules and lifecycle."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_remove_entry
from custom_components.alpha_ems_manager.const import LEDGER_STORE_DATA_KEY
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight.ledger import (
    LedgerSample,
    WeekTotals,
)
from custom_components.alpha_ems_manager.ems.planner.committed import SequencedSample
from custom_components.alpha_ems_manager.ems_ledger_store import LedgerStore
from custom_components.alpha_ems_manager.ems_runtime.ledger import feed_weekly_ledger

ENTRY_ID = "entry1"
KEY = f"alpha_ems_manager.{ENTRY_ID}.ledger"
MONDAY = datetime(2027, 1, 4, 0, 0, tzinfo=UTC)  # starts ISO week 1 of 2027


def _sample(source: str, slot: datetime, net: float = 1.0) -> LedgerSample:
    return LedgerSample(source, slot, net, 2.0, 0.5, 0.25, 0.125)


def _weekly(source: str, weeks: int) -> list[LedgerSample]:
    return [_sample(source, MONDAY + timedelta(weeks=w)) for w in range(weeks)]


def _store(hass: HomeAssistant) -> LedgerStore:
    return LedgerStore(hass, ENTRY_ID)


async def test_save_and_reload_give_identical_totals(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    store.merge(_weekly("lp", 3) + _weekly("dp", 2))
    await store.async_flush()
    assert hass_storage[KEY]["version"] == 1
    again = _store(hass)
    await again.async_load()
    assert again.weeks == store.weeks
    assert again.last_slot_start == store.last_slot_start


async def test_merge_with_measured_fields_keeps_row_width(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    plain = _store(hass)
    plain.merge(_weekly("lp", 2))
    await plain.async_flush()
    plain_rows = hass_storage[KEY]["data"]["weeks"]["lp"]
    saved_before = json.loads(json.dumps(hass_storage[KEY]))

    measured = _store(hass)
    samples = [
        replace(s, measured_import_kwh=1.0, measured_charge_kwh=2.0)
        for s in _weekly("lp", 2)
    ]
    measured.merge(samples)
    await measured.async_flush()
    rows = hass_storage[KEY]["data"]["weeks"]["lp"]
    assert [len(r) for r in rows] == [len(r) for r in plain_rows]
    assert rows == plain_rows
    assert measured.weeks == plain.weeks

    # A payload saved before the change still loads.
    hass_storage[KEY] = saved_before
    again = _store(hass)
    await again.async_load()
    assert again.weeks == plain.weeks


async def test_31_weeks_leave_30_and_drop_the_oldest(hass: HomeAssistant) -> None:
    store = _store(hass)
    store.merge(_weekly("lp", 31))
    weeks = store.weeks["lp"]
    assert len(weeks) == 30
    first = MONDAY.isocalendar()
    assert (first[0], first[1]) not in weeks
    newest = (MONDAY + timedelta(weeks=30)).isocalendar()
    assert (newest[0], newest[1]) in weeks
    # Merging more, one batch at a time, also stays at 30.
    store.merge([_sample("lp", MONDAY + timedelta(weeks=31))])
    assert len(store.weeks["lp"]) == 30


async def test_restart_merge_counts_each_slot_once(hass: HomeAssistant) -> None:
    slots = [MONDAY + timedelta(minutes=15 * i) for i in range(6)]
    store = _store(hass)
    store.merge([_sample("lp", s) for s in slots[:4]])
    # Samples before and after the stored last slot, as after a restart.
    store.merge([_sample("lp", s) for s in slots])
    (totals,) = store.weeks["lp"].values()
    assert totals.steps == 6
    assert totals.net_eur == pytest.approx(6.0)
    assert store.last_slot_start["lp"] == slots[-1]


async def test_late_sample_is_dropped_per_source(hass: HomeAssistant) -> None:
    store = _store(hass)
    late = MONDAY + timedelta(hours=1)
    store.merge([_sample("lp", late)])
    before = store.weeks
    assert store.merge([_sample("lp", late), _sample("lp", MONDAY)]) == 0
    assert store.weeks == before
    assert store.last_slot_start["lp"] == late
    # Another source with an older slot is still counted.
    assert store.merge([_sample("dp", MONDAY)]) == 1
    assert store.last_slot_start["dp"] == MONDAY


async def test_merge_never_mutates_held_totals(hass: HomeAssistant) -> None:
    store = _store(hass)
    store.merge([_sample("lp", MONDAY)])
    held = store.weeks
    (key,) = held["lp"]
    snapshot = held["lp"][key]
    store.merge([_sample("lp", MONDAY + timedelta(minutes=15))])
    assert held["lp"][key] is snapshot
    assert snapshot == WeekTotals(1.0, 2.0, 0.5, 0.25, 0.125, 1)
    assert store.weeks["lp"][key] is not snapshot
    assert store.weeks["lp"][key].steps == 2


@pytest.mark.parametrize(
    "stored",
    [
        {"version": 99, "last_slot_start": {}, "weeks": {}},
        {"version": "x"},
        ["not", "a", "dict"],
        {"version": 1, "last_slot_start": {}, "weeks": {"lp": [[2027, 1, "bad"]]}},
        {"version": 1, "last_slot_start": {"lp": "garbage"}, "weeks": {}},
        {"version": 1, "last_slot_start": {"lp": "2027-01-04T00:00:00"}, "weeks": {}},
    ],
)
async def test_unknown_version_or_corrupt_payload_starts_empty(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    stored: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    hass_storage[KEY] = {"version": 1, "minor_version": 1, "key": KEY, "data": stored}
    store = _store(hass)
    await store.async_load()
    assert store.weeks == {}
    assert store.last_slot_start == {}
    store.merge([_sample("lp", MONDAY)])  # usable afterwards
    assert store.weeks["lp"]


async def test_missing_file_is_an_empty_ledger(hass: HomeAssistant) -> None:
    store = _store(hass)
    await store.async_load()
    assert store.weeks == {}


async def test_diagnostics_block_is_compact_and_closed(hass: HomeAssistant) -> None:
    store = _store(hass)
    store.merge(_weekly("lp", 2) + _weekly("baseline", 1))
    block = store.diagnostics()
    assert set(block) == {"lp", "baseline"}
    assert set(block["lp"][0]) == {"iso_year", "iso_week", "net_eur", "steps"}
    text = json.dumps(block)
    assert not re.search(r"\b(sensor|select|number|switch)\.", text)
    assert _store(hass).diagnostics() == {}


# -- the feed -----------------------------------------------------------------


def _coord(samples: list[LedgerSample], final: datetime | None, ledger: Any):
    committed = [SequencedSample(i, s) for i, s in enumerate(samples)]
    return SimpleNamespace(
        ledger=ledger,
        last_finalized_quarter=final,
        ems_shadow=SimpleNamespace(committed_samples=committed),
    )


async def test_feed_takes_only_samples_at_or_before_the_finalised_quarter(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    store.schedule_save = MagicMock()
    slots = [MONDAY + timedelta(minutes=15 * i) for i in range(4)]
    coord = _coord([_sample("lp", s) for s in slots], slots[1], store)
    feed_weekly_ledger(coord, ())
    (totals,) = store.weeks["lp"].values()
    assert totals.steps == 2
    store.schedule_save.assert_called_once_with()
    # The same call again adds nothing and asks for no save.
    feed_weekly_ledger(coord, ())
    store.schedule_save.assert_called_once_with()


async def test_raising_merge_never_breaks_the_feed(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    ledger = MagicMock()
    ledger.merge.side_effect = RuntimeError("boom")
    coord = _coord([_sample("lp", MONDAY)], MONDAY, ledger)
    feed_weekly_ledger(coord, ())
    assert "Weekly ledger update failed" in caplog.text


async def test_feed_without_ledger_or_finalised_quarter_is_a_no_op(
    hass: HomeAssistant,
) -> None:
    feed_weekly_ledger(_coord([_sample("lp", MONDAY)], MONDAY, None), ())
    store = _store(hass)
    feed_weekly_ledger(_coord([_sample("lp", MONDAY)], None, store), ())
    assert store.weeks == {}


async def test_ingest_calls_the_feed_and_a_failure_does_not_break_it(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.quarter import QuarterResult

    coordinator = setup_integration.runtime_data
    assert isinstance(coordinator.ledger, LedgerStore)
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    coordinator.ems_shadow.committed_samples = [
        SequencedSample(0, _sample("lp", start)),
        SequencedSample(1, _sample("lp", start + timedelta(hours=3))),
    ]
    quarter = QuarterResult(
        start_utc=start, day=start.date(), slot=40, energy_kwh=0.5, coverage=1.0
    )
    coordinator._ingest([quarter], [])
    (totals,) = coordinator.ledger.weeks["lp"].values()
    assert totals.steps == 1  # the sample three hours later is not final yet
    with patch.object(coordinator.ledger, "merge", side_effect=RuntimeError("x")):
        later = QuarterResult(
            start_utc=start + timedelta(minutes=15),
            day=start.date(),
            slot=41,
            energy_kwh=0.5,
            coverage=1.0,
        )
        coordinator._ingest([later], [])
    assert coordinator.last_finalized_quarter == later.start_utc


# -- lifecycle ---------------------------------------------------------------


async def test_setup_loads_unload_flushes_and_removal_uses_a_fresh_store(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
    hass_storage: dict[str, Any],
) -> None:
    key = f"alpha_ems_manager.{mock_config_entry.entry_id}.ledger"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {
            "version": 1,
            "last_slot_start": {"lp": MONDAY.isoformat()},
            "weeks": {"lp": [[2027, 1, 1.5, 2.0, 0.5, 0.25, 0.125, 7]]},
        },
    }
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    coordinator = mock_config_entry.runtime_data
    assert coordinator.ledger.weeks["lp"][(2027, 1)].steps == 7
    assert (
        hass.data[LEDGER_STORE_DATA_KEY][mock_config_entry.entry_id]
        is coordinator.ledger
    )

    # Pending data is flushed on unload, ahead of the delayed save.
    coordinator.ledger.merge([_sample("lp", MONDAY + timedelta(hours=1), 2.0)])
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    saved = hass_storage[key]["data"]["weeks"]["lp"]
    assert saved[0][-1] == 8
    assert mock_config_entry.entry_id not in hass.data.get(LEDGER_STORE_DATA_KEY, {})

    # The live store is gone from hass.data: removal builds a fresh one.
    with patch(
        "custom_components.alpha_ems_manager.LedgerStore.async_remove",
        new_callable=AsyncMock,
    ) as remove:
        await async_remove_entry(hass, mock_config_entry)
    remove.assert_awaited_once()


async def test_removal_deletes_the_stored_file(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    store.merge([_sample("lp", MONDAY)])
    await store.async_flush()
    assert KEY in hass_storage
    entry = SimpleNamespace(entry_id=ENTRY_ID)
    await async_remove_entry(hass, entry)  # type: ignore[arg-type]
    assert KEY not in hass_storage


async def test_diagnostics_has_weekly_ledger_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.ledger.merge(_weekly("lp", 2))
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["insight"]["weekly_ledger"]
    assert set(block) == {"lp"}
    assert len(block["lp"]) == 2
    coordinator.ledger = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert payload["insight"]["weekly_ledger"] is None
