"""Typed readings of the configured outage detection and context inputs.

Pure code: no Home Assistant imports. The caller passes the raw states of the
user-configured entities and the entity map (reading key -> entity id, taken
from the options); nothing is hardcoded here. A missing, unavailable,
unknown, non-numeric or stale state becomes an unavailable reading and never
raises.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol

from .const import OUTAGE_STALENESS_S
from .detection import SourceReading

_UNAVAILABLE_STATES = frozenset({"unavailable", "unknown", "none", ""})


class StateLike(Protocol):
    """The part of a Home Assistant state this module reads.

    ``last_reported`` is optional: older Home Assistant versions lack it.
    """

    @property
    def state(self) -> str: ...

    @property
    def last_updated(self) -> datetime: ...


def state_age_s(state: StateLike, now: datetime) -> float:
    """Age in seconds from the fresher of ``last_reported`` and ``last_updated``.

    ``last_updated`` only moves when the value changes, ``last_reported`` moves
    on every report. Without a datetime ``last_reported`` the old rule stays.
    """
    stamp = state.last_updated
    reported = getattr(state, "last_reported", None)
    if isinstance(reported, datetime) and reported > stamp:
        stamp = reported
    return (now - stamp).total_seconds()


def _read_one(
    state: StateLike | None, now: datetime, staleness_s: float
) -> SourceReading:
    if state is None:
        return SourceReading(value=None, age_s=None, available=False, reason="missing")
    try:
        age_s = state_age_s(state, now)
        raw = state.state
    except (TypeError, AttributeError):
        return SourceReading(value=None, age_s=None, available=False, reason="missing")
    if not isinstance(raw, str) or raw.strip().lower() in _UNAVAILABLE_STATES:
        return SourceReading(
            value=None, age_s=age_s, available=False, reason="unavailable_state"
        )
    try:
        value = float(raw)
    except ValueError:
        return SourceReading(
            value=None, age_s=age_s, available=False, reason="non_numeric"
        )
    if value != value or value in (float("inf"), float("-inf")):
        return SourceReading(
            value=None, age_s=age_s, available=False, reason="non_numeric"
        )
    if age_s < 0:
        return SourceReading(
            value=value, age_s=age_s, available=False, reason="future_timestamp"
        )
    if age_s > staleness_s:
        return SourceReading(value=value, age_s=age_s, available=False, reason="stale")
    return SourceReading(value=value, age_s=age_s, available=True, reason="ok")


def read_inputs(
    states: Mapping[str, StateLike],
    entity_map: Mapping[str, str],
    now: datetime,
    staleness_s: float = OUTAGE_STALENESS_S,
) -> dict[str, SourceReading]:
    """Return one reading per key of ``entity_map``, with its age in seconds."""
    return {
        key: _read_one(states.get(entity_id), now, staleness_s)
        for key, entity_id in entity_map.items()
    }
