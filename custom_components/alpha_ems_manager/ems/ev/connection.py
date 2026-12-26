"""Turn charger connection observations into plug-in and unplug windows (pure).

No Home Assistant imports and no default window length: an unknown start or
end stays ``None`` and a ``None`` observation is kept visible through the
``incomplete`` flag instead of being guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final


@dataclass(frozen=True)
class ConnectionWindow:
    """One connected period.

    ``plug_in`` is ``None`` when the tracker started while connected;
    ``unplug`` is ``None`` for the open window. ``incomplete`` is True when an
    unknown observation occurred inside the window.
    """

    plug_in: datetime | None
    unplug: datetime | None
    incomplete: bool = False


class ConnectionTracker:
    """Track ``(time, connected)`` observations; ``connected`` may be None."""

    def __init__(self) -> None:
        self._connected: bool | None = None  # last known state
        self._open_plug_in: datetime | None = None
        self._open_incomplete = False
        self._last: datetime | None = None
        self._unknown_since_false = False
        self.windows: list[ConnectionWindow] = []

    def observe(
        self, when: datetime, connected: bool | None
    ) -> ConnectionWindow | None:
        """Feed one observation; return the window it closed, if any."""
        if self._last is not None and when < self._last:
            return None
        self._last = when
        if connected is None:
            if self._connected is True:
                self._open_incomplete = True
            elif self._connected is False:
                self._unknown_since_false = True
            return None
        previous = self._connected
        self._connected = connected
        if connected and previous is not True:
            # Unknown history (never seen False) keeps the start unknown.
            self._open_plug_in = when if previous is False else None
            self._open_incomplete = previous is False and self._unknown_since_false
            self._unknown_since_false = False
            return None
        if not connected and previous is True:
            window = ConnectionWindow(self._open_plug_in, when, self._open_incomplete)
            self.windows.append(window)
            self._open_plug_in = None
            self._open_incomplete = False
            return window
        if not connected:
            self._unknown_since_false = False
        return None

    def open_window(self) -> ConnectionWindow | None:
        """Return the currently open window (``unplug`` None), if connected."""
        if self._connected is not True:
            return None
        return ConnectionWindow(self._open_plug_in, None, self._open_incomplete)

    def snapshot(self) -> dict[str, Any]:
        """Plain-dict state for the store (open window plus last timestamp)."""
        opened = self.open_window()
        return {
            "connected": self._connected,
            "open": None
            if opened is None
            else {
                "plug_in": _iso(opened.plug_in),
                "incomplete": opened.incomplete,
            },
            "unknown_since_false": self._unknown_since_false,
            "last": _iso(self._last),
        }

    @classmethod
    def from_snapshot(cls, data: dict[str, Any] | None) -> ConnectionTracker:
        """Rebuild a tracker; malformed or empty data gives a fresh tracker."""
        tracker = cls()
        if not isinstance(data, dict):
            return tracker
        try:
            tracker._last = _parse(data.get("last"))
            opened = data.get("open")
            if isinstance(opened, dict):
                tracker._connected = True
                tracker._open_plug_in = _parse(opened.get("plug_in"))
                tracker._open_incomplete = bool(opened.get("incomplete"))
            elif data.get("connected") is False:
                tracker._connected = False
                tracker._unknown_since_false = bool(data.get("unknown_since_false"))
        except (TypeError, ValueError):
            return cls()
        return tracker


#: Continuous charger-versus-car-plug disagreement (seconds) above which the
#: diagnostics raise the ``connection_disagreement_flag``.
DISAGREEMENT_FLAG_S: Final = 1800

#: Source name of a verdict taken from the car plug entity.
PLUG_SOURCE: Final = "ev_plug_entity"


@dataclass(frozen=True)
class ConnectionVerdict:
    """One connection verdict: ``connected`` None means unknown."""

    connected: bool | None
    source: str | None
    disagree: bool = False


def connection_verdict(
    charger: bool | None, charger_source: str | None, plug: bool | None
) -> ConnectionVerdict:
    """Combine the charger status and the car plug state (pure).

    Precedence: a known charger status (``awaiting_start``, ``charging``,
    ``awaiting_authorization``, ... connected; ``disconnected`` ... not
    connected) wins and names its own source. Only when the charger is unknown
    does the car plug state decide (source ``ev_plug_entity``). Both unknown
    gives unknown. ``disagree`` is True when both are known and differ.
    """
    if charger is not None:
        return ConnectionVerdict(
            charger, charger_source, plug is not None and plug != charger
        )
    if plug is not None:
        return ConnectionVerdict(plug, PLUG_SOURCE, False)
    return ConnectionVerdict(None, None, False)


class SourceAgreement:
    """Seconds the charger and the car plug state disagree without a break.

    Informational: agreement or any unknown (``None``) reading resets the timer.
    """

    def __init__(self) -> None:
        self._since: datetime | None = None

    def observe(self, now: datetime, charger: bool | None, plug: bool | None) -> float:
        """Feed one cycle; return the seconds of continuous disagreement."""
        return self.observe_disagree(
            now, charger is not None and plug is not None and charger != plug
        )

    def observe_disagree(self, now: datetime, disagree: bool) -> float:
        """Feed one cycle as a ready verdict flag; return the seconds."""
        if not disagree:
            self._since = None
            return 0.0
        if self._since is None or now < self._since:
            self._since = now
        return (now - self._since).total_seconds()


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _parse(value: Any) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)
