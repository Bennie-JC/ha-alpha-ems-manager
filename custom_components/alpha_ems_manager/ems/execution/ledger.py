"""In-memory actuator ledger (pure): the last WriteResult per device.

No Home Assistant imports and no persistence: nothing here is stored.
"""

from __future__ import annotations

from .actuator import WriteResult


class ActuatorLedger:
    """Keeps the last :class:`WriteResult` per device."""

    def __init__(self) -> None:
        self._last: dict[str, WriteResult] = {}

    def record(self, device: str, result: WriteResult) -> None:
        self._last[device] = result

    def last(self, device: str) -> WriteResult | None:
        return self._last.get(device)

    def snapshot(self) -> dict[str, WriteResult]:
        return dict(self._last)
