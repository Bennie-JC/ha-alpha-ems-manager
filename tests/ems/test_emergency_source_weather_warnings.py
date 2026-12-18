"""Tests for the weather-warnings emergency reserve source (no network)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.sources import (
    weather_warnings as ww,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    SourceStatus,
    WarningLevel,
)

NOW = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
# Invented square around (10.0, 20.0); not a real location.
INSIDE = (10.0, 20.0)
OUTSIDE = (11.0, 20.0)
SQUARE = "9.5,19.5 9.5,20.5 10.5,20.5 10.5,19.5 9.5,19.5"
FAR_SQUARE = "50.0,50.0 50.0,51.0 51.0,51.0 51.0,50.0 50.0,50.0"


def _info(**over):
    info = {
        "language": "nl-NL",
        "category": "Met",
        "event": "Wind",
        "severity": "Moderate",
        "onset": "2030-01-10T10:00:00+00:00",
        "effective": "2030-01-10T09:00:00+00:00",
        "expires": "2030-01-10T20:00:00+00:00",
        "parameter": [
            {"valueName": "awareness_level", "value": "2; Yellow"},
            {"valueName": "awareness_type", "value": "1; Wind"},
        ],
        "area": [
            {
                "areaDesc": "Testgebied",
                "polygon": SQUARE,
                "geocode": [{"valueName": "EMMA_ID", "value": "X1"}],
            }
        ],
    }
    info.update(over)
    return info


def _alert(info=None, infos=None, **over):
    alert = {
        "identifier": "id-1",
        "msgType": "Alert",
        "status": "Actual",
        "sent": "2030-01-10T08:00:00+00:00",
        "info": infos or [info or _info()],
    }
    alert.update(over)
    return {"alert": alert}


def _payload(*alerts):
    return {"warnings": list(alerts)}


def _params(level, kind):
    return [
        {"valueName": "awareness_level", "value": level},
        {"valueName": "awareness_type", "value": kind},
    ]


def test_inside_polygon_yields_warning():
    (w,) = ww.parse_cap_feed(_payload(_alert()), *INSIDE, NOW)
    assert w.level is WarningLevel.YELLOW
    assert w.phenomenon == "wind"
    assert w.area == "Testgebied"
    assert w.valid_from == datetime(2030, 1, 10, 10, tzinfo=UTC)
    assert w.valid_to == datetime(2030, 1, 10, 20, tzinfo=UTC)


def test_outside_polygon_and_missing_polygon_skipped():
    no_poly = _info(area=[{"areaDesc": "Zonder"}])
    far = _info(area=[{"areaDesc": "Ver", "polygon": FAR_SQUARE}])
    assert (
        ww.parse_cap_feed(
            _payload(_alert(), _alert(no_poly), _alert(far)), *OUTSIDE, NOW
        )
        == ()
    )


@pytest.mark.parametrize(
    ("raw", "level"),
    [
        ("3; ORANGE", WarningLevel.ORANGE),
        ("4; Red", WarningLevel.RED),
        ("2; yellow", WarningLevel.YELLOW),
    ],
)
def test_colours(raw, level):
    info = _info(parameter=_params(raw, "6; Snow/Ice"))
    (w,) = ww.parse_cap_feed(_payload(_alert(info)), *INSIDE, NOW)
    assert w.level is level
    assert w.phenomenon == "snow/ice"


@pytest.mark.parametrize("raw", ["1; green", "1", "9; purple", None])
def test_green_and_unknown_ignored(raw):
    info = _info(parameter=_params(raw, "1; Wind"))
    assert ww.parse_cap_feed(_payload(_alert(info)), *INSIDE, NOW) == ()


def test_filters_expired_category_status_cancel():
    cases = [
        _alert(_info(expires="2030-01-10T11:00:00+00:00")),
        _alert(_info(category="Safety")),
        _alert(status="Test"),
        _alert(msgType="Cancel"),
    ]
    assert ww.parse_cap_feed(_payload(*cases), *INSIDE, NOW) == ()


def test_prefers_nl_info_else_first():
    en = _info(language="en-GB", parameter=_params("4; red", "1; Wind"))
    nl = _info(language="nl-NL")
    (w,) = ww.parse_cap_feed(_payload(_alert(infos=[en, nl])), *INSIDE, NOW)
    assert w.level is WarningLevel.YELLOW
    de = _info(language="de-DE", parameter=_params("3; orange", "1; Wind"))
    fr = _info(language="fr-FR")
    (w,) = ww.parse_cap_feed(_payload(_alert(infos=[de, fr])), *INSIDE, NOW)
    assert w.level is WarningLevel.ORANGE


@pytest.mark.parametrize("payload", [None, [], {}, {"warnings": "x"}, "text"])
def test_malformed_payload_raises_value_error(payload):
    with pytest.raises(ValueError, match="unexpected payload"):
        ww.parse_cap_feed(payload, *INSIDE, NOW)


def test_malformed_entries_are_skipped():
    payload = _payload(
        "junk",
        {"alert": "junk"},
        {"alert": {"status": "Actual", "info": "x"}},
        _alert(),
    )
    assert len(ww.parse_cap_feed(payload, *INSIDE, NOW)) == 1


# ---- fetching with a fake session ----


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def read(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, dict(headers or {})))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _ok(payload, headers=None):
    return FakeResponse(200, json.dumps(payload).encode(), headers)


def _source(session, key=None):
    return ww.WeatherWarningsSource(session, *INSIDE, key)


async def test_fetch_ok_and_poll_limit():
    session = FakeSession(_ok(_payload(_alert())))
    src = _source(session)
    report = await src.async_fetch(NOW)
    assert report.status is SourceStatus.OK
    assert report.source_id == "weather_warnings"
    assert report.max_age == timedelta(minutes=60)
    assert len(report.warnings) == 1
    again = await src.async_fetch(NOW + timedelta(minutes=14))
    assert len(session.calls) == 1
    assert again.warnings == report.warnings
    assert again.fetched_at == NOW


async def test_cached_warnings_drop_when_expired():
    session = FakeSession(_ok(_payload(_alert())))
    src = _source(session)
    await src.async_fetch(NOW + timedelta(hours=7, minutes=50))
    later = NOW + timedelta(hours=8, minutes=1)  # past expires 20:00
    report = await src.async_fetch(later)
    assert report.warnings == ()
    assert len(session.calls) == 1


async def test_304_keeps_cached_and_refreshes_fetched_at():
    session = FakeSession(
        _ok(
            _payload(_alert()),
            {"ETag": '"abc"', "Last-Modified": "Thu, 10 Jan 2030 11:00:00 GMT"},
        ),
        FakeResponse(304),
    )
    src = _source(session)
    first = await src.async_fetch(NOW)
    later = NOW + timedelta(minutes=16)
    report = await src.async_fetch(later)
    assert len(session.calls) == 2
    headers = session.calls[1][1]
    assert headers["If-None-Match"] == '"abc"'
    assert headers["If-Modified-Since"] == "Thu, 10 Jan 2030 11:00:00 GMT"
    assert report.status is SourceStatus.OK
    assert report.warnings == first.warnings
    assert report.fetched_at == later


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(500),
        FakeResponse(200, b"not json"),
        FakeResponse(200, b'{"nope": 1}'),
        TimeoutError(),
        OSError("boom"),
    ],
)
async def test_errors_never_raise(response):
    src = _source(FakeSession(response))
    report = await src.async_fetch(NOW)
    assert report.status is SourceStatus.ERROR
    assert report.detail
    assert report.warnings == ()


async def test_no_fallback_without_key():
    session = FakeSession(FakeResponse(500))
    await _source(session).async_fetch(NOW)
    assert len(session.calls) == 1


async def test_fallback_with_key():
    session = FakeSession(
        FakeResponse(503),
        _ok({"files": [{"filename": "warn.json"}]}),
        _ok({"temporaryDownloadUrl": "https://example.invalid/dl"}),
        _ok(_payload(_alert())),
    )
    report = await _source(session, "test-key").async_fetch(NOW)
    assert report.status is SourceStatus.OK
    assert len(report.warnings) == 1
    urls = [c[0] for c in session.calls]
    assert (
        "knmi-public-weather-warnings/versions/1.0/files?orderBy=lastModified&sorting=desc&maxKeys=1"
        in urls[1]
    )
    assert "waarschuwingen_nederland_48h" not in "".join(urls)
    assert session.calls[1][1]["Authorization"] == "test-key"
    assert "Authorization" not in session.calls[3][1]


async def test_fallback_unexpected_shape_is_error():
    session = FakeSession(FakeResponse(503), _ok({"files": []}))
    report = await _source(session, "test-key").async_fetch(NOW)
    assert report.status is SourceStatus.ERROR
    assert "KNMI fallback" in report.detail


async def test_knmi_listing_404_is_unhealthy_and_does_not_raise():
    session = FakeSession(FakeResponse(404), FakeResponse(404))
    report = await _source(session, "test-key").async_fetch(NOW)
    assert report.status is SourceStatus.ERROR
    assert "feed returned HTTP 404" in report.detail
    assert "KNMI fallback: KNMI Open Data returned HTTP 404" in report.detail
    assert len(session.calls) == 2
    assert "test-key" not in report.detail


async def test_knmi_download_404_is_unhealthy_and_does_not_raise():
    session = FakeSession(
        FakeResponse(404),
        _ok({"files": [{"filename": "w.json"}]}),
        _ok({"temporaryDownloadUrl": "https://dl.example/w.json"}),
        FakeResponse(404),
    )
    report = await _source(session, "test-key").async_fetch(NOW)
    assert report.status is SourceStatus.ERROR
    assert "KNMI fallback: KNMI Open Data returned HTTP 404" in report.detail
    assert len(session.calls) == 4
    assert "dl.example" not in report.detail


async def test_cancelled_error_propagates():
    src = _source(FakeSession(asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await src.async_fetch(NOW)


async def test_error_detail_never_embeds_url_or_coordinates():
    secret = f"https://x.example/feed?lat={INSIDE[0]}&key=SECRET"
    src = _source(FakeSession(OSError(secret)))
    report = await src.async_fetch(NOW)
    assert report.detail == "OSError"
    assert "SECRET" not in report.detail


async def test_first_failure_logs_warning_then_debug(caplog):
    import logging

    session = FakeSession(FakeResponse(500), FakeResponse(500), _ok(_payload()))
    src = _source(session)
    with caplog.at_level(logging.DEBUG, logger=ww.__name__):
        await src.async_fetch(NOW)
        await src.async_fetch(NOW + timedelta(minutes=20))
    levels = [r.levelno for r in caplog.records if "failed" in r.getMessage()]
    assert levels == [logging.WARNING, logging.DEBUG]
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger=ww.__name__):
        await src.async_fetch(NOW + timedelta(minutes=40))  # success resets
    session.responses.append(FakeResponse(500))
    with caplog.at_level(logging.DEBUG, logger=ww.__name__):
        await src.async_fetch(NOW + timedelta(minutes=60))
    assert [r.levelno for r in caplog.records if "failed" in r.getMessage()] == [
        logging.WARNING
    ]


async def test_failed_poll_keeps_last_good_report_within_grace():
    session = FakeSession(_ok(_payload(_alert())), FakeResponse(500))
    src = _source(session)
    first = await src.async_fetch(NOW)
    later = NOW + timedelta(minutes=20)
    report = await src.async_fetch(later)
    assert report.status is SourceStatus.ERROR
    assert report.fetched_at == first.fetched_at == NOW
    assert report.warnings == first.warnings
    assert report.detail == "feed returned HTTP 500"


async def test_failed_poll_filters_expired_warnings_of_kept_report():
    session = FakeSession(_ok(_payload(_alert())), FakeResponse(500))
    src = _source(session)
    await src.async_fetch(NOW + timedelta(hours=7, minutes=50))
    report = await src.async_fetch(NOW + timedelta(hours=8, minutes=5))
    assert report.status is SourceStatus.ERROR
    assert report.fetched_at is not None
    assert report.warnings == ()


# ---- own time budget, fallback and grace (issue 2150) ----


class _SlowResponse(FakeResponse):
    """A response whose body never arrives within the test's budget."""

    async def __aenter__(self):
        await asyncio.sleep(30)
        return self


