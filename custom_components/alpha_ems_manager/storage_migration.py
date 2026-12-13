"""Migration backup and marker document.

Before any ``Store`` load of the old ``.storage`` files, the raw bytes of
``.learning``, ``.ems``, ``.ev_write``, ``.ledger``, ``.forecast_index`` and
``.forecast.*`` are copied to ``<file>.beta59.bak`` in an executor job. The
sha256 over the raw bytes goes into the marker document
``<domain>.<entry>.migration``. A backup that exists is never replaced, so the
sha256 and the backup always describe the original bytes. ``.ev_write`` is
backed up and hashed like the others although it is never migrated.

The step engine (:func:`async_run_migration_steps`) then converts the backed-up
documents, one step at a time: each step writes its target documents (whole,
atomic) and only then sets its flag in the marker. A restart repeats a step
without a flag in full and, because every converter is pure, rewrites the same
bytes. The old files are only read (from their ``.beta59.bak`` copies), never
saved. A source that cannot be parsed gives ``skipped:corrupt`` for the steps
that need it; a source written by a newer version refuses the whole run before
any target is written. The marker ends at ``state == "steps_done"``; the
``complete`` step stays separate.

Verification (:func:`verify_migration`, :func:`async_verify_migration`) compares
the old documents with the new stores and sets ``verified`` or ``failed``; after
``failed`` only the verification repeats, never the steps.

``async_setup_entry`` starts :func:`async_activate_storage` in a background
task unless the marker is ``rolled_back``, ``refused``, complete or verified.
:func:`async_rollback_storage` sets ``rolled_back`` and drops ``verified``; the
marker is saved, so a restart keeps the old layout as the source.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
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
    LEDGER_STORAGE_VERSION,
    RUNTIME_STORAGE_KEY,
    STORAGE_KEY_TEMPLATE,
    STORAGE_VERSION,
    STORAGE_VERSION_EMS,
)
from .ems.forecast.state import LearnedState, UnsupportedVersion
from .ems_flow_store import NET_RETURN_STORAGE_KEY, NET_RETURN_STORAGE_VERSION
from .storage_layout import convert_learning, convert_ledger, convert_runtime

BACKUP_SUFFIX = ".beta59.bak"
MIGRATION_STORAGE_KEY = f"{DOMAIN}.{{entry_id}}.migration"
MIGRATION_STORAGE_VERSION = 1
MARKER_LAYOUT = 1
_LOGGER = logging.getLogger(__name__)

STEP_BACKUP = "backup"
STEP_COMPLETE = "complete"
#: Stores the new layout adds; removed together with the marker and backups.
S1_PARTITION_KEY = f"{DOMAIN}.{{entry_id}}.learning.{{month}}"
LEARNED_CARRY_KEY = f"{DOMAIN}.{{entry_id}}.learned"
NEW_STORE_KEYS = (
    RUNTIME_STORAGE_KEY,
    NET_RETURN_STORAGE_KEY,
    LEARNED_CARRY_KEY,
)
STEP_S1 = "s1"
STEP_S2 = "s2"
STEP_S5 = "s5"
STEP_RUNTIME = "runtime"
STEP_LEARNED = "learned"
#: The conversion steps in run order.
CONVERSION_STEPS = (STEP_S1, STEP_S2, STEP_S5, STEP_RUNTIME, STEP_LEARNED)
STATE_STEPS_DONE = "steps_done"
STATE_REFUSED = "refused:newer_than_known"
STATE_FAILED = "failed"
STATE_ROLLED_BACK = "rolled_back"
STEP_VERIFIED = "verified"
#: One tolerance for every kWh / EUR comparison of the verification.
VERIFY_TOLERANCE = 1e-4
CHECK_DAYS = "days"
CHECK_KWH = "kwh"
CHECK_SEALED = "sealed"
CHECK_BF = "bf"
SKIPPED_CORRUPT = "skipped:corrupt"
#: Old document -> (file suffix, newest major version this code reads).
_SOURCES = {
    "learning": ("learning", STORAGE_VERSION),
    "ems": ("ems", STORAGE_VERSION_EMS),
    "ledger": ("ledger", LEDGER_STORAGE_VERSION),
}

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


def is_steps_done(marker: Any) -> bool:
    """True once every conversion step has its flag and the state says so."""
    return isinstance(marker, dict) and marker.get("state") == STATE_STEPS_DONE


def is_complete(marker: Any) -> bool:
    """True once the marker records the complete step: never migrate again."""
    return isinstance(marker, dict) and STEP_COMPLETE in marker.get("steps", ())


def is_verified(marker: Any) -> bool:
    """True only for a verified migration that did not fail: readers may switch."""
    return (
        isinstance(marker, dict)
        and STEP_VERIFIED in marker.get("steps", ())
        and marker.get("state") not in (STATE_FAILED, STATE_ROLLED_BACK)
    )


def is_refused(marker: Any) -> bool:
    """True for a marker refused because a source is newer than known."""
    return isinstance(marker, dict) and marker.get("state") == STATE_REFUSED


def is_failed(marker: Any) -> bool:
    """True after a failed verification: the old paths stay the source."""
    return isinstance(marker, dict) and marker.get("state") == STATE_FAILED


def is_rolled_back(marker: Any) -> bool:
    """True after a rollback: the old layout is the source again."""
    return isinstance(marker, dict) and marker.get("state") == STATE_ROLLED_BACK


def _marker_store(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(
        hass,
        MIGRATION_STORAGE_VERSION,
        MIGRATION_STORAGE_KEY.format(entry_id=entry_id),
    )


async def async_load_marker(
    hass: HomeAssistant, entry_id: str
) -> dict[str, Any] | None:
    """Return the stored migration marker, or None. Read-only: writes nothing."""
    marker = await _marker_store(hass, entry_id).async_load()
    return marker if isinstance(marker, dict) else None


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


async def async_remove_marker(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the migration marker store of a removed entry."""
    await _marker_store(hass, entry_id).async_remove()


