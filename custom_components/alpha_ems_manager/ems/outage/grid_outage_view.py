"""Pure view of the published outage dict for the grid outage binary sensor."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from .state import OutageState

SOURCE_NONE: Final = "none"
DETECTION_UNKNOWN: Final = "unknown"
REASON_NO_SOURCE: Final = "no outage source found"
REASON_UNREADABLE: Final = "source unreadable"

_SOURCES: Final = frozenset({"phase_voltage", "work_mode", SOURCE_NONE})

#: ``OutageState`` -> documented ``detection_state`` value.
DETECTION_STATES: Final = {
    OutageState.NORMAL: "good",
    OutageState.SUSPECTED: "suspect",
    OutageState.FLICKERING: "suspect",
    OutageState.PARTIAL: "partial",
    OutageState.CONFIRMED: "confirmed",
    OutageState.RECOVERING: "recovering",
}
_ON_STATES: Final = frozenset({OutageState.PARTIAL, OutageState.CONFIRMED})


@dataclass(frozen=True, slots=True)
class GridOutageView:
    """State and attributes of the grid outage sensor (``is_on`` None = unknown)."""

    is_on: bool | None
    source: str
    detection_state: str
    since: datetime | None
    reason: str | None


_NO_SOURCE: Final = GridOutageView(
    None, SOURCE_NONE, DETECTION_UNKNOWN, None, REASON_NO_SOURCE
)


def grid_outage_view(outage: Mapping[str, Any] | None) -> GridOutageView:
    """Map ``coordinator.data["outage"]`` to the sensor view; never raises."""
    if not isinstance(outage, Mapping):
        return _NO_SOURCE
    source = outage.get("source")
    if source not in _SOURCES:
        source = SOURCE_NONE
    sources = outage.get("sources")
    if isinstance(sources, Mapping):
        if not sources:
            return _NO_SOURCE
        if all(v == "unknown" for v in sources.values()):
            return GridOutageView(
                None, source, DETECTION_UNKNOWN, None, REASON_UNREADABLE
            )
    try:
        state = OutageState(outage.get("state"))
    except ValueError:
        return GridOutageView(None, source, DETECTION_UNKNOWN, None, REASON_UNREADABLE)
    since = outage.get("since")
    return GridOutageView(
        state in _ON_STATES,
        source,
        DETECTION_STATES[state],
        since if isinstance(since, datetime) else None,
        None,
    )
