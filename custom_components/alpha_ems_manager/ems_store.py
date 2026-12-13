"""Separate persistent store for the EMS-NG learned forecast parameters.

Lives in its own ``.storage`` file so the legacy learning and forecast-history
documents can neither be corrupted by, nor need a migration for, the EMS-NG
state.

A failing load (corrupt JSON, a newer unknown version, a migration error) logs
one warning, returns an empty state and puts the store in read-only mode for
this run: later saves are no-ops, so the file on disk is never overwritten by
an empty state and stays available for a fixed version or manual inspection.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    AIRCO_WRITE_STORAGE_KEY,
    BOILER_WRITE_STORAGE_KEY,
    EMS_STORAGE_KEY,
    EMS_STORE_SAVE_DELAY,
    EV_WRITE_STORAGE_KEY,
    OUTAGE_APPROVAL_STORAGE_KEY,
    STORAGE_VERSION_EMS,
)
from .ems.forecast.state import LearnedState

_LOGGER = logging.getLogger(__name__)


class EmsLearnedStore:
    """Load, save and remove the EMS-NG learned state of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            EMS_STORAGE_KEY.format(entry_id=entry_id),
        )
        self._read_only = False
        self._pending: LearnedState | None = None

    @property
    def read_only(self) -> bool:
        """Whether a failed load disabled writes for this run."""
        return self._read_only

    async def async_load(self) -> LearnedState:
        """Return the stored state, or an empty one when absent or unreadable."""
        try:
            raw = await self._store.async_load()
            if raw is None:
                return LearnedState()
            return LearnedState.from_dict(raw)
        except Exception as err:
            self._read_only = True
            _LOGGER.warning(
                "EMS learned-parameter store could not be read (%s: %s); "
                "starting empty and leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return LearnedState()

    def async_save(self, state: LearnedState) -> None:
        """Schedule a delayed save of ``state`` (no-op in read-only mode)."""
        if self._read_only:
            return
        self._pending = state
        self._store.async_delay_save(self._data_to_save, EMS_STORE_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write a pending state immediately (used on unload)."""
        pending, self._pending = self._pending, None
        if pending is None or self._read_only:
            return
        await self._store.async_save(pending.to_dict())

    async def async_remove(self) -> None:
        """Delete the stored file and drop anything pending."""
        self._pending = None
        await self._store.async_remove()

    def _data_to_save(self) -> dict[str, Any]:
        pending = self._pending
        self._pending = None
        return (pending or LearnedState()).to_dict()


class EvWriteStore:
    """The last written EV charger limit and its time, kept across restarts.

    Its own ``.storage`` file. A failed load starts empty.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            EV_WRITE_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        """Return the stored entry, or an empty dict when absent or unreadable."""
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "EV write store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return {}
        return raw if isinstance(raw, dict) else {}

    async def async_save(self, data: dict[str, Any]) -> None:
        """Write ``data`` (the entry of ``EvWriteState.snapshot``) now."""
        await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()


class OutageApprovalStore:
    """The owner's "private simulation approved" flag for outage auto control.

    Its own ``.storage`` file. Only the options form saves it. A failed or
    malformed load reads as not approved.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            OUTAGE_APPROVAL_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        """Return the approval flags and the failsafe latch; not approved on error.

        Keys: ``simulation_approved``, ``approved_at``, ``shadow_forced``.
        """
        empty: dict[str, Any] = {
            "simulation_approved": False,
            "approved_at": None,
            "shadow_forced": False,
        }
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Outage approval store could not be read (%s); not approved",
                type(err).__name__,
            )
            return empty
        if not isinstance(raw, dict):
            return empty
        approved = raw.get("simulation_approved") is True
        at = raw.get("approved_at")
        return {
            "simulation_approved": approved,
            "approved_at": at if approved and isinstance(at, str) else None,
            "shadow_forced": raw.get("shadow_forced") is True,
        }

    async def async_save(self, data: dict[str, Any]) -> None:
        """Merge ``data`` into the stored dict and write it now.

        Load-update-save: only the given keys change, so approving the simulation
        keeps ``shadow_forced`` and a failsafe trip keeps the approval.
        """
        try:
            raw = await self._store.async_load()
        except Exception:
            raw = None
        merged = dict(raw) if isinstance(raw, dict) else {}
        merged.update(data)
        await self._store.async_save(merged)

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()


class BoilerWriteStore:
    """The last written boiler setpoint and its time, kept across restarts.

    Its own ``.storage`` file. A failed load starts empty.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            BOILER_WRITE_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        """Return the stored entry, or an empty dict when absent or unreadable."""
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Boiler write store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return {}
        return raw if isinstance(raw, dict) else {}

    async def async_save(self, data: dict[str, Any]) -> None:
        """Write ``data`` (the entry of ``BoilerWriteState.snapshot``) now."""
        await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()


class AircoWriteStore:
    """The last written airco setpoint and its time, kept across restarts.

    Its own ``.storage`` file. A failed load starts empty.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            AIRCO_WRITE_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        """Return the stored entry, or an empty dict when absent or unreadable."""
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Airco write store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return {}
        return raw if isinstance(raw, dict) else {}

    async def async_save(self, data: dict[str, Any]) -> None:
        """Write ``data`` (the entry of ``AircoWriteState.snapshot``) now."""
        await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()
