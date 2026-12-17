"""Generic price watcher: detect changed or new price days from any source.

The watcher keeps a content signature per day (price blocks plus availability,
never the state string or unrelated attributes), counts the events it saw and
the ones that carried no change, and awaits an injected callback when a day is
new or its content changed. It sends no notification and writes nothing.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event

_FLOAT_DIGITS = 6


class PriceSourceAdapter(Protocol):
    """Describe what a price source watches."""

    def watched_entity_ids(self) -> list[str]:
        """Return the entity ids whose state changes may carry new prices."""


def _canonical(value: Any) -> Any:
    """Return a deterministic, JSON-safe form (sorted keys, rounded floats)."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        rounded = round(value, _FLOAT_DIGITS)
        return 0.0 if rounded == 0 else rounded
    if isinstance(value, int | str):
        return value
    if isinstance(value, Mapping):
        return {
            str(k): _canonical(v)
            for k, v in sorted(value.items(), key=lambda i: str(i[0]))
        }
    if isinstance(value, list | tuple):
        return [_canonical(v) for v in value]
    return str(value)


def day_signature(content: Any) -> str:
    """Stable hash of one day's blocks and availability."""
    payload = json.dumps(_canonical(content), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class PriceWatch:
    """Track per-day content signatures and call back on a real change."""

    def __init__(
        self,
        hass: HomeAssistant,
        read_days: Callable[[], Mapping[str, Any]],
        on_change: Callable[[], Awaitable[None]],
        clock: Callable[[], Any],
        adapter: PriceSourceAdapter | None = None,
    ) -> None:
        self._hass = hass
        self._read_days = read_days
        self._on_change = on_change
        self._clock = clock
        self._adapter = adapter
        self._signatures: dict[str, str] = {}
        self.events_seen = 0
        self.events_ignored_identical = 0
        self.last_update_seen: Any = None

    @property
    def signatures(self) -> dict[str, str]:
        """Return a copy of the current per-day signatures."""
        return dict(self._signatures)

    @property
    def last_signature(self) -> str | None:
        """Short digest over every per-day signature; None before the baseline.

        Twelve hex characters: enough to see a change, short enough that the
        diagnostics privacy scan does not read it as a token.
        """
        if not self._signatures:
            return None
        joined = ",".join(f"{d}:{s}" for d, s in sorted(self._signatures.items()))
        return hashlib.sha256(joined.encode()).hexdigest()[:12]

    def diagnostics(self) -> dict[str, Any]:
        """Counters and timestamps only; never a price value."""
        seen = self.last_update_seen
        return {
            "last_price_update_seen_at": seen.isoformat() if seen else None,
            "last_signature": self.last_signature,
            "watched_entities": (
                list(self._adapter.watched_entity_ids()) if self._adapter else []
            ),
            "events_seen": self.events_seen,
            "events_ignored_identical": self.events_ignored_identical,
        }

    def _compute(self) -> dict[str, str]:
        return {
            str(day): day_signature(content)
            for day, content in self._read_days().items()
        }

    async def async_start(self) -> CALLBACK_TYPE:
        """Prime the baseline, register one state listener, return unsubscribe."""
        return self.start()

    def start(self) -> CALLBACK_TYPE:
        """Synchronous form of :meth:`async_start` (nothing in it awaits)."""
        self._signatures = self._compute()
        entity_ids = list(self._adapter.watched_entity_ids()) if self._adapter else []
        if not entity_ids:
            return lambda: None
        return async_track_state_change_event(
            self._hass, entity_ids, self._handle_state_event
        )

    async def _handle_state_event(self, event: Event) -> None:
        await self.async_handle_event()

    async def async_handle_event(self) -> bool:
        """Recompute signatures; await on_change when a day is new or changed."""
        self.events_seen += 1
        self.last_update_seen = self._clock()
        new = self._compute()
        changed = any(self._signatures.get(day) != sig for day, sig in new.items())
        if not changed:
            # Removed days alone are not a price change; keep the baseline in sync.
            self._signatures = new
            self.events_ignored_identical += 1
            return False
        self._signatures = new
        await self._on_change()
        return True

    @callback
    def notify_store_changed(self) -> None:
        """Store-change callback for an own price store."""
        self._hass.async_create_task(self.async_handle_event())


class EntityPriceAdapter:
    """Adapter for any price source that publishes its days on plain entities."""

    def __init__(self, entity_ids: list[str]) -> None:
        self._ids = [e for e in entity_ids if e]

    def watched_entity_ids(self) -> list[str]:
        """Return the configured entity ids."""
        return list(self._ids)


def read_entity_days(
    hass: HomeAssistant, entity_ids: list[str], attribute: str = "prices"
) -> dict[str, Any]:
    """Read one content block per entity: its price attribute, never its state."""
    days: dict[str, Any] = {}
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        blocks = state.attributes.get(attribute) if state is not None else None
        days[entity_id] = {"blocks": blocks or [], "available": bool(blocks)}
    return days


def read_store_days(store: Any) -> dict[str, Any]:
    """Read the complete days of an own price store as signature content."""
    days: dict[str, Any] = {}
    for day in store.days():
        item = store.get_day(day)
        if item is not None and item.complete:
            days[day.isoformat()] = {
                "blocks": [(q.isoformat(), price) for q, price in item.prices],
                "available": True,
            }
    return days