async def async_remove_migration_files(hass: HomeAssistant, entry_id: str) -> list[str]:
    """Executor wrapper of :func:`remove_migration_files`."""
    storage_dir = Path(hass.config.path(".storage"))
    return await hass.async_add_executor_job(
        remove_migration_files, storage_dir, entry_id
    )


def _read_envelope(storage_dir: Path, entry_id: str, kind: str) -> Any:
    """Return the ``data`` of one backed-up old document, or a skip/refuse reason.

    ``{}`` when the document does not exist (nothing to convert).
    """
    suffix, known = _SOURCES[kind]
    path = storage_dir / f"{DOMAIN}.{entry_id}.{suffix}{BACKUP_SUFFIX}"
    if not path.is_file():
        return {}
    try:
        envelope = json.loads(path.read_bytes())
        version, data = envelope["version"], envelope["data"]
    except (ValueError, KeyError, TypeError):
        return SKIPPED_CORRUPT
    if isinstance(version, bool) or not isinstance(version, int):
        return SKIPPED_CORRUPT
    if version > known:
        return STATE_REFUSED
    return data if isinstance(data, dict) else SKIPPED_CORRUPT


def read_sources(storage_dir: Path, entry_id: str) -> dict[str, Any]:
    """Read the old documents from their backups (a pure read, nothing saved)."""
    return {k: _read_envelope(storage_dir, entry_id, k) for k in _SOURCES}


def _unusable(*docs: Any) -> bool:
    return any(isinstance(d, str) for d in docs)


def step_s1(learning: Any, entry_id: str) -> dict[str, Any] | str:
    """S1: one partition per month of the old ``.learning`` days."""
    if _unusable(learning):
        return SKIPPED_CORRUPT
    if not learning:
        return {}
    return {
        S1_PARTITION_KEY.format(entry_id=entry_id, month=month): part
        for month, part in convert_learning(learning)["s1"].items()
    }


def step_s2(learning: Any, entry_id: str) -> dict[str, Any] | str:
    """S2: per-day totals and the carried ``sealed`` block (net-return ``daily``)."""
    if _unusable(learning):
        return SKIPPED_CORRUPT
    if not learning:
        return {}
    s2 = convert_learning(learning)["s2"]
    daily: dict[str, Any] = {"days": s2["days"]}
    if "sealed" in s2:
        daily["sealed"] = {
            **s2["sealed"],
            "bf": {d: r["bf"] for d, r in s2["days"].items() if "bf" in r},
        }
    return {NET_RETURN_STORAGE_KEY.format(entry_id=entry_id): {"daily": daily}}


