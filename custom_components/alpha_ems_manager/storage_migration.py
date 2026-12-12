"""Migration backup and marker document (passive).

Before any ``Store`` load of the old ``.storage`` files, the raw bytes of
``.learning``, ``.ems``, ``.ev_write``, ``.ledger``, ``.forecast_index`` and
``.forecast.*`` are copied to ``<file>.beta59.bak`` in an executor job. The
sha256 over the raw bytes goes into the marker document
``<domain>.<entry>.migration``. A backup that exists is never replaced, so the
sha256 and the backup always describe the original bytes. ``.ev_write`` is
backed up and hashed like the others although it is never migrated.

This module is not wired into the integration: ``async_setup_entry`` and
``async_remove_entry`` do not call it and the migration stays off. Wiring it is
a named follow-up; a half-finished migration must never be active.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DOMAIN,
    EMS_STORAGE_KEY,
    EV_WRITE_STORAGE_KEY,
    FORECAST_INDEX_KEY_TEMPLATE,
    FORECAST_MONTH_KEY_TEMPLATE,
    LEDGER_STORAGE_KEY,
    RUNTIME_STORAGE_KEY,
    STORAGE_KEY_TEMPLATE,
)

BACKUP_SUFFIX = ".beta59.bak"
MIGRATION_STORAGE_KEY = f"{DOMAIN}.{{entry_id}}.migration"
MIGRATION_STORAGE_VERSION = 1
MARKER_LAYOUT = 1
STEP_BACKUP = "backup"
STEP_COMPLETE = "complete"
#: Stores the new layout adds; removed together with the marker and backups.
NEW_STORE_KEYS = (
    RUNTIME_STORAGE_KEY,
    "alpha_ems_manager.net_return.{entry_id}",
)

_FIXED_KEYS = (
    STORAGE_KEY_TEMPLATE,
    EMS_STORAGE_KEY,
    EV_WRITE_STORAGE_KEY,
    LEDGER_STORAGE_KEY,
    FORECAST_INDEX_KEY_TEMPLATE,
)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def source_files(storage_dir: Path, entry_id: str) -> list[Path]:
    """Existing old-layout ``.storage`` files of one entry, sorted by name."""
    names = [key.format(entry_id=entry_id) for key in _FIXED_KEYS]
    found = [storage_dir / n for n in names if (storage_dir / n).is_file()]
    prefix = FORECAST_MONTH_KEY_TEMPLATE.format(entry_id=entry_id, month="")
    found += [
        p
        for p in storage_dir.glob(f"{prefix}*")
        if p.is_file() and not p.name.endswith(BACKUP_SUFFIX)
    ]
    return sorted(found, key=lambda p: p.name)


def backup_sources(storage_dir: Path, entry_id: str) -> dict[str, str]:
    """Copy raw bytes to ``.beta59.bak`` and return ``{file name: sha256}``.

    An existing backup is kept and its bytes are hashed, so a second run never
    replaces the original.
    """
    result: dict[str, str] = {}
    for src in source_files(storage_dir, entry_id):
        dest = src.with_name(src.name + BACKUP_SUFFIX)
        if not dest.exists():
            raw = src.read_bytes()
            tmp = src.with_name(src.name + BACKUP_SUFFIX + ".tmp")
            tmp.write_bytes(raw)
            if dest.exists():
                tmp.unlink()
            else:
                os.replace(tmp, dest)
        result[src.name] = _sha256(dest.read_bytes())
    return result


def build_marker(
    source_sha256: dict[str, str], version: str, started_at: datetime
) -> dict[str, Any]:
    """Marker document; an empty source set states a fresh install."""
    return {
        "layout": MARKER_LAYOUT,
        "source_integration_version": version,
        "started_at": started_at.isoformat(),
        "fresh_install": not source_sha256,
        "steps": [STEP_BACKUP],
        "counts": {"files": len(source_sha256)},
        "source_sha256": dict(source_sha256),
    }


def is_complete(marker: Any) -> bool:
    """True once the marker records the complete step: never migrate again."""
    return isinstance(marker, dict) and STEP_COMPLETE in marker.get("steps", ())


def _marker_store(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(
        hass,
        MIGRATION_STORAGE_VERSION,
        MIGRATION_STORAGE_KEY.format(entry_id=entry_id),
    )


async def _async_save_marker(
    hass: HomeAssistant, entry_id: str, marker: dict[str, Any]
) -> None:
    await _marker_store(hass, entry_id).async_save(marker)


async def async_backup_and_mark(
    hass: HomeAssistant, entry_id: str, version: str, now: datetime
) -> dict[str, Any]:
    """Back up the raw files first, then write or return the marker.

    The executor copy runs before any ``Store`` call of this function. A marker
    that exists is never replaced.
    """
    storage_dir = Path(hass.config.path(".storage"))
    sha = await hass.async_add_executor_job(backup_sources, storage_dir, entry_id)
    existing = await _marker_store(hass, entry_id).async_load()
    if isinstance(existing, dict):
        return existing
    marker = build_marker(sha, version, now)
    await _async_save_marker(hass, entry_id, marker)
    return marker


async def async_mark_complete(hass: HomeAssistant, entry_id: str) -> None:
    """Add the complete step to an existing marker."""
    marker = await _marker_store(hass, entry_id).async_load()
    if not isinstance(marker, dict) or is_complete(marker):
        return
    marker["steps"] = [*marker.get("steps", ()), STEP_COMPLETE]
    await _async_save_marker(hass, entry_id, marker)


def remove_migration_files(storage_dir: Path, entry_id: str) -> list[str]:
    """Delete marker, `.bak` files and the new stores; return the names."""
    names = {MIGRATION_STORAGE_KEY.format(entry_id=entry_id)}
    names |= {k.format(entry_id=entry_id) for k in NEW_STORE_KEYS}
    prefix = f"{DOMAIN}.{entry_id}."
    removed: list[str] = []
    for path in sorted(storage_dir.glob("*")):
        is_backup = path.name.startswith(prefix) and (
            path.name.endswith((BACKUP_SUFFIX, BACKUP_SUFFIX + ".tmp"))
        )
        if path.is_file() and (path.name in names or is_backup):
            path.unlink()
            removed.append(path.name)
    return removed


async def async_remove_migration_files(hass: HomeAssistant, entry_id: str) -> list[str]:
    """Executor wrapper of :func:`remove_migration_files`."""
    storage_dir = Path(hass.config.path(".storage"))
    return await hass.async_add_executor_job(
        remove_migration_files, storage_dir, entry_id
    )
