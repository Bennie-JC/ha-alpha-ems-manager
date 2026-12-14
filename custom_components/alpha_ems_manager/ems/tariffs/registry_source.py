"""Opt-in remote fetch of the public supplier registry (default off).

With ``registry_remote_update`` off nothing here runs: no session is taken and
no request is made. With it on, one attempt per day downloads the small index
and the data file (HTTPS, allow-listed host, timeout, size cap), validates the
file with ``update_check.validate_update`` and caches an accepted candidate in
its own store. An accepted candidate is applied in the same process through
``registry_notice.async_reprime_registry`` and at every later prime
(``load_cached`` re-validates the stored text first). Materially different
profiles still need the existing confirmation on the economics page. Any failure
logs once and leaves the registry in force (the last good one) in place.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ...const import (
    CONF_REGISTRY_REMOTE_UPDATE,
    DEFAULT_REGISTRY_REMOTE_UPDATE,
    DOMAIN,
    REGISTRY_CACHE_STORAGE_KEY,
    REGISTRY_CACHE_STORAGE_VERSION,
    REGISTRY_DATA_URL,
    REGISTRY_INDEX_URL,
)
from .registry import Registry, RegistryState, load_bundled
from .update_check import (
    MAX_UPDATE_BYTES,
    REASON_BAD_HASH,
    REASON_NON_FINITE,
    REASON_NOT_JSON,
    REASON_OVERSIZE,
    REASON_SCHEMA,
    REASON_STALE_VERSION,
    UpdateResult,
    is_allowed_url,
    validate_update,
)

_LOGGER = logging.getLogger(__name__)

FETCH_TIMEOUT_S = 15
MAX_INDEX_BYTES = 4 * 1024
CHECK_INTERVAL = timedelta(days=1)
ISSUE_ID = "registry_update_available"

#: Why a stored candidate is not used. The first two are normal and stay silent;
#: every other code is logged and raises the invalid-registry notice.
CACHE_ABSENT = "cache_absent"
CACHE_STALE = "cache_stale"
CACHE_HASH_MISMATCH = "cache_hash_mismatch"
CACHE_CORRUPT = "cache_corrupt"
CACHE_SCHEMA = "cache_schema"
CACHE_REJECTED = "cache_rejected"
CACHE_SILENT_REASONS = frozenset({CACHE_ABSENT, CACHE_STALE})
CACHE_INVALID_REASONS = frozenset(
    {CACHE_HASH_MISMATCH, CACHE_CORRUPT, CACHE_SCHEMA, CACHE_REJECTED}
)
_VALIDATION_TO_CACHE = {
    REASON_BAD_HASH: CACHE_HASH_MISMATCH,
    REASON_NOT_JSON: CACHE_CORRUPT,
    REASON_NON_FINITE: CACHE_CORRUPT,
    REASON_OVERSIZE: CACHE_CORRUPT,
    REASON_SCHEMA: CACHE_SCHEMA,
    REASON_STALE_VERSION: CACHE_STALE,
}


class RegistryCache:
    """Own ``.storage`` file holding the last validated candidate."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.entry_id = entry_id
        self._store: Store[dict[str, Any]] = Store(
            hass,
            REGISTRY_CACHE_STORAGE_VERSION,
            REGISTRY_CACHE_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        data = await self._store.async_load()
        return data if isinstance(data, dict) else {}

    async def async_save(self, data: dict[str, Any]) -> None:
        await self._store.async_save(data)

    async def async_set_last_applied(self, record: dict[str, Any]) -> None:
        """Merge the last auto-applied period into the record, keeping the rest."""
        await self.async_save({**await self.async_load(), "last_applied": record})


def load_cached(
    record: dict[str, Any], bundled: Registry, today: date
) -> tuple[Registry, RegistryState] | str:
    """Re-validate the stored candidate; the registry and its state, or a reason code.

    Pure apart from hashing and parsing: call it in the executor. The stored
    text is checked against the stored sha256, the schema and the plausibility
    limits, and must carry a ``data_version`` higher than the bundled one. A
    record without stored text (written before applying existed) counts as
    absent.
    """
    raw_text = record.get("candidate_raw")
    digest = record.get("candidate_sha256")
    if not isinstance(raw_text, str) or not isinstance(digest, str):
        return CACHE_ABSENT
    try:
        raw = raw_text.encode("utf-8")
    except UnicodeError:
        return CACHE_CORRUPT
    result = validate_update(raw, digest, bundled, (), today)
    if not result.accepted:
        return _VALIDATION_TO_CACHE.get(result.reason or "", CACHE_REJECTED)
    if record.get("candidate_version") != result.registry.data_version:
        return CACHE_CORRUPT
    return result.registry, RegistryState(source="cached")


def load_cached(
    record: dict[str, Any], bundled: Registry, today: date
) -> tuple[Registry, RegistryState] | str:
    """Re-validate the stored candidate; the registry and its state, or a reason code.

    Pure apart from hashing and parsing: call it in the executor. The stored
    text is checked against the stored sha256, the schema and the plausibility
    limits, and must carry a ``data_version`` higher than the bundled one. A
    record without stored text (written before applying existed) counts as
    absent.
    """
    raw_text = record.get("candidate_raw")
    digest = record.get("candidate_sha256")
    if not isinstance(raw_text, str) or not isinstance(digest, str):
        return CACHE_ABSENT
    try:
        raw = raw_text.encode("utf-8")
    except UnicodeError:
        return CACHE_CORRUPT
    result = validate_update(raw, digest, bundled, (), today)
    if not result.accepted:
        return _VALIDATION_TO_CACHE.get(result.reason or "", CACHE_REJECTED)
    if record.get("candidate_version") != result.registry.data_version:
        return CACHE_CORRUPT
    return result.registry, RegistryState(source="cached")


async def _get_bytes(
    session: aiohttp.ClientSession, url: str, max_bytes: int
) -> bytes | None:
    """GET one allow-listed https URL; ``None`` on any failure or oversize."""
    if not is_allowed_url(url):
        return None
    async with asyncio.timeout(FETCH_TIMEOUT_S):
        async with session.get(
            url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=None)
        ) as resp:
            if resp.status != 200:
                return None
            if resp.content_length is not None and resp.content_length > max_bytes:
                return None
            body = await resp.content.read(max_bytes + 1)
    return body if len(body) <= max_bytes else None