def step_s5(ledger: Any, entry_id: str) -> dict[str, Any] | str:
    """S5: ``lp`` and ``baseline`` week aggregates (net-return ``daily``)."""
    if _unusable(ledger):
        return SKIPPED_CORRUPT
    if not ledger:
        return {}
    weeks = convert_ledger(ledger)
    return {
        NET_RETURN_STORAGE_KEY.format(entry_id=entry_id): {"daily": {"weeks": weeks}}
    }


def step_runtime(learning: Any, ledger: Any, entry_id: str) -> dict[str, Any] | str:
    """Runtime document: balance, open integration, execution and cursors."""
    if _unusable(learning, ledger):
        return SKIPPED_CORRUPT
    if not learning and not ledger:
        return {}
    return {
        RUNTIME_STORAGE_KEY.format(entry_id=entry_id): convert_runtime(learning, ledger)
    }


def step_learned(ems: Any, entry_id: str) -> dict[str, Any] | str:
    """Learned-state carry-over; the state keeps version 3, ``extra`` carries."""
    if _unusable(ems):
        return SKIPPED_CORRUPT
    if not ems:
        return {}
    try:
        carried = LearnedState.from_dict(ems).to_dict()
    except UnsupportedVersion:
        return STATE_REFUSED
    except ValueError:
        return SKIPPED_CORRUPT
    return {LEARNED_CARRY_KEY.format(entry_id=entry_id): carried}


def plan_steps(sources: dict[str, Any], entry_id: str) -> dict[str, Any]:
    """Pure: ``{step: {storage key: document} | skip/refuse reason}``."""
    learning, ems, ledger = sources["learning"], sources["ems"], sources["ledger"]
    return {
        STEP_S1: step_s1(learning, entry_id),
        STEP_S2: step_s2(learning, entry_id),
        STEP_S5: step_s5(ledger, entry_id),
        STEP_RUNTIME: step_runtime(learning, ledger, entry_id),
        STEP_LEARNED: step_learned(ems, entry_id),
    }


async def _async_save_target(hass: HomeAssistant, key: str, data: Any) -> None:
    """Write one target document whole and atomically."""
    await Store(hass, 1, key, atomic_writes=True).async_save(data)


async def _async_write_target(
    hass: HomeAssistant, entry_id: str, key: str, document: Any
) -> None:
    if key == NET_RETURN_STORAGE_KEY.format(entry_id=entry_id):
        # The net-return document is shared with the accumulator: only the
        # keys of this step in ``daily`` are replaced, the rest is kept.
        existing = await Store(hass, NET_RETURN_STORAGE_VERSION, key).async_load()
        merged: dict[str, Any] = (
            copy.deepcopy(existing) if isinstance(existing, dict) else {}
        )
        merged["version"] = NET_RETURN_STORAGE_VERSION
        daily = merged.get("daily")
        merged["daily"] = {
            **(daily if isinstance(daily, dict) else {}),
            **document["daily"],
        }
        document = merged
    await _async_save_target(hass, key, document)


async def async_run_migration_steps(
    hass: HomeAssistant, entry_id: str, version: str, now: datetime
) -> dict[str, Any]:
    """Back up, then run the conversion steps; return the marker.

    Passive: nothing calls this at runtime. A marker at ``steps_done`` comes
    back untouched, so a re-run changes no bytes. A step without a flag is
    repeated whole. A newer source refuses before any target is written.
    """
    marker = await async_backup_and_mark(hass, entry_id, version, now)
    if is_steps_done(marker) or is_complete(marker) or is_failed(marker):
        return marker  # after ``failed`` only the verification is repeated
    storage_dir = Path(hass.config.path(".storage"))
    sources = await hass.async_add_executor_job(read_sources, storage_dir, entry_id)
    plan = plan_steps(sources, entry_id)
    if STATE_REFUSED in [*sources.values(), *plan.values()]:
        marker["state"] = STATE_REFUSED
        await _async_save_marker(hass, entry_id, marker)
        return marker
    marker.pop("state", None)
    for step in CONVERSION_STEPS:
        if step in marker["steps"]:
            continue
        result = plan[step]
        if isinstance(result, str):
            marker.setdefault("skipped", {})[step] = result
        else:
            for key, document in result.items():
                await _async_write_target(hass, entry_id, key, document)
        marker["steps"] = [*marker["steps"], step]
        await _async_save_marker(hass, entry_id, marker)
    marker["state"] = STATE_STEPS_DONE
    await _async_save_marker(hass, entry_id, marker)
    return marker


