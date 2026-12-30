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
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    AIRCO_WRITE_STORAGE_KEY,
    BOILER_WRITE_STORAGE_KEY,
    EMS_STORAGE_KEY,
    EMS_STORE_SAVE_DELAY,
    EV_PLAN_STORAGE_KEY,
    EV_SESSIONS_STORAGE_KEY,
    EV_SESSIONS_STORAGE_VERSION,
    EV_WRITE_STORAGE_KEY,
    OUTAGE_APPROVAL_STORAGE_KEY,
    PLAN_EXECUTION_HOLD_STORAGE_KEY,
    ROOM_CONTROL_STORAGE_KEY,
    STORAGE_VERSION_EMS,
)
from .ems.ev.sessions import (
    ChargeSession,
    open_run_from_payload,
    plan_snapshots_from_payload,
    registered_kwh_from_payload,
    sessions_from_payload,
    sessions_to_payload,
    sessions_tracker_from_payload,
)
from .ems.execution.room_block import RoomBlockState, from_payload, to_payload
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


class EvPlanStore:
    """The shadow EV side plan, kept across restarts.

    Its own ``.storage`` file. A failed load starts empty.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            EV_PLAN_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        """Return the stored plan, or an empty dict when absent or unreadable."""
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "EV plan store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return {}
        return raw if isinstance(raw, dict) else {}

    async def async_save(self, data: dict[str, Any]) -> None:
        """Write ``data`` (the runner's EV plan snapshot) now."""
        await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()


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


#: Seconds a leak save waits so several flagged quarters share one write.
PLAN_EXECUTION_HOLD_SAVE_DELAY = 30


class PlanExecutionHoldStore:
    """Flagged hold-leak quarters of the plan-execution trace, kept across restarts.

    Record-only evidence: nothing steers on it. Its own ``.storage`` file; a
    failed load starts empty. Payload: ``{"version": 1, "leaks": {...}}``.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            PLAN_EXECUTION_HOLD_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> dict[str, Any]:
        """Return the stored payload, or an empty dict when absent or unreadable."""
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Plan execution hold store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return {}
        return raw if isinstance(raw, dict) else {}

    def schedule_save(self, data_func: Callable[[], dict[str, Any]]) -> None:
        """Write the payload of ``data_func`` after a short delay (debounced)."""
        self._store.async_delay_save(data_func, PLAN_EXECUTION_HOLD_SAVE_DELAY)

    async def async_save(self, data: dict[str, Any]) -> None:
        """Write ``data`` now (used on unload)."""
        await self._store.async_save(data)

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()


#: Most shadow days kept in the approval store (the newest ones).
MAX_SHADOW_DAYS = 60


def _clean_shadow_days(value: Any) -> list[str]:
    """Sorted distinct valid ISO dates from ``value``, newest ``MAX_SHADOW_DAYS``."""
    if not isinstance(value, (list, tuple)):
        return []
    days: set[str] = set()
    for item in value:
        if isinstance(item, str):
            try:
                days.add(date.fromisoformat(item).isoformat())
            except ValueError:
                continue
    return sorted(days)[-MAX_SHADOW_DAYS:]


def _clean_count(value: Any) -> int:
    """A non-negative int, else 0 (bool and malformed values read as 0)."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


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

        Keys: ``simulation_approved``, ``approved_at``, ``shadow_forced`` and the
        shadow evidence ``shadow_days`` (sorted ISO dates, capped),
        ``shadow_cycles_total`` and ``shadow_safety_hits``. An old file
        without the evidence keys loads as zero evidence.
        """
        empty: dict[str, Any] = {
            "simulation_approved": False,
            "approved_at": None,
            "shadow_forced": False,
            "shadow_days": [],
            "shadow_cycles_total": 0,
            "shadow_safety_hits": 0,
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
            "shadow_days": _clean_shadow_days(raw.get("shadow_days")),
            "shadow_cycles_total": _clean_count(raw.get("shadow_cycles_total")),
            "shadow_safety_hits": _clean_count(raw.get("shadow_safety_hits")),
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
        if "shadow_days" in merged:
            merged["shadow_days"] = _clean_shadow_days(merged["shadow_days"])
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


class RoomControlStore:
    """Manual room blocks and the central switch, kept across restarts.

    Its own ``.storage`` file. Restores only; a failed or corrupt load gives
    an empty state. ``async_save`` runs on each change.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION_EMS,
            ROOM_CONTROL_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def async_load(self) -> RoomBlockState:
        """Return the stored state, or an empty one when absent or unreadable."""
        try:
            raw = await self._store.async_load()
            return from_payload(raw)
        except Exception as err:
            _LOGGER.warning(
                "Room control store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return RoomBlockState()

    async def async_save(self, state: RoomBlockState) -> None:
        """Write ``state`` now."""
        await self._store.async_save(to_payload(state))

    async def async_remove(self) -> None:
        """Delete the stored file."""
        await self._store.async_remove()


class EvSessionStore(Store[dict[str, Any]]):
    """Learned EV charge sessions (bounded, newest kept) in their own file.

    ``EV_SESSIONS_STORAGE_VERSION`` is the layout version. A bare list (the
    shape before the ``sessions`` envelope) is wrapped on load; a bump of the
    version adds its step to ``_async_migrate_func``. The optional window and
    SoC fields of a session are additive: the layout version stays 1 because
    the loader reads a missing key as unknown.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        super().__init__(
            hass,
            EV_SESSIONS_STORAGE_VERSION,
            EV_SESSIONS_STORAGE_KEY.format(entry_id=entry_id),
        )

    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: Any
    ) -> dict[str, Any]:
        # Versions below 1 stored the bare session list.
        return sessions_to_payload(sessions_from_payload(old_data))

    async def async_load_sessions(self) -> list[ChargeSession]:
        """Return the stored sessions; empty when absent or unreadable."""
        try:
            raw = await self.async_load()
        except Exception as err:
            _LOGGER.warning(
                "EV session store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return []
        return sessions_from_payload(raw)

    async def async_load_state(
        self,
    ) -> tuple[list[ChargeSession], dict[str, Any] | None]:
        """Return ``(sessions, tracker snapshot)``; ``([], None)`` when unreadable."""
        try:
            raw = await self.async_load()
        except Exception as err:
            _LOGGER.warning(
                "EV session store could not be read (%s); starting empty",
                type(err).__name__,
            )
            return [], None
        return sessions_from_payload(raw), sessions_tracker_from_payload(raw)

    async def async_load_open_run(
        self, sample_limit: int, point_limit: int
    ) -> tuple[
        list[tuple[datetime, float]], list[tuple[datetime, float]], datetime | None
    ]:
        """Stored open session build-up ``(samples, points, folded_until)``.

        Empty when absent (a payload from before this key), unreadable or corrupt.
        """
        try:
            raw = await self.async_load()
        except Exception:
            return [], [], None
        return open_run_from_payload(raw, sample_limit, point_limit)

    async def async_load_plan_snapshots(self) -> dict[str, dict[str, Any]]:
        """Stored EV plan snapshots by ISO ``plug_in``; ``{}`` when unreadable."""
        try:
            raw = await self.async_load()
        except Exception:
            return {}
        return plan_snapshots_from_payload(raw)

    async def async_load_registered_kwh(
        self, now: datetime, today: date
    ) -> dict[date, float]:
        """Stored per-day EV kWh (today, yesterday; fresh save only), else ``{}``."""
        try:
            raw = await self.async_load()
        except Exception:
            return {}
        return registered_kwh_from_payload(raw, now, today)

    async def async_save_sessions(
        self,
        sessions: list[ChargeSession],
        tracker: dict[str, Any] | None = None,
        plan_snapshots: dict[str, dict[str, Any]] | None = None,
        registered_kwh: dict[date, float] | None = None,
        open_run: dict[str, Any] | None = None,
    ) -> None:
        """Write sessions (pruned to the newest bound), tracker, snapshots, the
        per-day registered kWh (stamped with the save time) and the open run."""
        await self.async_save(
            sessions_to_payload(
                sessions,
                tracker,
                plan_snapshots,
                registered_kwh,
                dt_util.utcnow() if registered_kwh else None,
                open_run,
            )
        )
