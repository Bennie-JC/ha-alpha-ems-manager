"""Tests for the grid outage source (no network)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.sources import outages
from custom_components.alpha_ems_manager.ems.emergency_reserve.sources.outages import (
    GridOutageSource,
    parse_outages,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    SourceStatus,
)

NOW = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
PC = "1234"


def _ms(dt):
    return int(dt.timestamp() * 1000)


def _feat(oid, pcs, **kw):
    attrs = {
        "OBJECTID": oid,
        "STORING_GETROFFEN_POSTCODES": pcs,
        "STORING_DATUM_GEMELD": _ms(NOW - timedelta(hours=1)),
        "STORING_DATUM_EIND": None,
        "STORING_DATUM_SCHATTING": None,
        "STORING_TYPE": "Ongeplande storing",
    }
    attrs.update(kw)
    return {"attributes": attrs}


def test_exact_pc4_matching():
    payload = {
        "features": [
            _feat(1, "1234"),
            _feat(2, "9999; 1234, 8888"),
            _feat(3, "11234"),
            _feat(4, "2123"),
            _feat(5, "12345"),
            _feat(6, "1234AB 1234CD"),
        ]
    }
    refs = [i.reference for i in parse_outages(payload, PC, NOW)]
    assert refs == ["1", "2", "6"]
    assert "3" not in refs and "4" not in refs


def test_ended_dropped_and_dates_utc():
    payload = {
        "features": [
            _feat(1, PC, STORING_DATUM_EIND=_ms(NOW - timedelta(minutes=5))),
            _feat(2, PC, STORING_DATUM_EIND=_ms(NOW + timedelta(hours=2))),
            _feat(
                3,
                PC,
                STORING_DATUM_SCHATTING=_ms(NOW + timedelta(hours=3)),
                STORING_TYPE="Geplande werkzaamheden",
            ),
        ]
    }
    got = parse_outages(payload, PC, NOW)
    assert [i.reference for i in got] == ["2", "3"]
    assert got[0].end == NOW + timedelta(hours=2)
    assert got[0].start.tzinfo is UTC
    assert got[0].planned is False
    assert got[1].expected_duration == timedelta(hours=4)
    assert got[1].planned is True


def test_parse_rejects_bad_payload():
    with pytest.raises(ValueError, match="feature list"):
        parse_outages({"nope": 1}, PC, NOW)


class _Resp:
    def __init__(self, payload, status=200, delay=0):
        self._p, self.status, self._d = payload, status, delay

    async def __aenter__(self):
        if self._d:
            await asyncio.sleep(self._d)
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self._p


class _Session:
    def __init__(self, resp=None, exc=None):
        self.calls = []
        self._resp, self._exc = resp, exc

    def get(self, url, params=None):
        self.calls.append((url, params))
        if self._exc:
            raise self._exc
        return self._resp


async def test_fetch_ok_and_query_contains_only_pc4():
    s = _Session(_Resp({"features": [_feat(1, PC)]}))
    rep = await GridOutageSource(s, "liander", PC).async_fetch(NOW)
    assert rep.status is SourceStatus.OK
    assert len(rep.interruptions) == 1
    params = s.calls[0][1]
    assert params["f"] == "json" and params["outFields"] == "*"
    assert params["where"] == "STORING_GETROFFEN_POSTCODES LIKE '%1234%'"


async def test_poll_throttle():
    s = _Session(_Resp({"features": []}))
    src = GridOutageSource(s, "liander", PC)
    await src.async_fetch(NOW)
    again = await src.async_fetch(NOW + timedelta(minutes=9))
    assert len(s.calls) == 1 and again.status is SourceStatus.OK
    await src.async_fetch(NOW + timedelta(minutes=10))
    assert len(s.calls) == 2


@pytest.mark.parametrize("dso", ["none", "", None])
async def test_not_configured_dso(dso):
    s = _Session()
    rep = await GridOutageSource(s, dso, PC).async_fetch(NOW)
    assert rep.status is SourceStatus.NOT_CONFIGURED and not s.calls


async def test_no_postcode():
    s = _Session()
    rep = await GridOutageSource(s, "liander", "").async_fetch(NOW)
    assert rep.status is SourceStatus.NOT_CONFIGURED and not s.calls


@pytest.mark.parametrize("pc", ["12", "1234'", "12345", "ab12", "1234 AB"])
async def test_invalid_pc4_never_queried(pc):
    s = _Session()
    rep = await GridOutageSource(s, "liander", pc).async_fetch(NOW)
    assert rep.status is SourceStatus.NOT_CONFIGURED and not s.calls


@pytest.mark.parametrize(
    "dso", ["stedin", "enexis", "westland", "coteq", "rendo", "other"]
)
async def test_unsupported_dso(dso):
    s = _Session()
    rep = await GridOutageSource(s, dso, PC).async_fetch(NOW)
    assert rep.status is SourceStatus.UNAVAILABLE
    assert rep.detail == outages.UNSUPPORTED_DETAIL and not s.calls


async def test_errors_never_raise():
    rep = await GridOutageSource(
        _Session(exc=RuntimeError("x")), "liander", PC
    ).async_fetch(NOW)
    assert rep.status is SourceStatus.ERROR
    rep = await GridOutageSource(
        _Session(_Resp({}, status=500)), "liander", PC
    ).async_fetch(NOW)
    assert rep.status is SourceStatus.ERROR
    rep = await GridOutageSource(
        _Session(_Resp({"error": {}})), "liander", PC
    ).async_fetch(NOW)
    assert rep.status is SourceStatus.ERROR
    rep = await GridOutageSource(_Session(_Resp([1])), "liander", PC).async_fetch(NOW)
    assert rep.status is SourceStatus.ERROR


async def test_timeout_is_unavailable(monkeypatch):
    monkeypatch.setattr(outages, "TIMEOUT_S", 0.01)
    s = _Session(_Resp({"features": []}, delay=1))
    rep = await GridOutageSource(s, "liander", PC).async_fetch(NOW)
    assert rep.status is SourceStatus.UNAVAILABLE
