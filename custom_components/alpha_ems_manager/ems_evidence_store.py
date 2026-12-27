"""Evidence store with one ``.storage`` partition per month.

Each month lives under its own key ``<domain>.<entry>.ev.<YYYY-MM>`` and holds
``{"days": {day: {section: payload}}}``. The only write API is
:meth:`EmsEvidenceStore.merge_section`, which replaces one section of one day
and leaves every other section alone. A partition that cannot be read, or that
was written by a newer version, loads empty and read-only: nothing is written,
pruned or removed there, so the file on disk stays byte-identical. No prices
are stored here; ``PriceStore`` stays the only price store.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DEFAULT_QUARTER_RETENTION_DAYS,
    EVIDENCE_STORAGE_KEY,
    EVIDENCE_STORAGE_VERSION,
    EVIDENCE_STORE_SAVE_DELAY,
)
from .storage_layout import month_of

_LOGGER = logging.getLogger(__name__)

SECTION_PLAN_INPUTS = "plan_inputs"
PLAN_INPUTS_RETENTION_DAYS = 28
PLAN_INPUTS_MAX_PER_DAY = 48
# Byte budget of the plan-input records of one day (compact JSON). A full
# record (192 steps, 10 columns) is about 25 kB; 48 of them fit with headroom
# (derived in tests/test_ems_evidence_store.py).
PLAN_INPUTS_MAX_BYTES_PER_DAY = 1_572_864


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _month_before(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{year - 1:04d}-12" if mon == 1 else f"{year:04d}-{mon - 1:02d}"


def migrate_evidence(old_version: int, old_data: dict[str, Any]) -> dict[str, Any]:
    """Map a document of an older version onto the current layout.

    There is no earlier version yet; this is the hook a future version fills.
    Raise to refuse a document: the partition then loads read-only.
    """
    return old_data


class _EvidenceStoreBackend(Store[dict[str, Any]]):
    """Store whose migration hook refuses newer versions and records a migration."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.migrated = False

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        if old_major_version > EVIDENCE_STORAGE_VERSION:
            raise ValueError(f"partition version {old_major_version} is newer")
        self.migrated = True
        return migrate_evidence(old_major_version, old_data)


def _valid_section(section: Any, payload: Any) -> bool:
    if not isinstance(section, str) or not section or not isinstance(payload, dict):
        return False
    try:
        json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


def _json_size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), allow_nan=False))


