"""End-to-end storage activation on a copy of the invented beta.59 set.

Covers the whole flow in one place: activation keeps every learned value and
day total, rollback restores the old reads, a second activation changes no
bytes, and a crash at any target write or any marker save leaves an unverified
marker that the next activation completes. The old files are hashed before and
after every phase. All data comes from ``tests/fixtures/beta59`` (invented
round numbers, no real entity ids).
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import ems_quarter_store, storage_reader
from custom_components.alpha_ems_manager import storage_migration as sm
from custom_components.alpha_ems_manager.ems_quarter_store import EmsQuarterStore
from custom_components.alpha_ems_manager.storage import DayRecord, LearningStore
from tests.fixtures.beta59 import seed

ENTRY = seed.ENTRY_ID
NOW = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
NET_KEY = f"alpha_ems_manager.net_return.{ENTRY}"
MARKER_KEY = sm.MIGRATION_STORAGE_KEY.format(entry_id=ENTRY)


class Crash(Exception):
    """Injected crash."""


class _OldStore:
    """The old store's ``days`` dict with its real ``learned_days``."""

    def __init__(self, records: list[DayRecord]) -> None:
        self.days = {r.day: r for r in records}

    learned_days = LearningStore.learned_days


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _old_files(storage_dir: pathlib.Path) -> dict[str, str]:
    """sha256 of every old file (backups are not part of the old files)."""
    return {
        p.name: _sha(p.read_bytes())
        for p in sorted(storage_dir.iterdir())
        if p.is_file() and not p.name.endswith(sm.BACKUP_SUFFIX)
    }


def _backups(storage_dir: pathlib.Path) -> list[pathlib.Path]:
    return sorted(storage_dir.glob("*" + sm.BACKUP_SUFFIX))


def _snapshot(hass_storage: dict) -> str:
    return json.dumps(hass_storage, sort_keys=True)


def _new_documents(hass_storage: dict) -> dict:
    """Every stored document except the marker."""
    return {k: v for k, v in hass_storage.items() if k != MARKER_KEY}


@pytest.fixture
def storage_dir(hass: HomeAssistant, tmp_path: pathlib.Path) -> pathlib.Path:
    hass.config.config_dir = str(tmp_path)
    directory = tmp_path / ".storage"
    seed.write_set(directory, "healthy")
    return directory


def _old_records(storage_dir: pathlib.Path) -> list[DayRecord]:
    raw = json.loads((storage_dir / seed.KEY_LEARNING).read_bytes())["data"]
    records = []
    for iso, day in raw["days"].items():
        record = DayRecord.from_dict(date.fromisoformat(iso), day, seed.TIMEZONE)
        assert record is not None
        records.append(record)
    return records


async def _load_quarters(hass: HomeAssistant, bridged: bool) -> EmsQuarterStore:
    """Load the S1 partitions through the real ``EmsQuarterStore``.

    The migration writes ``<entry>.learning.<month>`` while the store reads
    ``<entry>.q.<month>``. ``bridged`` points the store at the migration's key
    so the rest of the flow can be proven; the key mismatch itself is pinned by
    ``test_migrated_partitions_are_found_under_the_quarter_store_key``.
    """
    quarter = EmsQuarterStore(hass, ENTRY, retention_days=3650, now=lambda: NOW)
    if bridged:
        with patch.object(
            ems_quarter_store, "QUARTER_STORAGE_KEY", sm.S1_PARTITION_KEY
        ):
            await quarter.async_load()
    else:
        await quarter.async_load()
    return quarter


async def _coord(
    hass: HomeAssistant, hass_storage: dict, old: _OldStore
) -> SimpleNamespace:
    """A coordinator shaped like setup builds it, from what is stored now."""
    quarter = await _load_quarters(hass, bridged=True)
    net = hass_storage.get(NET_KEY, {}).get("data", {})
    return SimpleNamespace(
        store=old,
        quarter_store=quarter,
        daily_rows=(net.get("daily") or {}).get("days"),
        storage_marker=await sm.async_load_marker(hass, ENTRY),
    )


async def _reads(
    hass: HomeAssistant, hass_storage: dict, old: _OldStore
) -> list[DayRecord]:
    coord = await _coord(hass, hass_storage, old)
    return storage_reader.learned_days(coord)


async def _activate(hass: HomeAssistant) -> dict:
    return await sm.async_activate_storage(hass, ENTRY, "1.2.3", NOW)


def _reset(hass_storage: dict, storage_dir: pathlib.Path) -> None:
    """Back to the untouched old set: no new documents, no backups."""
    hass_storage.clear()
    for bak in storage_dir.glob("*" + sm.BACKUP_SUFFIX):
        bak.unlink()


