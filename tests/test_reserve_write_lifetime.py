"""Lifetime write counter of register 0x0850 (synthetic data only)."""

from __future__ import annotations

import logging
from datetime import date, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.const import (
    RESERVE_WRITE_LIFETIME_STORAGE_KEY,
)
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block
from custom_components.alpha_ems_manager.ems_reserve_write_lifetime_store import (
    ReserveWriteLifetimeStore,
    average_30d,
    lifetime_warning,
)

TODAY = "2026-06-30"
LOGGER = "custom_components.alpha_ems_manager.ems_reserve_write_lifetime_store"


def _day(offset: int) -> str:
    return (date.fromisoformat(TODAY) - timedelta(days=offset)).isoformat()


def test_average_counts_gap_days_as_zero_and_ignores_old_days() -> None:
    days = {_day(0): 30, _day(5): 60, _day(29): 30, _day(30): 1000}
    assert average_30d(days, TODAY) == pytest.approx(120 / 30)


@pytest.mark.parametrize(
    ("total", "average", "expected"),
    [
        (6000, 20.0, False),
        (6001, 20.0, True),
        (10, 20.01, True),
        (10, 20.0, False),
    ],
)
def test_threshold_edges(total: int, average: float, expected: bool) -> None:
    assert lifetime_warning(total, average) is expected


async def test_record_write_counts_total_and_today(hass: HomeAssistant) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    store.record_write(TODAY)
    store.record_write(TODAY)
    assert store.total == 2
    assert store.days[TODAY] == 2


async def test_counts_survive_a_restart(hass: HomeAssistant, hass_storage) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    store.record_write(TODAY)
    store.record_write(_day(3))
    await store.async_flush()
    fresh = ReserveWriteLifetimeStore(hass, "e1")
    await fresh.async_load()
    assert fresh.total == 2
    assert fresh.days == {TODAY: 1, _day(3): 1}


async def test_days_are_bounded_to_30(hass: HomeAssistant) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    for n in range(40):
        store.record_write(_day(n))
    assert len(store.days) == 30
    assert store.total == 40


