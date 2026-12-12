"""Opt-in remote fetch of the public supplier registry (default off).

With ``registry_remote_update`` off nothing here runs: no session is taken and
no request is made. With it on, one attempt per day downloads the small index
and the data file (HTTPS, allow-listed host, timeout, size cap), validates the
file with ``update_check.validate_update`` and caches an accepted candidate in
its own store. A cached candidate is never applied silently: it only raises the
repair notice that points to the existing confirmation on the economics page.
Any failure logs once and leaves the bundled registry in place.
"""

from __future__ import annotations

import asyncio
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
from .registry import Registry, load_bundled
from .update_check import (
    MAX_UPDATE_BYTES,
    UpdateResult,
    is_allowed_url,
    validate_update,
)

_LOGGER = logging.getLogger(__name__)

FETCH_TIMEOUT_S = 15
MAX_INDEX_BYTES = 4 * 1024
CHECK_INTERVAL = timedelta(days=1)
ISSUE_ID = "registry_update_available"


class RegistryCache:
    """Own ``.storage`` file holding the last validated candidate (not applied)."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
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
    if state.get("candidate_version") == version:
        return False
    await cache.async_save(
        {
            **state,
            "candidate_version": version,
            "candidate": json.loads(raw.decode("utf-8")),
            "fetched_at": stamp.isoformat(),
        }
    )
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
