"""Versioned store for the owner's outage configuration.

HA adapter: the only outage module that imports ``homeassistant``. A missing,
corrupt, unknown-version or otherwise invalid file loads as an empty safe policy
(no targets, so nothing is ever selected) and raises ``load_failed`` for the
diagnostics. The store never raises on load.
"""

from __future__ import annotations

import logging
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ...const import DOMAIN
from .policy_schema import (
    KEY_ALLOWED_ACTIONS,
    KEY_BALANCE_PROFILE,
    KEY_ESSENTIAL_CONTROL,
    KEY_KIND,
    KEY_PRIORITY,
    KEY_TARGET_ID,
    KEY_TARGETS,
    OutagePolicy,
    PolicyError,
    from_dict,
    to_dict,
)

_LOGGER = logging.getLogger(__name__)

OUTAGE_STORAGE_KEY: Final = f"{DOMAIN}.{{entry_id}}.outage"
OUTAGE_STORAGE_VERSION: Final = 1
KEY_VERSION: Final = "version"
KEY_POLICY: Final = "policy"
KEY_REGISTER: Final = "register"

_ENVELOPE_KEYS: Final = frozenset({KEY_VERSION, KEY_POLICY, KEY_REGISTER})
_POLICY_KEYS: Final = frozenset({KEY_TARGETS, KEY_BALANCE_PROFILE})
_TARGET_KEYS: Final = frozenset(
    {
        KEY_TARGET_ID,
        KEY_KIND,
        KEY_PRIORITY,
        KEY_ALLOWED_ACTIONS,
        KEY_ESSENTIAL_CONTROL,
    }
)


def _parse(data: Any) -> OutagePolicy:
    """Strictly parse a stored payload; raise PolicyError on anything odd."""
    if not isinstance(data, dict):
        raise PolicyError("stored data must be a mapping")
    if set(data) - _ENVELOPE_KEYS:
        raise PolicyError("unknown keys in stored data")
    if data.get(KEY_VERSION) != OUTAGE_STORAGE_VERSION:
        raise PolicyError(f"unsupported version {data.get(KEY_VERSION)!r}")
    raw = data.get(KEY_POLICY)
    if not isinstance(raw, dict) or set(raw) - _POLICY_KEYS:
        raise PolicyError("stored policy has unknown keys or is not a mapping")
    targets = raw.get(KEY_TARGETS, [])
    if isinstance(targets, list):
        for target in targets:
            if isinstance(target, dict) and set(target) - _TARGET_KEYS:
                raise PolicyError("stored target has unknown keys")
    return from_dict(raw)


class OutageConfigStore:
    """Own ``.storage`` file holding the validated outage policy."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            OUTAGE_STORAGE_VERSION,
            OUTAGE_STORAGE_KEY.format(entry_id=entry_id),
        )
        self.load_failed = False
        self.register_corrupt = False

    async def async_load(self) -> OutagePolicy:
        """Return the stored policy, or an empty one (and flag) on any failure."""
        self.load_failed = False
        try:
            data = await self._store.async_load()
        except Exception as err:  # corrupt JSON, migration refusal, I/O
            _LOGGER.warning("Outage configuration unreadable, using empty: %s", err)
            self.load_failed = True
            return OutagePolicy()
        if data is None:
            return OutagePolicy()
        try:
            return _parse(data)
        except PolicyError as err:
            _LOGGER.warning("Outage configuration invalid, using empty: %s", err)
            self.load_failed = True
            return OutagePolicy()

    async def _async_read_raw(self) -> dict[str, Any]:
        """Return the stored envelope, or an empty mapping when unusable.

        ``register_corrupt`` is set when a file exists but cannot be used.
        """
        self.register_corrupt = False
        try:
            data = await self._store.async_load()
        except Exception:  # corrupt JSON, migration refusal, I/O
            self.register_corrupt = True
            return {}
        if data is None:
            return {}
        if (
            not isinstance(data, dict)
            or data.get(KEY_VERSION) != OUTAGE_STORAGE_VERSION
            or not isinstance(data.get(KEY_REGISTER, []), list)
        ):
            self.register_corrupt = True
            return {}
        return data

    async def async_save(self, policy: OutagePolicy) -> None:
        """Persist a policy (validated again on the way out).

        A stored recovery register is carried over unchanged.
        """
        payload: dict[str, Any] = {
            KEY_VERSION: OUTAGE_STORAGE_VERSION,
            KEY_POLICY: to_dict(policy),
        }
        register = (await self._async_read_raw()).get(KEY_REGISTER)
        if isinstance(register, list):
            payload[KEY_REGISTER] = register
        _parse(payload)
        await self._store.async_save(payload)

    async def async_load_register(self) -> list[dict[str, Any]]:
        """Return the stored recovery register rows; empty on any failure."""
        raw = (await self._async_read_raw()).get(KEY_REGISTER)
        if not isinstance(raw, list):
            return []
        return [row for row in raw if isinstance(row, dict)]

    async def async_save_register(self, rows: list[dict[str, Any]]) -> None:
        """Persist the recovery register rows; the stored policy is kept."""
        stored = await self._async_read_raw()
        policy = stored.get(KEY_POLICY)
        payload: dict[str, Any] = {
            KEY_VERSION: OUTAGE_STORAGE_VERSION,
            KEY_POLICY: policy if isinstance(policy, dict) else to_dict(OutagePolicy()),
            KEY_REGISTER: list(rows),
        }
        _parse(payload)
        await self._store.async_save(payload)
