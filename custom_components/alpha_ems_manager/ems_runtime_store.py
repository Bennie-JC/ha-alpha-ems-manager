"""Runtime store: balance, open integration, execution and the ledger cursor.

Its own ``.storage`` file under ``<domain>.<entry>.runtime``. It holds the
``balance`` tally, the ``open_integration`` snapshot, ``last_finalized``, the
``execution`` state and, per ledger source, the ``last_slot_start`` cursor, so
a replayed slot never counts twice. The pure converter from the old ``.learning``
and ``.ledger`` documents is ``storage_layout.convert_runtime``.

A document that cannot be read loads empty and read-only: nothing is written
and the file on disk stays untouched. The store is not wired into the
integration; the old ``.learning`` and ``.ledger`` documents stay the live
source and nothing instantiates this class at runtime.
"""

from __future__ import annotations

import copy
import logging
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    RUNTIME_STORAGE_KEY,
    RUNTIME_STORAGE_VERSION,
    RUNTIME_STORE_SAVE_DELAY,
)
from .storage_layout import CURSOR_SOURCES, RUNTIME_LEARNING_KEYS

_LOGGER = logging.getLogger(__name__)


def _validate(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("runtime document is not a mapping")
    doc: dict[str, Any] = {}
    for key in ("balance", "open_integration", "execution"):
        if key in raw:
            if raw[key] is not None and not isinstance(raw[key], dict):
                raise ValueError(f"{key} is malformed")
            doc[key] = raw[key]
    if "last_finalized" in raw:
        if raw["last_finalized"] is not None and not isinstance(
            raw["last_finalized"], str
        ):
            raise ValueError("last_finalized is malformed")
        doc["last_finalized"] = raw["last_finalized"]
    trend = raw.get("forecast_error_trend")
    if isinstance(trend, dict):  # a malformed trend resets; it never blocks the store
        doc["forecast_error_trend"] = trend
    power = raw.get("achievable_power")
    if isinstance(power, dict):  # additive section: malformed resets, never blocks
        doc["achievable_power"] = power
    wear = raw.get("wear_exposure")
    if isinstance(wear, dict):  # additive section: malformed resets, never blocks
        doc["wear_exposure"] = wear
    capacity = raw.get("capacity_trend")
    if isinstance(capacity, dict):  # additive section: malformed resets, never blocks
        doc["capacity_trend"] = capacity
    advice = raw.get("advice_state")
    if isinstance(advice, dict):  # additive section: malformed resets, never blocks
        doc["advice_state"] = advice
    bias = raw.get("bias_correction")
    if isinstance(bias, dict):  # additive section: malformed resets, never blocks
        doc["bias_correction"] = bias
    evidence = raw.get("bias_evidence")
    if isinstance(evidence, dict):  # additive section: malformed resets, never blocks
        doc["bias_evidence"] = evidence
    shadow = raw.get("flex_bias_shadow")
    if isinstance(shadow, dict):  # additive section: malformed resets, never blocks
        doc["flex_bias_shadow"] = shadow
    alignment = raw.get("load_alignment")
    if isinstance(alignment, dict):  # additive section: malformed resets, never blocks
        doc["load_alignment"] = alignment
    since = raw.get("load_since_install")
    if isinstance(since, dict):  # additive section: malformed resets, never blocks
        doc["load_since_install"] = since
    raise_doc = raw.get("reserve_raise")
    if isinstance(raise_doc, dict):  # additive section: malformed resets, never blocks
        doc["reserve_raise"] = raise_doc
    samples_doc = raw.get("battery_counter_samples")
    if isinstance(samples_doc, dict):  # additive section: malformed resets
        doc["battery_counter_samples"] = samples_doc
    backup = raw.get("backup_reserve")
    if isinstance(backup, dict):  # additive section: malformed resets, never blocks
        doc["backup_reserve"] = backup
    cursor = raw.get("cursor", {})
    if not isinstance(cursor, dict):
        raise ValueError("cursor is malformed")
    parsed: dict[str, str] = {}
    for source, text in cursor.items():
        if source not in CURSOR_SOURCES:
            continue
        if datetime.fromisoformat(text).tzinfo is None:
            raise ValueError("cursor has no timezone")
        parsed[source] = text
    doc["cursor"] = parsed
    return doc


class EmsRuntimeStore:
    """Hold, load, save and remove the runtime document of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            RUNTIME_STORAGE_VERSION,
            RUNTIME_STORAGE_KEY.format(entry_id=entry_id),
            atomic_writes=True,
        )
        self._doc: dict[str, Any] = {"cursor": {}}
        self._dirty = False
        self._read_only = False
        self._loaded = False

    @property
    def loaded(self) -> bool:
        """Whether ``async_load`` has completed (also after a read-only start)."""
        return self._loaded

    @property
    def read_only(self) -> bool:
        """Whether a failed load write-protected the store for this run."""
        return self._read_only

    async def async_load(self) -> None:
        """Load the document; absent gives empty, unreadable gives read-only."""
        self._doc, self._dirty, self._read_only = {"cursor": {}}, False, False
        try:
            raw = await self._store.async_load()
            if raw is not None:
                self._doc = _validate(raw)
        except Exception as err:
            self._doc, self._read_only = {"cursor": {}}, True
            _LOGGER.warning(
                "Runtime store could not be read (%s: %s); starting empty and "
                "leaving the stored file untouched",
                type(err).__name__,
                err,
            )
        self._loaded = True

    def document(self) -> dict[str, Any]:
        """Return a deep copy of the whole document."""
        return copy.deepcopy(self._doc)

    def get(self, key: str) -> Any:
        """Return a copy of one of the runtime sections, or None."""
        if key not in RUNTIME_LEARNING_KEYS:
            raise KeyError(key)
        return copy.deepcopy(self._doc.get(key))

    def execution_record(self) -> dict[str, Any] | None:
        """Return the recorded dispatch record of the execution state, or None."""
        execution = self._doc.get("execution")
        record = execution.get("record") if isinstance(execution, dict) else None
        return copy.deepcopy(record) if isinstance(record, dict) else None

    def set_section(self, key: str, value: Any) -> bool:
        """Replace one section; return whether it was kept (never if read-only)."""
        if key not in RUNTIME_LEARNING_KEYS:
            raise KeyError(key)
        if self._read_only:
            return False
        value = copy.deepcopy(value)
        if self._doc.get(key) != value or key not in self._doc:
            self._doc[key] = value
            self._dirty = True
            self.schedule_save()
        return True

    def load_converted(self, converted: dict[str, Any]) -> bool:
        """Adopt a ``convert_runtime`` result as the whole document."""
        if self._read_only:
            return False
        self._doc = _validate(copy.deepcopy(converted))
        self._dirty = True
        self.schedule_save()
        return True

    def cursor(self) -> dict[str, datetime]:
        """Return the newest committed slot start per source."""
        return {s: datetime.fromisoformat(t) for s, t in self._doc["cursor"].items()}

    def commit_slot(self, source: str, slot_start: datetime) -> bool:
        """Advance the cursor of ``source``; False for a replay or read-only.

        A slot at or before the cursor adds nothing and changes nothing.
        """
        if source not in CURSOR_SOURCES:
            raise ValueError(f"unknown ledger source {source!r}")
        if slot_start.tzinfo is None:
            raise ValueError("slot start has no timezone")
        if self._read_only:
            return False
        known = self._doc["cursor"].get(source)
        if known is not None and slot_start <= datetime.fromisoformat(known):
            return False
        self._doc["cursor"][source] = slot_start.isoformat()
        self._dirty = True
        self.schedule_save()
        return True

    def schedule_save(self) -> None:
        """Schedule a delayed save (no-op in read-only mode)."""
        if self._read_only or not self._dirty:
            return
        self._store.async_delay_save(self.document, RUNTIME_STORE_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write a pending change immediately (used on unload)."""
        if self._read_only or not self._dirty:
            return
        self._dirty = False
        await self._store.async_save(self.document())

    async def async_remove(self) -> None:
        """Delete the stored file and drop the held document."""
        self._doc, self._dirty = {"cursor": {}}, False
        await self._store.async_remove()
