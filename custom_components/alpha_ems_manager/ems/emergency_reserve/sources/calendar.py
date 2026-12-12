"""Emergency reserve source: interruptions announced in a Home Assistant calendar.

For interruptions announced only by letter or SMS. Every event in the
configured calendar is an announced (planned) interruption. Fully local.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from ..types import Interruption, SourceReport, SourceStatus

SOURCE_ID = "calendar"
MAX_AGE = timedelta(minutes=30)
LOOKAHEAD = timedelta(hours=72)
_BAD_STATES = frozenset({"unavailable", "unknown"})


def _local_tz(hass: Any) -> tzinfo:
    name = getattr(getattr(hass, "config", None), "time_zone", None)
    try:
        return ZoneInfo(name) if name else UTC
    except Exception:
        return UTC


def _parse_moment(value: Any, tz: tzinfo) -> datetime | None:
    """Return an aware UTC datetime for a date or datetime value."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=tz).astimezone(UTC)
    elif isinstance(value, str):
        text = value.strip()
        try:
            if len(text) == 10:
                return datetime.combine(
                    date.fromisoformat(text), time.min, tzinfo=tz
                ).astimezone(UTC)
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(UTC)


class CalendarSource:
    """Reads announced interruptions from a Home Assistant calendar entity."""

    source_id = SOURCE_ID

    def __init__(self, hass: Any, entity_id: str | None) -> None:
        self._hass = hass
        self._entity_id = (entity_id or "").strip()

    def _report(
        self,
        status: SourceStatus,
        now: datetime,
        detail: str | None = None,
        interruptions: tuple[Interruption, ...] = (),
    ) -> SourceReport:
        fetched = now if status is SourceStatus.OK else None
        return SourceReport(
            source_id=SOURCE_ID,
            status=status,
            fetched_at=fetched,
            max_age=MAX_AGE,
            interruptions=interruptions,
            detail=detail,
        )

    async def async_fetch(self, now: datetime) -> SourceReport:
        """Fetch the calendar events of the next 72 h. Never raises."""
        try:
            return await self._fetch(now)
        except Exception as err:
            return self._report(
                SourceStatus.UNAVAILABLE, now, f"calendar read failed: {err}"
            )

    async def _fetch(self, now: datetime) -> SourceReport:
        if not self._entity_id:
            return self._report(SourceStatus.NOT_CONFIGURED, now)
        state = self._hass.states.get(self._entity_id)
        if state is None:
            return self._report(
                SourceStatus.UNAVAILABLE, now, f"{self._entity_id} not found"
            )
        if str(state.state) in _BAD_STATES:
            return self._report(
                SourceStatus.UNAVAILABLE, now, f"{self._entity_id} is {state.state}"
            )
        response = await self._hass.services.async_call(
            "calendar",
            "get_events",
            {
                "entity_id": self._entity_id,
                "start_date_time": now.isoformat(),
                "end_date_time": (now + LOOKAHEAD).isoformat(),
            },
            blocking=True,
            return_response=True,
        )
        entry = (response or {}).get(self._entity_id)
        if not isinstance(entry, dict) or not isinstance(entry.get("events"), list):
            return self._report(
                SourceStatus.UNAVAILABLE, now, "calendar returned no event list"
            )
        tz = _local_tz(self._hass)
        found: list[Interruption] = []
        for event in entry["events"]:
            if not isinstance(event, dict):
                continue
            start = _parse_moment(event.get("start"), tz)
            end = _parse_moment(event.get("end"), tz)
            if start is None:
                continue
            if end is not None and end <= start:
                end = None
            found.append(
                Interruption(
                    start=start,
                    end=end,
                    expected_duration=(end - start) if end else None,
                    planned=True,
                    source_id=SOURCE_ID,
                    reference=event.get("uid") or event.get("summary"),
                )
            )
        found.sort(key=lambda i: i.start)
        return self._report(SourceStatus.OK, now, interruptions=tuple(found))
