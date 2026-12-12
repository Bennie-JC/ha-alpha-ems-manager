"""Migration backup and marker document (passive), with invented data."""

from __future__ import annotations

import hashlib
import pathlib
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import storage_migration as sm

ENTRY = "e1"
P = f"alpha_ems_manager.{ENTRY}"
NOW = datetime(2030, 1, 2, 3, 4, tzinfo=UTC)
FILES = {
    f"{P}.learning": b'{"version": 1, "data": {"a": 1}}',
    f"{P}.ems": b'{"x": 2}',
    f"{P}.ev_write": b'{"w": 3}',
    f"{P}.ledger": b'{"l": 4}',
    f"{P}.forecast_index": b'{"i": 5}',
    f"{P}.forecast.2030-01": b'{"f": 6}',
}


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@pytest.fixture
def storage(tmp_path: pathlib.Path) -> pathlib.Path:
    for name, raw in FILES.items():
        (tmp_path / name).write_bytes(raw)
    return tmp_path


def _hass(storage: pathlib.Path) -> MagicMock:
    hass = MagicMock()
    hass.config.path.return_value = str(storage)

    async def run(fn, *args):
        return fn(*args)

    hass.async_add_executor_job = run
    return hass


def test_backup_sha_equals_source_and_marker_for_every_file(storage) -> None:
    sha = sm.backup_sources(storage, ENTRY)
    assert set(sha) == set(FILES)
    assert f"{P}.ev_write" in sha
    marker = sm.build_marker(sha, "1.2.3", NOW)
    for name, raw in FILES.items():
        bak = storage / (name + sm.BACKUP_SUFFIX)
        assert _sha(bak.read_bytes()) == _sha(raw) == marker["source_sha256"][name]
    assert marker["fresh_install"] is False
    assert marker["counts"] == {"files": 6}
    assert marker["steps"] == ["backup"]


def test_existing_backup_is_never_replaced(storage) -> None:
    sm.backup_sources(storage, ENTRY)
    (storage / f"{P}.ems").write_bytes(b'{"x": 99}')
    sha = sm.backup_sources(storage, ENTRY)
    assert (storage / f"{P}.ems{sm.BACKUP_SUFFIX}").read_bytes() == FILES[f"{P}.ems"]
    assert sha[f"{P}.ems"] == _sha(FILES[f"{P}.ems"])


def test_empty_install_writes_no_backup_and_states_fresh(tmp_path) -> None:
    sha = sm.backup_sources(tmp_path, ENTRY)
    assert sha == {}
    assert list(tmp_path.iterdir()) == []
    marker = sm.build_marker(sha, "1.2.3", NOW)
    assert marker["fresh_install"] is True
    assert marker["source_sha256"] == {}


async def test_backup_runs_before_any_store_load(storage) -> None:
    calls: list[str] = []
    real = sm.backup_sources

    def spy_backup(*a):
        calls.append("backup")
        return real(*a)

    async def spy_load(self):
        calls.append("load")
        return None

    with (
        patch.object(sm, "backup_sources", spy_backup),
        patch.object(sm.Store, "async_load", spy_load),
        patch.object(sm.Store, "async_save", AsyncMock()),
    ):
        marker = await sm.async_backup_and_mark(_hass(storage), ENTRY, "1.2.3", NOW)
    assert calls == ["backup", "load"]
    assert marker["source_sha256"][f"{P}.ev_write"] == _sha(FILES[f"{P}.ev_write"])


async def test_existing_marker_is_returned_not_replaced(storage) -> None:
    saved = AsyncMock()
    done = {"steps": ["backup", "complete"], "layout": 1}
    with (
        patch.object(sm.Store, "async_load", AsyncMock(return_value=done)),
        patch.object(sm.Store, "async_save", saved),
    ):
        got = await sm.async_backup_and_mark(_hass(storage), ENTRY, "1.2.3", NOW)
    assert got is done
    assert sm.is_complete(got)
    saved.assert_not_called()


async def test_mark_complete_adds_step_once(storage) -> None:
    marker = {"steps": ["backup"]}
    saved = AsyncMock()
    with (
        patch.object(sm.Store, "async_load", AsyncMock(return_value=marker)),
        patch.object(sm.Store, "async_save", saved),
    ):
        await sm.async_mark_complete(_hass(storage), ENTRY)
        assert sm.is_complete(marker)
        await sm.async_mark_complete(_hass(storage), ENTRY)
    saved.assert_called_once()


async def test_remove_deletes_marker_backups_and_new_stores(storage) -> None:
    sm.backup_sources(storage, ENTRY)
    new = [k.format(entry_id=ENTRY) for k in sm.NEW_STORE_KEYS]
    new.append(sm.MIGRATION_STORAGE_KEY.format(entry_id=ENTRY))
    other = storage / "alpha_ems_manager.other.ems.beta59.bak"
    other.write_bytes(b"x")
    for n in new:
        (storage / n).write_bytes(b"{}")
    removed = await sm.async_remove_migration_files(_hass(storage), ENTRY)
    assert set(new) <= set(removed)
    assert not [
        p
        for p in storage.iterdir()
        if p.name.endswith(sm.BACKUP_SUFFIX) and ENTRY in p.name
    ]
    assert other.exists()
    for name in FILES:  # live old files are not touched here
        assert (storage / name).exists()


def test_migration_module_is_not_wired_into_the_integration() -> None:
    root = pathlib.Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    names = (
        "storage_migration",
        "async_backup_and_mark",
        "backup_sources",
        "remove_migration_files",
        "async_mark_complete",
    )
    users = [
        p.name for p in root.rglob("*.py") if any(n in p.read_text() for n in names)
    ]
    assert users == ["storage_migration.py"]
