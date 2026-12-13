"""Temporary priority overrides: in memory only, bounded and self-expiring.

Pure code: no Home Assistant imports and no storage. The clock is injected
(monotonic seconds), so expiry is testable. An override only changes the
priority the planner sees; it never actuates anything itself, so its effect
reaches devices only through the gate. P0 can never be switched off, also not
through an override.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .const import ACTION_OFF, OUTAGE_PRIORITIES, PRIORITY_P0
from .resolver import ResolvedDevice

OVERRIDE_MIN_SECONDS: Final = 60.0
OVERRIDE_MAX_SECONDS: Final = 86400.0


@dataclass(frozen=True)
class PriorityOverride:
    """One temporary priority for one device."""

    priority: str
    expires_at: float


class PriorityOverrides:
    """In-memory map device id -> override; expired entries drop on access."""

    def __init__(self) -> None:
        self._items: dict[str, PriorityOverride] = {}

    def set(
        self, device_id: str, priority: str, now: float, duration: float
    ) -> PriorityOverride:
        if priority not in OUTAGE_PRIORITIES:
            raise ValueError(f"unknown priority {priority!r}")
        if not OVERRIDE_MIN_SECONDS <= duration <= OVERRIDE_MAX_SECONDS:
            raise ValueError("duration out of range")
        item = PriorityOverride(priority, now + duration)
        self._items[device_id] = item
        return item

    def clear(self, device_id: str) -> None:
        self._items.pop(device_id, None)

    def active(self, now: float) -> dict[str, PriorityOverride]:
        """Return the unexpired overrides and forget the expired ones."""
        self._items = {k: v for k, v in self._items.items() if v.expires_at > now}
        return dict(self._items)

    def apply(
        self, targets: dict[str, ResolvedDevice | None], now: float
    ) -> dict[str, ResolvedDevice | None]:
        """Return ``targets`` with active overrides on selected devices."""
        result = dict(targets)
        for device_id, item in self.active(now).items():
            current = result.get(device_id)
            if current is None:
                continue
            actions = current.allowed_actions
            if item.priority == PRIORITY_P0:
                actions = actions - {ACTION_OFF}
            result[device_id] = ResolvedDevice(item.priority, frozenset(actions))
        return result