def _crash_on_nth(target: str, n: int):
    real = getattr(sm, target)
    calls = {"n": 0}

    async def wrapper(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == n:
            raise Crash(target)
        return await real(*args, **kwargs)

    return patch.object(sm, target, wrapper)


async def _count_calls(hass: HomeAssistant, target: str) -> int:
    real = getattr(sm, target)
    calls = {"n": 0}

    async def counter(*args, **kwargs):
        calls["n"] += 1
        return await real(*args, **kwargs)

    with patch.object(sm, target, counter):
        assert (await _activate(hass))["state"] == "verified"
    return calls["n"]


async def test_activation_keeps_every_learned_value_and_day_total(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    old = _OldStore(_old_records(storage_dir))
    before_files = _old_files(storage_dir)
    expected = old.learned_days()
    assert len(expected) > 300

    assert await _reads(hass, hass_storage, old) == expected  # old layout live
    assert await _activate(hass) == {"state": "verified", "failed_checks": []}

    coord = await _coord(hass, hass_storage, old)
    assert storage_reader.new_layout_active(coord)
    assert storage_reader.learned_days(coord) == expected
    assert _old_files(storage_dir) == before_files

    rows = coord.daily_rows
    assert set(rows) == {r.day.isoformat() for r in old.days.values()}
    for record in old.days.values():
        tot = rows[record.day.isoformat()]["tot"]
        raw = json.loads((storage_dir / seed.KEY_LEARNING).read_bytes())["data"]
        day = raw["days"][record.day.isoformat()]
        for name, key in (
            ("load", "m"),
            ("pv", "p"),
            ("import", "gi"),
            ("export", "gx"),
        ):
            want = sum(v for v in day[key] if v is not None)
            assert tot[name] == pytest.approx(want, abs=1e-6)


async def test_rollback_restores_old_reads_and_reactivation_matches(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    old = _OldStore(_old_records(storage_dir))
    expected = old.learned_days()
    before_files = _old_files(storage_dir)
    assert (await _activate(hass))["state"] == "verified"
    activated = _new_documents(hass_storage)

    marker = await sm.async_rollback_storage(hass, ENTRY)
    assert sm.is_rolled_back(marker)
    assert not sm.is_verified(marker)
    coord = await _coord(hass, hass_storage, old)
    assert not storage_reader.new_layout_active(coord)
    assert coord.store is old
    assert storage_reader.learned_days(coord) == expected
    assert _old_files(storage_dir) == before_files

    assert (await _activate(hass))["state"] == "verified"
    assert await _reads(hass, hass_storage, old) == expected
    assert _new_documents(hass_storage) == activated
    assert _old_files(storage_dir) == before_files


async def test_second_activation_changes_no_bytes(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    assert (await _activate(hass))["state"] == "verified"
    stored = _snapshot(hass_storage)
    files = _old_files(storage_dir)
    backups = {p.name: _sha(p.read_bytes()) for p in _backups(storage_dir)}
    assert backups

    assert (await _activate(hass))["state"] == "verified"
    assert _snapshot(hass_storage) == stored
    assert _old_files(storage_dir) == files
    assert {p.name: _sha(p.read_bytes()) for p in _backups(storage_dir)} == backups


async def _crash_loop(
    hass: HomeAssistant,
    hass_storage: dict,
    storage_dir: pathlib.Path,
    target: str,
) -> None:
    old = _OldStore(_old_records(storage_dir))
    expected = old.learned_days()
    before_files = _old_files(storage_dir)
    total = await _count_calls(hass, target)
    clean = _new_documents(hass_storage)
    assert total >= 5

    for n in range(1, total + 1):
        _reset(hass_storage, storage_dir)
        with _crash_on_nth(target, n):
            result = await _activate(hass)
        assert result["state"] == "error", n
        marker = await sm.async_load_marker(hass, ENTRY)
        assert not sm.is_verified(marker), n
        assert _old_files(storage_dir) == before_files, n
        crashed = await _coord(hass, hass_storage, old)
        assert not storage_reader.new_layout_active(crashed), n
        assert storage_reader.learned_days(crashed) == expected, n

        assert await _activate(hass) == {"state": "verified", "failed_checks": []}, n
        assert sm.is_verified(await sm.async_load_marker(hass, ENTRY)), n
        assert await _reads(hass, hass_storage, old) == expected, n
        assert _new_documents(hass_storage) == clean, n
        assert _old_files(storage_dir) == before_files, n


async def test_crash_at_every_target_write_is_completed_on_restart(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    await _crash_loop(hass, hass_storage, storage_dir, "_async_write_target")


async def test_crash_at_every_marker_save_is_completed_on_restart(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    await _crash_loop(hass, hass_storage, storage_dir, "_async_save_marker")
    # The crash after the last step flag leaves a marker with every step but no
    # ``verified``: the restart must still verify it.
    _reset(hass_storage, storage_dir)
    total = await _count_calls(hass, "_async_save_marker")
    _reset(hass_storage, storage_dir)
    with _crash_on_nth("_async_save_marker", total):
        assert (await _activate(hass))["state"] == "error"
    marker = await sm.async_load_marker(hass, ENTRY)
    assert all(step in marker["steps"] for step in sm.CONVERSION_STEPS)
    assert sm.STEP_VERIFIED not in marker["steps"]
    assert (await _activate(hass))["state"] == "verified"


@pytest.mark.xfail(
    strict=True,
    reason="storage_migration writes S1 under '.learning.<month>' but "
    "EmsQuarterStore reads '.q.<month>': a verified marker reads no days",
)
async def test_migrated_partitions_are_found_under_the_quarter_store_key(
    hass: HomeAssistant, hass_storage: dict, storage_dir: pathlib.Path
) -> None:
    old = _OldStore(_old_records(storage_dir))
    assert (await _activate(hass))["state"] == "verified"
    quarter = await _load_quarters(hass, bridged=False)
    assert len(quarter.days()) == len(old.days)