def _parse_index(raw: bytes) -> tuple[int, str] | None:
    try:
        doc = json.loads(raw.decode("utf-8"))
        version, digest = doc["data_version"], doc["sha256"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(version, int) or isinstance(version, bool):
        return None
    if not isinstance(digest, str):
        return None
    return version, digest


async def async_fetch_candidate(
    session: aiohttp.ClientSession,
    bundled: Registry,
    today: date,
    index_url: str = REGISTRY_INDEX_URL,
    data_url: str = REGISTRY_DATA_URL,
) -> tuple[UpdateResult, bytes] | None:
    """Download and validate; ``None`` when nothing usable came back."""
    index = _parse_index(await _get_bytes(session, index_url, MAX_INDEX_BYTES) or b"")
    if index is None:
        return None
    raw = await _get_bytes(session, data_url, MAX_UPDATE_BYTES)
    if raw is None:
        return None
    result = validate_update(raw, index[1], bundled, (), today, url=data_url)
    return result, raw


async def async_check_registry_update(
    hass: HomeAssistant,
    cache: RegistryCache,
    session: aiohttp.ClientSession,
    now: Callable[[], datetime] = dt_util.utcnow,
) -> bool:
    """One attempt per UTC day. True when a validated update was cached."""
    state = await cache.async_load()
    stamp = now()
    if state.get("last_attempt") == stamp.date().isoformat():
        return False
    state["last_attempt"] = stamp.date().isoformat()
    await cache.async_save(state)  # saved first: one attempt a day, even on failure
    try:
        fetched = await async_fetch_candidate(
            session,
            await hass.async_add_executor_job(load_bundled),
            dt_util.as_local(stamp).date(),
        )
    except (TimeoutError, aiohttp.ClientError, OSError) as err:
        _LOGGER.warning("Supplier registry update check failed: %s", err)
        return False
    if fetched is None:
        _LOGGER.warning("Supplier registry update check returned no usable data")
        return False
    result, raw = fetched
    if not result.accepted:
        _LOGGER.warning("Supplier registry update ignored: %s", result.reason)
        return False
    version = result.registry.data_version
    if state.get("candidate_version") == version and state.get("candidate_raw"):
        return False
    # Only a validated candidate ever replaces the record: a failed download or a
    # rejected file returned above and left the last good one on disk.
    await cache.async_save(
        {
            **state,
            "candidate_version": version,
            "candidate": json.loads(raw.decode("utf-8")),
            "candidate_raw": raw.decode("utf-8"),
            "candidate_sha256": hashlib.sha256(raw).hexdigest(),
            "fetched_at": stamp.isoformat(),
        }
    )
    from ...ems_runtime.registry_notice import async_reprime_registry

    await async_reprime_registry(hass, cache.entry_id)
    await _auto_confirm_applied(hass, cache.entry_id)
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_ID,
        translation_placeholders={"version": str(version)},
    )
    return True


async def _auto_confirm_applied(hass: HomeAssistant, entry_id: str) -> None:
    """Auto-confirm unchanged terms of the catalogue that was just applied."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return
    from ...ems_runtime.registry_notice import async_load_registry
    from ...ems_runtime.tariff_auto_confirm import async_auto_confirm

    try:
        await async_auto_confirm(hass, entry, await async_load_registry(hass))
    except OSError as err:
        _LOGGER.warning("Supplier terms auto-confirm skipped: %s", err)


def async_setup_registry_update(hass: HomeAssistant, entry: Any) -> Callable[[], None]:
    """Schedule the daily check when the option is on; returns the unsubscribe.

    Option off (the default): returns at once, no timer, no session, no request.
    """
    if not entry.options.get(
        CONF_REGISTRY_REMOTE_UPDATE, DEFAULT_REGISTRY_REMOTE_UPDATE
    ):
        return lambda: None
    cache = RegistryCache(hass, entry.entry_id)

    async def _run(_now: datetime | None = None) -> None:
        await async_check_registry_update(hass, cache, async_get_clientsession(hass))

    unsub = async_track_time_interval(hass, _run, CHECK_INTERVAL)
    entry.async_create_background_task(hass, _run(), "alpha_ems_registry_update")
    return unsub