class EmsEvidenceStore:
    """Monthly partitions of per-day evidence sections."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        retention_days: int = DEFAULT_QUARTER_RETENTION_DAYS,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._retention_days = max(1, int(retention_days))
        self._now = now
        self._stores: dict[str, _EvidenceStoreBackend] = {}
        self._months: dict[str, dict[str, Any]] = {}
        self._dirty: set[str] = set()
        self._read_only: set[str] = set()
        self._refused = 0
        self._plan_inputs_refused = 0

    @property
    def read_only(self) -> bool:
        """Whether any partition failed to load and is write-protected."""
        return bool(self._read_only)

    def read_only_months(self) -> list[str]:
        """Return the write-protected months, oldest first."""
        return sorted(self._read_only)

    @property
    def refused(self) -> int:
        """Number of sections refused by validation since this instance started."""
        return self._refused

    @property
    def plan_inputs_refused(self) -> int:
        """Plan-input records refused for exceeding the byte budget on their own."""
        return self._plan_inputs_refused

    def counts(self) -> dict[str, int]:
        """Return counts only: partitions, read-only partitions, sections, refused."""
        return {
            "partitions": len(self._months),
            "read_only_partitions": len(self._read_only),
            "sections": sum(
                len(sections)
                for part in self._months.values()
                for sections in part["days"].values()
            ),
            "refused": self._refused,
        }

    def section_count(self, section: str) -> int:
        """Number of stored days that hold ``section``."""
        return sum(
            1
            for part in self._months.values()
            for sections in part["days"].values()
            if section in sections
        )

    def section_payloads(self, section: str) -> list[dict[str, Any]]:
        """The stored payloads of ``section``, one per day that holds it."""
        return [
            sections[section]
            for part in self._months.values()
            for sections in part["days"].values()
            if section in sections
        ]

    def _store(self, month: str) -> _EvidenceStoreBackend:
        store = self._stores.get(month)
        if store is None:
            store = _EvidenceStoreBackend(
                self._hass,
                EVIDENCE_STORAGE_VERSION,
                EVIDENCE_STORAGE_KEY.format(entry_id=self._entry_id, month=month),
                atomic_writes=True,
            )
            self._stores[month] = store
        return store

    def _cutoff(self) -> str:
        return (self._now().date() - timedelta(days=self._retention_days)).isoformat()

    def _section_cutoff(self, section: str) -> str:
        """Oldest kept ISO day of ``section`` (``plan_inputs`` keeps 28 days)."""
        if section == SECTION_PLAN_INPUTS:
            days = min(PLAN_INPUTS_RETENTION_DAYS, self._retention_days)
            return (self._now().date() - timedelta(days=days)).isoformat()
        return self._cutoff()

    def _window_months(self) -> list[str]:
        """Return the months that can hold a retained day, oldest first."""
        current = month_of(self._now().date().isoformat())
        first = month_of(self._cutoff())
        months = [current]
        while months[-1] > first:
            months.append(_month_before(months[-1]))
        return sorted(months)

    async def async_load(self) -> None:
        """Load every partition inside the retention window."""
        self._months = {}
        self._dirty = set()
        self._read_only = set()
        for month in self._window_months():
            store = self._store(month)
            store.migrated = False
            try:
                raw = await store.async_load()
                if raw is None:
                    continue
                days = raw["days"]
                if not isinstance(days, dict) or any(
                    not isinstance(k, str)
                    or month_of(k) != month
                    or not isinstance(v, dict)
                    or any(not _valid_section(s, p) for s, p in v.items())
                    for k, v in days.items()
                ):
                    raise ValueError("malformed partition")
            except Exception as err:
                self._read_only.add(month)
                self._months[month] = {"days": {}}
                _LOGGER.warning(
                    "Evidence partition %s could not be read (%s: %s); starting "
                    "empty and leaving the stored file untouched",
                    month,
                    type(err).__name__,
                    err,
                )
                continue
            self._months[month] = {"days": {d: dict(v) for d, v in days.items()}}
            if store.migrated:
                self._dirty.add(month)
        if self._dirty:
            self.schedule_save()

    def months(self) -> list[str]:
        """Return the loaded months, oldest first."""
        return sorted(self._months)

    def get_day(self, day: str) -> dict[str, Any] | None:
        """Return a copy of the sections stored for ISO ``day``, or None."""
        part = self._months.get(month_of(day))
        record = None if part is None else part["days"].get(day)
        return None if record is None else dict(record)

    def days(self) -> list[str]:
        """Return every stored day, oldest first."""
        return sorted(d for part in self._months.values() for d in part["days"])

    def recent_quarter_history(self, limit: int = 96) -> list[dict[str, Any]]:
        """Return the newest ``limit`` history rows across days, oldest first."""
        rows: list[dict[str, Any]] = []
        for day in reversed(self.days()):
            quarters = (self.get_day(day) or {}).get("quarter_history", {}).get(
                "quarters"
            ) or {}
            rows[:0] = [dict(quarters[k]) for k in sorted(quarters)]
            if len(rows) >= limit:
                break
        return rows[-limit:] if limit > 0 else []

    def merge_section(self, day: str, section: str, payload: dict[str, Any]) -> bool:
        """Replace ``section`` of ISO ``day`` with ``payload``; return if kept.

        Other sections of the day are untouched. An invalid section is refused
        and counted; a day past the retention or in a read-only month is
        refused without being counted.
        """
        date.fromisoformat(day)
        if not _valid_section(section, payload):
            self._refused += 1
            return False
        month = month_of(day)
        if day < self._section_cutoff(section) or month in self._read_only:
            return False
        part = self._months.setdefault(month, {"days": {}})
        record = part["days"].setdefault(day, {})
        if record.get(section) == payload:
            return True
        record[section] = json.loads(json.dumps(payload))
        self._dirty.add(month)
        self._prune()
        self.schedule_save()
        return True

    def append_plan_input(self, day: str, record: dict[str, Any]) -> bool:
        """Append ``record`` to the ``plan_inputs`` of ``day``; return if kept.

        Keeps the newest ``PLAN_INPUTS_MAX_PER_DAY`` records and drops the
        oldest of the day until it fits ``PLAN_INPUTS_MAX_BYTES_PER_DAY``; the
        newest is always kept. A record that alone exceeds the byte budget is
        refused (False) and counted in ``plan_inputs_refused``, the day stays
        untouched. Also refused for a read-only month, a day past the section
        retention or a record that is not JSON.
        """
        try:
            size = _json_size(record)
        except (TypeError, ValueError):
            return False
        if size > PLAN_INPUTS_MAX_BYTES_PER_DAY:
            self._plan_inputs_refused += 1
            return False
        current = (self.get_day(day) or {}).get(SECTION_PLAN_INPUTS, {})
        records = current.get("records")
        records = list(records) if isinstance(records, list) else []
        records.append(record)
        records = records[-PLAN_INPUTS_MAX_PER_DAY:]
        total = sum(_json_size(r) for r in records)
        while len(records) > 1 and total > PLAN_INPUTS_MAX_BYTES_PER_DAY:
            total -= _json_size(records.pop(0))
        return self.merge_section(day, SECTION_PLAN_INPUTS, {"records": records})

    def _prune(self) -> None:
        """Drop days and sections past their retention (marks months dirty)."""
        cutoff = self._cutoff()
        plan_cutoff = self._section_cutoff(SECTION_PLAN_INPUTS)
        for month, part in self._months.items():
            if month in self._read_only:
                continue
            changed = False
            for day in list(part["days"]):
                if day < cutoff:
                    del part["days"][day]
                    changed = True
                elif day < plan_cutoff and SECTION_PLAN_INPUTS in part["days"][day]:
                    del part["days"][day][SECTION_PLAN_INPUTS]
                    if not part["days"][day]:
                        del part["days"][day]
                    changed = True
            if changed:
                self._dirty.add(month)

    def schedule_save(self) -> None:
        """Schedule delayed saves for the dirty months only."""
        for month in sorted(self._dirty - self._read_only):
            self._store(month).async_delay_save(
                lambda m=month: self._months[m], EVIDENCE_STORE_SAVE_DELAY
            )

    async def async_flush(self) -> None:
        """Write the dirty months immediately (used on unload)."""
        for month in sorted(self._dirty - self._read_only):
            if self._months[month]["days"]:
                await self._store(month).async_save(self._months[month])
            self._dirty.discard(month)

    async def async_prune(self) -> None:
        """Prune old days and delete partitions that became empty."""
        self._prune()
        for month in sorted(self._months):
            if month in self._read_only or self._months[month]["days"]:
                continue
            del self._months[month]
            self._dirty.discard(month)
            await self._store(month).async_remove()
        await self.async_flush()

    async def async_remove(self) -> None:
        """Delete every writable partition of this entry; read-only ones stay."""
        months = (set(self._months) | set(self._window_months())) - self._read_only
        for month in sorted(months):
            self._months.pop(month, None)
            self._dirty.discard(month)
            await self._store(month).async_remove()