async def test_source_declares_a_budget_above_its_own_worst_case():
    assert ww.WeatherWarningsSource.timeout_s > ww.FETCH_BUDGET_S
    assert ww.FETCH_BUDGET_S >= 3 * ww.REQUEST_TIMEOUT_S


async def test_primary_timeout_still_reaches_the_fallback():
    session = FakeSession(
        TimeoutError(),
        _ok({"files": [{"filename": "warn.json"}]}),
        _ok({"temporaryDownloadUrl": "https://example.invalid/dl"}),
        _ok(_payload(_alert())),
    )
    report = await _source(session, "test-key").async_fetch(NOW)
    assert report.status is SourceStatus.OK
    assert len(session.calls) == 4


async def test_own_budget_hit_keeps_the_last_good_report_with_cause(monkeypatch):
    src = _source(FakeSession(_ok(_payload(_alert()))))
    first = await src.async_fetch(NOW)
    assert first.status is SourceStatus.OK
    monkeypatch.setattr(ww, "FETCH_BUDGET_S", 0.01)
    src._session = FakeSession(_SlowResponse())
    later = NOW + ww.POLL_INTERVAL + timedelta(minutes=1)
    report = await src.async_fetch(later)
    assert report.status is SourceStatus.ERROR
    assert report.detail == "timeout"
    assert report.fetched_at == NOW
    assert len(report.warnings) == 1


async def test_own_budget_hit_without_history_is_a_plain_timeout_error(monkeypatch):
    monkeypatch.setattr(ww, "FETCH_BUDGET_S", 0.01)
    report = await _source(FakeSession(_SlowResponse())).async_fetch(NOW)
    assert report.status is SourceStatus.ERROR and report.detail == "timeout"


class _HangThenTimeout(FakeResponse):
    """A primary request that hangs past the refresher default, then times out."""

    async def __aenter__(self):
        await asyncio.sleep(0.05)
        raise TimeoutError


async def test_hanging_primary_then_fallback_is_ok_through_the_refresher():
    # The refresher default (0.01 s) stands in for the old 10 s cap: the primary
    # outlasts it, so only the source's own budget lets the fallback run.
    session = FakeSession(
        _HangThenTimeout(),
        _ok({"files": [{"filename": "warn.json"}]}),
        _ok({"temporaryDownloadUrl": "https://example.invalid/dl"}),
        _ok(_payload(_alert())),
    )
    refresher = rt.SourceRefresher([_source(session, "test-key")], timeout_s=0.01)
    report = (await refresher.async_refresh(NOW))[0]
    assert report.status is SourceStatus.OK
    assert len(report.warnings) == 1
    assert len(session.calls) == 4
