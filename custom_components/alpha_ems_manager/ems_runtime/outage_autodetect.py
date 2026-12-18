"""Cache of the auto-detected outage phase voltages.

The discovery snapshot is read only when the cache is invalidated (a registry
update event) or, while nothing was found, at most every ``RETRY_EMPTY_S``
seconds (the inverter integration may load later). Read-only; writes nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from ..ems.discovery.reader import read_snapshot
from ..ems.outage.autodetect import detect_phase_voltages

_LOGGER = logging.getLogger(__name__)

RETRY_EMPTY_S = 300.0


class OutageAutodetectCache:
    """Resolve the phase voltages lazily and re-resolve on registry changes."""

    def __init__(
        self, hass: Any, on_invalidate: Callable[[], None] | None = None
    ) -> None:
        self._hass = hass
        # Optional hook called once per registry event; it must only flag.
        self._on_invalidate = on_invalidate
        self._phases: dict[str, str] = {}
        self._valid = False
        self._read_at: float | None = None
        self._unsubs: list[Callable[[], None]] = []

    def invalidate(self) -> None:
        self._valid = False

    @callback
    def _on_registry_event(self, _event: Any) -> None:
        self.invalidate()
        if self._on_invalidate is not None:
            self._on_invalidate()

    def listen(self) -> Callable[[], None]:
        """Register the registry listeners once; return the release callback."""
        if not self._unsubs:
            bus = self._hass.bus
            self._unsubs = [
                bus.async_listen(
                    dr.EVENT_DEVICE_REGISTRY_UPDATED, self._on_registry_event
                ),
                bus.async_listen(
                    er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_event
                ),
            ]
        return self.close

    @callback
    def close(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    def phases(self, now_s: float) -> dict[str, str]:
        """Return the cached phase map, re-reading the snapshot when due."""
        due = not self._valid or (
            not self._phases
            and (self._read_at is None or now_s - self._read_at >= RETRY_EMPTY_S)
        )
        if due:
            self._read_at = now_s
            self._valid = True
            try:
                self._phases = detect_phase_voltages(read_snapshot(self._hass))
            except Exception as err:
                _LOGGER.debug("Outage phase autodetect failed: %s", err)
                self._phases = {}
        return dict(self._phases)
