"""Tests for the emergency reserve calendar source."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.emergency_reserve.sources.calendar import (
    MAX_AGE,
    CalendarSource,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    SourceStatus,
)

ENTITY = "calendar.grid"
NOW = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)


class FakeHass:
    def __init__(self, events=None, state="on", tz="Europe/Amsterdam", raises=None):
        self.config = SimpleNamespace(time_zone=tz)
        self.calls = []
        self._events = events
        self._raises = raises
        self.states = SimpleNamespace(
            get=lambda e: SimpleNamespace(state=state) if state is not None else None
        )
        self.services = SimpleNamespace(async_call=self._call)

    async def _call(self, domain, service, data, blocking=False, return_response=False):
        self.calls.append((domain, service, data, blocking, return_response))
        if self._raises:
            raise self._raises
        return {ENTITY: {"events": self._events}}


def _fetch(hass, entity=ENTITY):
    return asyncio.run(CalendarSource(hass, entity).async_fetch(NOW))


def test_timed_event_to_utc():
    hass = FakeHass(
        [
            {
                "start": "2027-01-06T09:00:00+01:00",
                "end": "2027-01-06T13:30:00+01:00",
                "uid": "u1",
            }
        ]
    )
    rep = _fetch(hass)
    assert rep.status is SourceStatus.OK
    assert rep.max_age == MAX_AGE == timedelta(minutes=30)
    assert rep.fetched_at == NOW
    (i,) = rep.interruptions
    assert i.planned and i.source_id == "calendar" and i.reference == "u1"
    assert i.start == datetime(2027, 1, 6, 8, 0, tzinfo=UTC)
    assert i.end == datetime(2027, 1, 6, 12, 30, tzinfo=UTC)
    assert i.expected_duration == timedelta(hours=4, minutes=30)
    domain, service, data, blocking, resp = hass.calls[0]
    assert (domain, service, blocking, resp) == ("calendar", "get_events", True, True)
    assert data["entity_id"] == ENTITY
    assert datetime.fromisoformat(data["end_date_time"]) - NOW == timedelta(hours=72)


def test_naive_datetime_is_local():
    rep = _fetch(
        FakeHass([{"start": "2027-07-06 09:00:00", "end": "2027-07-06 11:00:00"}])
    )
    assert rep.interruptions[0].start == datetime(2027, 7, 6, 7, 0, tzinfo=UTC)


def test_all_day_event_local_midnight_exclusive_end():
    rep = _fetch(
        FakeHass([{"start": "2027-01-06", "end": "2027-01-07", "summary": "x"}])
    )
    (i,) = rep.interruptions
    assert i.start == datetime(2027, 1, 5, 23, 0, tzinfo=UTC)
    assert i.end == datetime(2027, 1, 6, 23, 0, tzinfo=UTC)
    assert i.reference == "x"


def test_all_day_event_summer_time_offset():
    rep = _fetch(FakeHass([{"start": "2027-07-06", "end": "2027-07-07"}]))
    assert rep.interruptions[0].start == datetime(2027, 7, 5, 22, 0, tzinfo=UTC)


def test_not_configured():
    for entity in (None, "", "  "):
        hass = FakeHass([])
        assert _fetch(hass, entity).status is SourceStatus.NOT_CONFIGURED
        assert hass.calls == []


def test_missing_and_unavailable_entity():
    for state in (None, "unavailable"):
        rep = _fetch(FakeHass([], state=state))
        assert rep.status is SourceStatus.UNAVAILABLE
        assert rep.detail and ENTITY in rep.detail
        assert rep.fetched_at is None


def test_service_failure_never_raises():
    rep = _fetch(FakeHass([], raises=RuntimeError("boom")))
    assert rep.status is SourceStatus.UNAVAILABLE
    assert "boom" in rep.detail


def test_bad_events_skipped_and_empty_ok():
    rep = _fetch(FakeHass(["x", {"start": "nonsense"}, {"end": "2027-01-06"}]))
    assert rep.status is SourceStatus.OK
    assert rep.interruptions == ()
