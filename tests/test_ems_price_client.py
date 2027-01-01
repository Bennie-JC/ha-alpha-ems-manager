"""Tests for the injected HTTP price client (no network)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import aiohttp

from custom_components.alpha_ems_manager.ems_price_client import (
    BACKOFF_CAP_S,
    OUTAGE_REWARN_AFTER,
    RETRY_AFTER_CAP_S,
    PriceHttpClient,
    backoff_delay,
    parse_retry_after,
)

NOW = datetime(2030, 1, 1, 12, 0, 0, tzinfo=UTC)


class _Resp:
    def __init__(self, status, body="", headers=None):
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def text(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Raise:
    def __init__(self, exc):
        self._exc = exc

    async def __aenter__(self):
        raise self._exc

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.script.pop(0)


def _client(script, **kw):
    sleeps = []

    async def sleep(s):
        sleeps.append(s)

    session = _Session(script)
    client = PriceHttpClient(
        session, sleep=sleep, now=lambda: NOW, rng=lambda: 0.0, **kw
    )
    return client, session, sleeps


async def test_429_retry_after_seconds_waits_that_long():
    client, session, sleeps = _client(
        [_Resp(429, headers={"Retry-After": "120"}), _Resp(200, "data")]
    )
    result = await client.fetch("https://example.invalid/x")
    assert result.ok and result.body == "data"
    assert sleeps == [120.0]
    assert len(session.calls) == 2


async def test_retry_after_http_date_and_cap():
    assert parse_retry_after("Tue, 01 Jan 2030 12:01:00 GMT", NOW) == 60.0
    assert parse_retry_after("999999", NOW) == RETRY_AFTER_CAP_S
    assert parse_retry_after("garbage", NOW) is None
    assert parse_retry_after("-5", NOW) == 0.0
    assert parse_retry_after(None, NOW) is None


async def test_timeout_then_success_one_retry():
    client, session, sleeps = _client([_Raise(TimeoutError()), _Resp(200, "ok")])
    result = await client.fetch("https://example.invalid/x")
    assert result.ok
    assert len(session.calls) == 2
    assert len(sleeps) == 1


async def test_three_failures_return_failure_without_raising():
    client, session, sleeps = _client(
        [
            _Raise(TimeoutError()),
            _Raise(aiohttp.ClientConnectionError()),
            _Resp(503),
        ]
    )
    result = await client.fetch("https://example.invalid/x")
    assert not result.ok
    assert result.status == 503
    assert len(session.calls) == 3
    assert len(sleeps) == 2  # no sleep after the last attempt


async def test_unexpected_exception_is_contained():
    client, _, _ = _client([_Raise(ValueError("boom"))] * 3)
    result = await client.fetch("https://example.invalid/x")
    assert not result.ok and result.error.startswith("unexpected")


async def test_404_is_not_retried():
    client, session, sleeps = _client([_Resp(404)])
    result = await client.fetch("https://example.invalid/x")
    assert not result.ok and result.status == 404
    assert len(session.calls) == 1
    assert sleeps == []


def _warnings(caplog):
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_404_logs_no_warning(caplog):
    caplog.set_level(logging.DEBUG)
    client, _, _ = _client([_Resp(404)])
    await client.fetch("https://example.invalid/x")
    assert _warnings(caplog) == []


async def test_204_logs_no_warning(caplog):
    caplog.set_level(logging.DEBUG)
    client, _, _ = _client([_Resp(204)])
    result = await client.fetch("https://example.invalid/x")
    assert result.ok
    assert _warnings(caplog) == []


async def test_403_logs_one_warning(caplog):
    caplog.set_level(logging.DEBUG)
    client, _, _ = _client([_Resp(403)])
    await client.fetch("https://example.invalid/x")
    assert len(_warnings(caplog)) == 1


async def test_5xx_exhaustion_still_warns(caplog):
    caplog.set_level(logging.DEBUG)
    client, _, _ = _client([_Resp(500)] * 3)
    await client.fetch("https://example.invalid/x")
    assert len(_warnings(caplog)) == 1


async def test_429_retries_then_warns_once(caplog):
    caplog.set_level(logging.DEBUG)
    client, session, _ = _client([_Resp(429)] * 3)
    await client.fetch("https://example.invalid/x")
    assert len(session.calls) == 3
    assert len(_warnings(caplog)) == 1


def test_backoff_grows_and_is_capped_and_uses_rng():
    delays = [backoff_delay(n, lambda: 0.0) for n in range(4)]
    assert delays == [2.0, 4.0, 8.0, 16.0]
    assert backoff_delay(2, lambda: 1.0) > backoff_delay(2, lambda: 0.0)
    assert backoff_delay(20, lambda: 1.0) == BACKOFF_CAP_S


async def test_logs_never_contain_query_or_token(caplog):
    caplog.set_level(logging.DEBUG)
    client, _, _ = _client([_Resp(500), _Resp(500), _Resp(500)])
    await client.fetch("https://example.invalid/api/p?token=SECRET123&a=1")
    text = caplog.text
    assert "example.invalid/api/p" in text
    assert "SECRET123" not in text and "token" not in text and "?" not in text


def _records(caplog, level):
    return [r for r in caplog.records if r.levelno == level]


async def test_5xx_outage_warns_once_then_debug_then_info_on_recovery(caplog):
    caplog.set_level(logging.DEBUG)
    clock = [NOW]

    async def sleep(_s):
        return None

    session = _Session([_Resp(503)] * 9 + [_Resp(200, "ok")] + [_Resp(502)] * 3)
    client = PriceHttpClient(
        session, sleep=sleep, now=lambda: clock[0], rng=lambda: 0.0
    )
    url = "https://energy-charts.invalid/x?token=SECRET"
    for _ in range(3):
        assert not (await client.fetch(url)).ok
        clock[0] += timedelta(minutes=15)
    assert len(_records(caplog, logging.WARNING)) == 1
    assert _records(caplog, logging.INFO) == []
    assert (await client.fetch(url)).ok
    assert len(_records(caplog, logging.INFO)) == 1
    # A new episode after the recovery warns again.
    await client.fetch(url)
    assert len(_records(caplog, logging.WARNING)) == 2
    assert "SECRET" not in caplog.text


async def test_long_outage_warns_again_after_the_threshold(caplog):
    caplog.set_level(logging.DEBUG)
    clock = [NOW]

    async def sleep(_s):
        return None

    client = PriceHttpClient(
        _Session([_Resp(504)] * 12),
        sleep=sleep,
        now=lambda: clock[0],
        rng=lambda: 0.0,
    )
    url = "https://energy-charts.invalid/x"
    await client.fetch(url)
    clock[0] += OUTAGE_REWARN_AFTER - timedelta(minutes=1)
    await client.fetch(url)
    assert len(_warnings(caplog)) == 1
    clock[0] += timedelta(minutes=1)
    await client.fetch(url)
    assert len(_warnings(caplog)) == 2
    await client.fetch(url)
    assert len(_warnings(caplog)) == 2


async def test_outage_episodes_are_per_host(caplog):
    caplog.set_level(logging.DEBUG)
    client, _, _ = _client([_Resp(503)] * 6)
    await client.fetch("https://a.invalid/x")
    await client.fetch("https://b.invalid/x")
    assert len(_warnings(caplog)) == 2