async def test_warning_logged_once_at_6001_not_at_6000(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    store.total = 5999
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        store.record_write(TODAY)  # 6000
        assert not caplog.records
        store.record_write(TODAY)  # 6001
        store.record_write(TODAY)  # 6002: no second warning
    assert len(caplog.records) == 1
    assert "6001" in caplog.records[0].getMessage()
    assert store.warning(TODAY) is True
    assert not hass.data.get("persistent_notification")


async def test_warning_on_average_just_above_20_not_at_20(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    store.days = {_day(n): 20 for n in range(1, 30)}  # 580 in the window
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        store.record_write(TODAY)  # 581 -> 19.37
        assert not caplog.records
        store.days[TODAY] = 20  # 600 -> exactly 20.0
        assert store.average_30d(TODAY) == 20.0
        assert store.warning(TODAY) is False
        store.record_write(TODAY)  # 601 -> above 20
    assert len(caplog.records) == 1


class _Hub:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.value = 0

    async def read(self, address: int, count: int) -> list[int]:
        return [self.value]

    async def write(self, address: int, level: int) -> None:
        if self.fail:
            raise RuntimeError("write failed")
        self.value = level


async def _step(writer: BackupReserveWriter, t: float, reserve: float) -> None:
    await writer.async_step(
        now=t,
        day="2026-06-30",
        now_iso="2026-06-30T10:00:00+00:00",
        option_on=True,
        hub_set=True,
        reserve_pct=reserve,
        cutoff_pct=10.0,
        outage_suspected=False,
    )


async def test_successful_write_counts_failed_write_does_not(
    hass: HomeAssistant,
) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    hub = _Hub()
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.lifetime_store = store
    await _step(writer, 1000.0, 40.0)
    assert store.total == 1
    assert store.days == {"2026-06-30": 1}
    block = backup_reserve_block(writer, "2026-06-30T10:00:00+00:00")
    assert block["lifetime_writes_total"] == 1
    assert block["writes_per_day_30d"] == pytest.approx(0.03)
    assert block["lifetime_warning"] is False

    bad = BackupReserveWriter(read=hub.read, write=_Hub(fail=True).write, settle_s=0)
    bad.lifetime_store = store
    await _step(bad, 1000.0, 40.0)
    assert store.total == 1


async def test_counting_failure_never_breaks_the_write() -> None:
    class Boom:
        def record_write(self, day: str) -> None:
            raise RuntimeError("store down")

    hub = _Hub()
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.lifetime_store = Boom()
    await _step(writer, 1000.0, 40.0)
    assert hub.value == 40
    assert writer.mismatch is False


def test_block_without_a_counter_has_the_fields() -> None:
    block = backup_reserve_block(None)
    assert block["lifetime_writes_total"] == 0
    assert block["lifetime_warning"] is False
    assert br.LIFETIME_FIELDS_EMPTY.keys() <= block.keys()


async def test_counters_differ_by_scope_ledger_vs_flash_wear(
    hass: HomeAssistant,
) -> None:
    """writes_total is the ledger (since the writer existed); the lifetime
    store counts only writes recorded after it existed: scope, not loss."""
    hub = _Hub()
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer._real.total = 77  # restored ledger from before the lifetime store
    store = ReserveWriteLifetimeStore(hass, "e1")
    writer.lifetime_store = store
    await _step(writer, 1000.0, 40.0)
    block = backup_reserve_block(writer, "2026-06-30T10:00:00+00:00")
    assert block["writes_total"] == 78
    assert block["lifetime_writes_total"] == 1
    assert block["lifetime_counting_since"] == "2026-06-30"


async def test_seed_without_document_uses_ledger_total(hass: HomeAssistant) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    await store.async_load()
    assert store.had_document is False
    assert store.seed(77, TODAY) is True
    assert store.total == 77
    assert store.since == TODAY
    assert store.days == {}
    assert store.average_30d(TODAY) == 0.0
    assert store.seed(99, TODAY) is False
    assert store.total == 77


async def test_seed_with_ledger_zero_keeps_total_zero(hass: HomeAssistant) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    await store.async_load()
    store.seed(0, TODAY)
    assert store.total == 0
    assert store.since == TODAY


async def test_seed_leaves_an_existing_document_alone(
    hass: HomeAssistant, hass_storage
) -> None:
    key = RESERVE_WRITE_LIFETIME_STORAGE_KEY.format(entry_id="e1")
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {"total": 0, "days": {}},
    }
    store = ReserveWriteLifetimeStore(hass, "e1")
    await store.async_load()
    assert store.had_document is True
    assert store.seed(77, TODAY) is False
    assert store.total == 0
    assert store.since is None


async def test_since_round_trip_and_old_document(hass: HomeAssistant) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    store.record_write(TODAY)
    assert store.since == TODAY
    assert store._data()["since"] == TODAY
    store.since = "2026-01-01"
    await store.async_flush()
    fresh = ReserveWriteLifetimeStore(hass, "e1")
    await fresh.async_load()
    assert fresh.since == "2026-01-01"
    assert fresh.total == 1
    assert fresh.days == {TODAY: 1}
    assert fresh.had_document is True


async def test_old_document_without_since_derives_from_days(
    hass: HomeAssistant,
) -> None:
    store = ReserveWriteLifetimeStore(hass, "e1")
    await store._store.async_save({"total": 5, "days": {_day(3): 2, TODAY: 3}})
    fresh = ReserveWriteLifetimeStore(hass, "e1")
    await fresh.async_load()
    assert fresh.had_document is True
    assert fresh.since == _day(3)
    assert fresh.total == 5
    assert fresh.days == {_day(3): 2, TODAY: 3}
    empty = ReserveWriteLifetimeStore(hass, "e2")
    await empty._store.async_save({"total": 0, "days": {}})
    await empty.async_load()
    assert empty.had_document is True
    assert empty.since is None


def test_empty_fallback_has_counting_since() -> None:
    assert br.LIFETIME_FIELDS_EMPTY["lifetime_counting_since"] is None
    assert backup_reserve_block(None)["lifetime_counting_since"] is None


async def test_setup_seeds_the_store_once_from_the_ledger(
    hass: HomeAssistant, setup_integration
) -> None:
    """Through async_setup_entry: a fresh entry has no document, so the store
    is seeded from the (restored) ledger total; the setup ledger here is 0."""
    coordinator = setup_integration.runtime_data
    store = coordinator.reserve_write_lifetime_store
    assert store.had_document is True
    assert store.since is not None
    assert store.total == coordinator.backup_reserve.ledger_total