_TOTALS = (("load", "m"), ("pv", "p"), ("import", "gi"), ("export", "gx"))


def _close(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) <= VERIFY_TOLERANCE
    except (TypeError, ValueError):
        return False


def _sum(series: Any, rounded: bool = False) -> float:
    if not isinstance(series, (list, tuple)):
        return 0.0
    return sum(
        round(v, 4) if rounded else v
        for v in series
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    )


def _bf_value(record: Any) -> float:
    bf = record.get("bf") if isinstance(record, dict) else None
    v = bf.get("v") if isinstance(bf, dict) else None
    return float(v) if isinstance(v, (int, float)) else 0.0


def verify_migration(learning: Any, daily: Any, partitions: Any) -> list[str]:
    """Pure: compare the old ``.learning`` data with the new stores.

    ``daily`` is the net-return ``daily`` section, ``partitions`` maps a month
    to its S1 partition. Returns the names of the failing checks (``days``,
    ``kwh``, ``sealed``, ``bf``); an empty list is a pass.
    """
    old_days = learning.get("days") if isinstance(learning, dict) else None
    old_days = old_days if isinstance(old_days, dict) else {}
    daily = daily if isinstance(daily, dict) else {}
    new_days = daily.get("days") if isinstance(daily.get("days"), dict) else {}
    s1_days: dict[str, Any] = {}
    for part in (partitions or {}).values():
        if isinstance(part, dict) and isinstance(part.get("days"), dict):
            s1_days.update(part["days"])
    failed: list[str] = []
    if set(old_days) != set(new_days) or set(old_days) != set(s1_days):
        failed.append(CHECK_DAYS)
    kwh_ok = True
    for day, record in old_days.items():
        tot = (new_days.get(day) or {}).get("tot")
        s1 = s1_days.get(day) or {}
        for name, key in _TOTALS:
            if not isinstance(tot, dict) or not _close(
                _sum(record.get(key)), tot.get(name)
            ):
                kwh_ok = False
            if key in record and not _close(
                _sum(record.get(key), rounded=True), _sum(s1.get(key))
            ):
                kwh_ok = False
    if not kwh_ok:
        failed.append(CHECK_KWH)
    old_sealed = learning.get("sealed") if isinstance(learning, dict) else None
    new_sealed = daily.get("sealed")
    if isinstance(old_sealed, dict):
        ok = isinstance(new_sealed, dict)
        if ok:
            ok = (
                _close(old_sealed.get("eur"), new_sealed.get("eur"))
                and old_sealed.get("through") == new_sealed.get("through")
                and _close(old_sealed.get("days"), new_sealed.get("days"))
            )
        if not ok:
            failed.append(CHECK_SEALED)
    elif new_sealed is not None:
        failed.append(CHECK_SEALED)
    old_bf = sum(_bf_value(r) for r in old_days.values())
    new_bf = sum(_bf_value(r) for r in new_days.values())
    bf_ok = _close(old_bf, new_bf)
    if isinstance(new_sealed, dict) and isinstance(new_sealed.get("bf"), dict):
        sealed_bf = sum(_bf_value({"bf": r}) for r in new_sealed["bf"].values())
        bf_ok = bf_ok and _close(old_bf, sealed_bf)
    if not bf_ok:
        failed.append(CHECK_BF)
    return failed


