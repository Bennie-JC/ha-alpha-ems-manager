"""Persistent register of devices whose state outage management changed.

Pure code: no Home Assistant imports. Recovery reads this register to put every
device back where it was. Persistence goes only through the store helper
(``OutageConfigStore.async_load_register`` / ``async_save_register``), so the
register survives a restart. An entry is removed only after a confirmed restore.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Protocol

KIND_COMPRESSOR: Final = "compressor"
KIND_BOILER: Final = "boiler"
KIND_GENERIC: Final = "generic"
DEVICE_KINDS: Final = (KIND_COMPRESSOR, KIND_BOILER, KIND_GENERIC)

_FIELDS: Final = frozenset(
    {"device_id", "device_kind", "previous_state", "changed_at", "min_off_seconds"}
)


class RegisterStore(Protocol):
    """The persistence methods the register needs from the store helper."""

    register_corrupt: bool

    async def async_load_register(self) -> list[dict[str, Any]]: ...

    async def async_save_register(self, rows: list[dict[str, Any]]) -> None: ...


@dataclass(frozen=True)
class RegisterEntry:
    """One device state that outage management changed."""

    device_id: str
    device_kind: str
    previous_state: Any
    changed_at: float
    min_off_seconds: int | None = None

    def __post_init__(self) -> None:
        if not self.device_id:
            raise ValueError("device_id must not be empty")
        if self.device_kind not in DEVICE_KINDS:
            raise ValueError(f"unknown device_kind {self.device_kind!r}")
        if self.min_off_seconds is not None and (
            isinstance(self.min_off_seconds, bool)
            or not isinstance(self.min_off_seconds, int)
            or self.min_off_seconds < 0
        ):
            raise ValueError("min_off_seconds must be a non-negative int or None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "device_kind": self.device_kind,
            "previous_state": self.previous_state,
            "changed_at": self.changed_at,
            "min_off_seconds": self.min_off_seconds,
        }

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> RegisterEntry:
        if set(row) != _FIELDS:
            raise ValueError("register row has missing or unknown keys")
        changed_at = row["changed_at"]
        if isinstance(changed_at, bool) or not isinstance(changed_at, int | float):
            raise ValueError("changed_at must be a number")
        return cls(
            device_id=row["device_id"],
            device_kind=row["device_kind"],
            previous_state=row["previous_state"],
            changed_at=float(changed_at),
            min_off_seconds=row["min_off_seconds"],
        )


class OutageRegister:
    """In-memory register mirrored to the store after every change."""

    def __init__(self, store: RegisterStore) -> None:
        self._store = store
        self._entries: dict[str, RegisterEntry] = {}
        self.skipped_rows = 0
        self.corrupt = False

    async def async_load(self) -> None:
        """Load stored rows; an invalid row is skipped and counted."""
        self._entries = {}
        self.skipped_rows = 0
        rows = await self._store.async_load_register()
        self.corrupt = self._store.register_corrupt
        for row in rows:
            try:
                entry = RegisterEntry.from_dict(row)
            except (KeyError, TypeError, ValueError):
                self.skipped_rows += 1
                continue
            self._entries.setdefault(entry.device_id, entry)

    async def add(self, entry: RegisterEntry) -> bool:
        """Record a change. A device already registered keeps its first entry.

        The first entry holds the state from before outage management touched
        the device; a later change would only record an already changed state.
        Returns True when the entry was added.
        """
        if entry.device_id in self._entries:
            return False
        self._entries[entry.device_id] = entry
        await self._persist()
        return True

    async def remove(self, device_id: str) -> bool:
        """Drop an entry after a confirmed restore; False when unknown."""
        if device_id not in self._entries:
            return False
        del self._entries[device_id]
        await self._persist()
        return True

    def get(self, device_id: str) -> RegisterEntry | None:
        return self._entries.get(device_id)

    def entries(self) -> tuple[RegisterEntry, ...]:
        """All entries, sorted by device id."""
        return tuple(self._entries[k] for k in sorted(self._entries))

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, device_id: object) -> bool:
        return device_id in self._entries

    async def _persist(self) -> None:
        rows = [e.to_dict() for e in self.entries()]
        await self._store.async_save_register(rows)