async def async_verify_migration(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    """Verify a ``steps_done`` (or ``failed``) marker; never runs a step.

    A pass adds ``verified`` and clears an earlier failure; a mismatch sets
    ``state == "failed"`` and names the checks in ``counts["failed_checks"]``.
    The ``.beta59.bak`` backups and the old files are never touched. Passive.
    """
    marker = await _marker_store(hass, entry_id).async_load()
    if not isinstance(marker, dict):
        return {}
    if not (is_steps_done(marker) or is_failed(marker)) or is_complete(marker):
        return marker
    if STEP_VERIFIED in marker["steps"] and not is_failed(marker):
        return marker
    storage_dir = Path(hass.config.path(".storage"))
    sources = await hass.async_add_executor_job(read_sources, storage_dir, entry_id)
    learning = sources["learning"]
    if isinstance(learning, str):  # corrupt or newer: nothing can be verified
        failed = [CHECK_DAYS]
    else:
        net = await Store(
            hass,
            NET_RETURN_STORAGE_VERSION,
            NET_RETURN_STORAGE_KEY.format(entry_id=entry_id),
        ).async_load()
        daily = net.get("daily") if isinstance(net, dict) else {}
        months = sorted({d[:7] for d in (learning.get("days") or {})})
        parts = {
            m: await Store(
                hass, 1, S1_PARTITION_KEY.format(entry_id=entry_id, month=m)
            ).async_load()
            for m in months
        }
        failed = verify_migration(learning, daily, parts)
    counts = {k: v for k, v in marker.get("counts", {}).items() if k != "failed_checks"}
    if failed:
        marker["state"] = STATE_FAILED
        counts["failed_checks"] = failed
        marker["steps"] = [s for s in marker["steps"] if s != STEP_VERIFIED]
    else:
        marker["state"] = STATE_STEPS_DONE
        marker["steps"] = [*marker["steps"], STEP_VERIFIED]
    marker["counts"] = counts
    await _async_save_marker(hass, entry_id, marker)
    return marker


STATE_ERROR = "error"
STATE_VERIFIED = "verified"


async def async_rollback_storage(
    hass: HomeAssistant, entry_id: str
) -> dict[str, Any] | None:
    """Make the old layout the source again; return the saved marker.

    Sets ``state == "rolled_back"`` and removes ``verified`` from ``steps``.
    Every old and new file and every backup stays. Idempotent. The marker is
    saved, so the rollback survives a restart. Not a service: no caller yet
    besides tests and an explicit helper call.
    """
    marker = await _marker_store(hass, entry_id).async_load()
    if not isinstance(marker, dict):
        return None
    marker = dict(marker)
    marker["state"] = STATE_ROLLED_BACK
    marker["steps"] = [s for s in marker.get("steps", ()) if s != STEP_VERIFIED]
    await _async_save_marker(hass, entry_id, marker)
    return marker


def needs_activation(marker: Any) -> bool:
    """True when setup should start the activation in the background.

    Absent, ``steps_done``, ``failed`` or a marker without ``verified`` need it.
    ``rolled_back``, ``refused`` and verified or complete markers never do, so a
    restart cannot undo a rollback.
    """
    if marker is None:
        return True
    if not isinstance(marker, dict):
        return False
    if is_rolled_back(marker) or is_refused(marker) or is_complete(marker):
        return False
    return not is_verified(marker)


async def async_activate_storage(
    hass: HomeAssistant, entry_id: str, version: str, now: datetime
) -> dict[str, Any]:
    """Back up, run the steps, then verify; return ``{state, failed_checks}``.

    ``state`` is ``verified``, ``failed``, ``refused``, ``complete`` or
    ``error``. A refused, complete or already verified marker is returned
    without further work, so a repeat writes nothing. An exception is logged
    and reported as ``error``; the marker stays as saved (no ``verified``
    step), so a half-done migration never reads as active. Setup starts it in a
    background task; on a ``rolled_back`` marker an explicit call re-verifies
    and activates again.
    """
    try:
        marker = await async_run_migration_steps(hass, entry_id, version, now)
        if not (is_refused(marker) or is_complete(marker) or is_verified(marker)):
            marker = await async_verify_migration(hass, entry_id)
    except Exception as err:
        _LOGGER.warning("Storage activation interrupted: %s", err)
        return {"state": STATE_ERROR, "failed_checks": []}
    if is_refused(marker):
        state = "refused"
    elif is_complete(marker):
        state = "complete"
    elif is_verified(marker):
        state = STATE_VERIFIED
    elif is_failed(marker):
        state = STATE_FAILED
    else:
        state = STATE_ERROR
    failed = list((marker.get("counts") or {}).get("failed_checks") or [])
    return {"state": state, "failed_checks": failed}
