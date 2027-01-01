"""PriceService: publication-aware policy, store-first refresh, token hygiene."""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager import ems_price_service as svc
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems_price_client import FetchResult

TODAY = date(2026, 6, 15)
TOMORROW = date(2026, 6, 16)
TOKEN = "secret-token-123"


def _local(hour: int, minute: int = 0, day: date = TODAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=MARKET_TZ)


def _day(d: date, source: str = "nordpool", complete: bool = True) -> PriceDay:
    quarters = market_day_quarters(d)
    if not complete:
        quarters = quarters[:10]
    return PriceDay(
        d,
        source,
        tuple((q, 0.1) for q in quarters),
        complete,
        None if complete else "missing quarters",
    )


class FakeStore:
    def __init__(self, complete: tuple[date, ...] = ()) -> None:
        self.days = {d: (_day(d), None) for d in complete}

    def missing_days(self, window):
        return [d for d in window if d not in self.days]

    def put_day(self, day: PriceDay, fetched_at: datetime) -> bool:
        if not day.complete:
            return False
        self.days[day.day] = (day, fetched_at)
        return True


class FakeClient:
    """Maps a URL fragment to a body; records every call."""

    def __init__(self, bodies: dict[str, str | FetchResult | None]) -> None:
        self.bodies = bodies
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def fetch(self, url, *, params=None, headers=None) -> FetchResult:
        self.calls.append((url, dict(params or {})))
        for key, body in self.bodies.items():
            if key in url:
                if isinstance(body, FetchResult):
                    return body
                if body is None:
                    return FetchResult(ok=False, status=503, error="http_503")
                return FetchResult(ok=True, body=body, status=200)
        return FetchResult(ok=False, error="no_route")


@pytest.fixture(autouse=True)
def _parsers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Body is JSON {"source": name, "complete": bool}; parse it to a PriceDay."""

    def make(name: str):
        def parse(document: Any, day: date, *args: Any) -> PriceDay:
            data = json.loads(document) if isinstance(document, str) else document
            return _day(day, name, data["complete"])

        return parse

    monkeypatch.setattr(svc, "parse_nordpool", make("nordpool"))
    monkeypatch.setattr(svc, "parse_energycharts", make("energycharts"))
    monkeypatch.setattr(svc, "parse_entsoe", make("entsoe"))


OK = json.dumps({"complete": True})
BAD = json.dumps({"complete": False})


# --- policy -------------------------------------------------------------------


def test_today_missing_is_immediate() -> None:
    now = _local(9)
    assert svc.next_attempt(now, set()) == now


def test_tomorrow_missing_before_first_attempt_waits_for_1245() -> None:
    assert svc.next_attempt(_local(9), {TODAY}) == _local(12, 45)


def test_tomorrow_missing_in_burst_is_about_twelve_minutes() -> None:
    now = _local(12, 50)
    assert svc.next_attempt(now, {TODAY}) == now + timedelta(minutes=12)
    jittered = svc.next_attempt(now, {TODAY}, jitter=0.5)
    assert jittered == now + timedelta(minutes=13)


@pytest.mark.parametrize(
    ("hour", "minute", "wait"),
    [
        (15, 0, timedelta(minutes=15)),
        (15, 30, timedelta(minutes=15)),
        (22, 59, timedelta(minutes=15)),
        (23, 0, timedelta(hours=1)),
        (23, 30, timedelta(hours=1)),
    ],
)
def test_after_burst_is_quarter_hourly_until_late_cutoff(
    hour: int, minute: int, wait: timedelta
) -> None:
    now = _local(hour, minute)
    assert svc.next_attempt(now, {TODAY}) == now + wait


def test_tomorrow_stored_after_burst_polls_for_corrections() -> None:
    both = {TODAY, TOMORROW}
    now = _local(15, 30)
    assert svc.next_attempt(now, both) == now + svc.CORRECTION_INTERVAL
    # Close to the next first attempt, that attempt wins.
    late = _local(23, 50)
    assert svc.next_attempt(late, both) == late + svc.CORRECTION_INTERVAL
    near = _local(12, 30)
    assert svc.next_attempt(near, both) == _local(12, 45)


def test_correction_interval_is_modest() -> None:
    assert timedelta(minutes=15) <= svc.CORRECTION_INTERVAL <= timedelta(hours=1)


@pytest.mark.parametrize(
    ("failures", "expected"),
    [(1, 900.0), (3, 900.0), (5, 960.0), (8, 3600.0)],
)
def test_failure_backoff_still_lengthens_late_wait(
    failures: int, expected: float
) -> None:
    now = _local(15, 30)
    got = svc.next_attempt(now, {TODAY}, failures)
    assert (got - now).total_seconds() == expected
    floor = svc.next_attempt(now, {TODAY}, 1, min_interval_s=2000.0)
    assert (floor - now).total_seconds() == 2000.0


@pytest.mark.parametrize(
    ("day", "utc_hour", "utc_minute", "wait"),
    [
        # Spring forward 2026-03-29 (CET UTC+1 -> CEST UTC+2 at 01:00 UTC)
        (date(2026, 3, 29), 12, 59, timedelta(minutes=12)),  # 14:59 local
        (date(2026, 3, 29), 13, 0, timedelta(minutes=15)),  # 15:00 local
        (date(2026, 3, 29), 20, 59, timedelta(minutes=15)),  # 22:59 local
        (date(2026, 3, 29), 21, 0, timedelta(hours=1)),  # 23:00 local
        # Fall back 2026-10-25 (CEST UTC+2 -> CET UTC+1)
        (date(2026, 10, 25), 13, 59, timedelta(minutes=12)),  # 14:59 local
        (date(2026, 10, 25), 14, 0, timedelta(minutes=15)),  # 15:00 local
        (date(2026, 10, 25), 21, 59, timedelta(minutes=15)),  # 22:59 local
        (date(2026, 10, 25), 22, 0, timedelta(hours=1)),  # 23:00 local
    ],
)
def test_late_boundaries_are_market_local_on_dst_days(
    day: date, utc_hour: int, utc_minute: int, wait: timedelta
) -> None:
    now = datetime(day.year, day.month, day.day, utc_hour, utc_minute, tzinfo=UTC)
    assert svc.next_attempt(now, {day}) == now + wait


def test_both_complete_waits_for_next_1245_or_the_correction_poll() -> None:
    both = {TODAY, TOMORROW}
    assert svc.next_attempt(_local(9), both) == _local(9) + svc.CORRECTION_INTERVAL
    assert svc.next_attempt(_local(12, 40), both) == _local(12, 45)
    assert svc.next_attempt(_local(14), both) == _local(14) + svc.CORRECTION_INTERVAL
    assert svc.next_attempt(_local(12, 50, TOMORROW), {TOMORROW}) == _local(
        12, 50, TOMORROW
    ) + timedelta(minutes=12)


def test_at_most_five_attempts_between_1245_and_1345() -> None:
    now = _local(12, 50)
    end = _local(13, 45)
    attempts = 0
    while now < end:
        attempts += 1
        now = svc.next_attempt(now, {TODAY}, jitter=0.0)
    assert attempts <= 5


def test_failure_streak_backs_off_up_to_cap() -> None:
    now = _local(9)
    waits = [
        (svc.next_attempt(now, set(), n) - now).total_seconds() for n in range(1, 9)
    ]
    assert waits == sorted(waits)
    assert waits[0] >= 35.0
    assert waits[-1] == svc.FAILURE_CAP_S


def test_failure_wait_never_below_source_minimum() -> None:
    now = _local(9)
    got = svc.next_attempt(now, set(), 1, min_interval_s=500.0)
    assert (got - now).total_seconds() == 500.0


def test_policy_needs_aware_time() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        svc.next_attempt(datetime(2026, 6, 15, 9), set())


# --- refresh ------------------------------------------------------------------


async def test_both_days_stored_makes_no_http_call() -> None:
    client = FakeClient({})
    service = svc.PriceService(FakeStore((TODAY, TOMORROW)), client)
    status = await service.async_refresh(_local(13))
    assert client.calls == []
    assert status.http_calls == 0
    assert status.next_attempt == _local(13) + svc.CORRECTION_INTERVAL


async def test_primary_wins_and_is_stored_with_fetched_at() -> None:
    store = FakeStore()
    client = FakeClient({"nordpool": OK, "energy-charts": OK})
    now = _local(13).astimezone(UTC)
    status = await svc.PriceService(store, client).async_refresh(now)
    # One per missing day; the second source is fetched once for the check only
    # (the second day is held back by its minimum interval).
    assert status.http_calls == 3
    assert [u for u, _ in client.calls if "nordpool" not in u].__len__() == 1
    assert store.days[TODAY][0].source == "nordpool"
    assert store.days[TODAY][1] == now
    assert status.failures == 0


async def test_fallback_is_stored_with_source_name() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": None, "energy-charts": OK})
    now = _local(13)
    status = await svc.PriceService(store, client).async_refresh(now)
    day, fetched_at = store.days[TOMORROW]
    assert day.source == "energycharts"
    assert fetched_at == now
    assert status.days[0].source == "energycharts"
    assert status.days[0].attempts[0] == ("nordpool", False, "fetch failed: http_503")


async def test_incomplete_primary_falls_back() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": BAD, "energy-charts": OK})
    await svc.PriceService(store, client).async_refresh(_local(13))
    assert store.days[TOMORROW][0].source == "energycharts"


async def test_failure_streak_counts_and_resets() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": None, "energy-charts": None})
    service = svc.PriceService(store, client)
    first = await service.async_refresh(_local(13))
    assert first.failures == 1
    assert first.errors
    second = await service.async_refresh(_local(13, 5))
    assert second.failures == 2
    assert second.next_attempt - _local(13, 5) >= timedelta(seconds=120)
    client.bodies["nordpool"] = OK
    third = await service.async_refresh(_local(13, 20))
    assert third.failures == 0
    assert TOMORROW in store.days


async def test_energycharts_minimum_interval_is_respected() -> None:
    store = FakeStore()
    client = FakeClient({"nordpool": None, "energy-charts": OK})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(_local(13))
    ec_calls = [c for c in client.calls if "energy-charts" in c[0]]
    assert len(ec_calls) == 1  # second day is held back, not sent within 35 s
    assert status.days[1].stored is False
    assert status.days[1].attempts[1] == (
        "energycharts",
        False,
        "fetch failed: min_interval",
    )
    await service.async_refresh(_local(13) + timedelta(seconds=36))
    assert len([c for c in client.calls if "energy-charts" in c[0]]) == 2
    assert TOMORROW in store.days


async def test_entsoe_only_with_token() -> None:
    order = ("nordpool", "energycharts", "entsoe")
    assert svc.PriceService(
        FakeStore(), FakeClient({}), source_order=order
    ).sources == (
        "nordpool",
        "energycharts",
    )
    with_token = svc.PriceService(
        FakeStore(), FakeClient({}), source_order=order, entsoe_token=f" {TOKEN} "
    )
    assert with_token.sources == order


async def test_entsoe_only_service_gets_late_cadence_and_min_interval() -> None:
    client = FakeClient({"entsoe": OK})
    service = svc.PriceService(
        FakeStore((TODAY,)),
        client,
        source_order=("entsoe",),
        entsoe_token="x",
    )
    assert service.sources == ("entsoe",)
    now = _local(15, 30)
    status = await service.async_refresh(now)
    assert status.next_attempt == now + svc.CORRECTION_INTERVAL  # tomorrow stored
    assert len(client.calls) == 1
    assert svc.MIN_INTERVAL_S["entsoe"] >= 35.0

    # Tomorrow still missing (never publishes): same 15 min cadence applies.
    stuck = svc.PriceService(
        FakeStore((TODAY,)),
        FakeClient({"entsoe": BAD}),
        source_order=("entsoe",),
        entsoe_token="x",
    )
    s1 = await stuck.async_refresh(now)
    assert s1.next_attempt >= now + timedelta(minutes=15)
    assert s1.next_attempt == svc.next_attempt(
        now, {TODAY}, s1.failures, min_interval_s=svc.DEFAULT_MIN_INTERVAL_S
    )
    # A second refresh inside MIN_INTERVAL_S does not hit the client again.
    calls = len(stuck._client.calls)
    await stuck.async_refresh(now + timedelta(seconds=10))
    assert len(stuck._client.calls) == calls


async def test_token_in_query_once_and_never_logged_or_in_status(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"web-api.tp.entsoe.eu": None})
    service = svc.PriceService(
        store, client, source_order=("entsoe",), entsoe_token=TOKEN
    )
    with caplog.at_level(logging.DEBUG):
        status = await service.async_refresh(_local(13))
    assert len(client.calls) == 1
    url, params = client.calls[0]
    assert TOKEN not in url
    assert list(params.values()).count(TOKEN) == 1
    assert TOKEN not in repr(status)
    assert TOKEN not in caplog.text


async def test_unparseable_body_is_a_failure_not_an_exception() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": "not json", "energy-charts": OK})
    await svc.PriceService(store, client).async_refresh(_local(13))
    assert store.days[TOMORROW][0].source == "energycharts"


# --- source health and fallback history -----------------------------------------


async def test_fallback_then_recovery_is_recorded() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": None, "energy-charts": OK})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(_local(13))
    assert not status.all_sources_down
    assert service.active_source == "energycharts"
    assert [e.kind for e in service.fallback_history] == ["fallback"]
    health = {h.source: h for h in service.source_health}
    assert health["nordpool"].consecutive_failures == 1
    assert health["energycharts"].last_success == _local(13)

    store.days.pop(TOMORROW)
    client.bodies["nordpool"] = OK
    await service.async_refresh(_local(13, 20))
    assert service.active_source == "nordpool"
    assert [e.kind for e in service.fallback_history] == ["fallback", "recovered"]
    assert service.source_health[0].consecutive_failures == 0


async def test_both_down_flags_all_sources_down_once() -> None:
    store = FakeStore()
    client = FakeClient({"nordpool": None, "energy-charts": None})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(_local(13))
    assert status.all_sources_down
    assert not store.days
    assert all(h.last_failure_reason for h in service.source_health)
    await service.async_refresh(_local(13, 20))
    assert [e.kind for e in service.fallback_history] == ["all_down"]
    client.bodies["nordpool"] = OK
    status = await service.async_refresh(_local(13, 40))
    assert not status.all_sources_down
    assert service.fallback_history[-1].kind == "recovered"


async def test_history_is_bounded_and_holds_no_secrets() -> None:
    class Leaky:
        async def fetch(self, url, *, params=None, headers=None) -> FetchResult:
            return FetchResult(
                ok=False, error=f"boom https://x.example/?securityToken={TOKEN}"
            )

    store = FakeStore((TODAY,))
    service = svc.PriceService(
        store, Leaky(), entsoe_token=TOKEN, source_order=("nordpool", "entsoe")
    )
    await service.async_refresh(_local(13))
    # alternate the active source to generate many events
    for i in range(30):
        service._record_selected("entsoe" if i % 2 == 0 else "nordpool", _local(14))
    assert len(service.fallback_history) == svc.FALLBACK_HISTORY_MAX
    dump = repr(service.fallback_history) + repr(service.source_health)
    assert TOKEN not in dump
    assert "http" not in dump


async def test_unpublished_tomorrow_is_not_all_sources_down() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": None, "energy-charts": None})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(_local(11))
    assert status.failures == 1  # 503 for tomorrow is a real error
    assert not status.all_sources_down
    assert service.fallback_history == ()
    assert service.source_health[0].consecutive_failures == 1


async def test_not_published_tomorrow_keeps_window_cadence() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": NO_CONTENT, "energy-charts": NOT_FOUND})
    service = svc.PriceService(store, client)
    for minute in (0, 15, 30, 45):
        now = _local(14, minute)
        status = await service.async_refresh(now)
        assert status.failures == 0
        expected = svc.next_attempt(
            now, (TODAY,), 0, min_interval_s=svc.DEFAULT_MIN_INTERVAL_S
        )
        assert status.next_attempt == expected
    assert service.failures == 0


async def test_real_error_after_not_published_backs_off() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": NO_CONTENT, "energy-charts": NOT_FOUND})
    service = svc.PriceService(store, client)
    assert (await service.async_refresh(_local(14))).failures == 0
    client.bodies.update({"nordpool": "<html>", "energy-charts": None})
    status = await service.async_refresh(_local(14, 30))
    assert status.failures == 1
    status = await service.async_refresh(_local(15))
    assert status.failures == 2
    assert status.next_attempt - _local(15) >= timedelta(seconds=120)


async def test_mixed_real_error_today_and_not_published_tomorrow_counts() -> None:
    mixed = [
        svc.DayStatus(
            TODAY, False, None, (("nordpool", False, "fetch failed: http_503"),)
        ),
        svc.DayStatus(TOMORROW, False, None, (("nordpool", False, "not_published"),)),
    ]
    assert svc._classify_missing(mixed, [TODAY, TOMORROW]) == "real_error"


def _status(day: date, *reasons: str, ok: bool = False) -> svc.DayStatus:
    return svc.DayStatus(day, False, None, tuple(("nordpool", ok, r) for r in reasons))


def test_classify_missing_rules() -> None:
    days = [TODAY]
    assert svc._classify_missing([_status(TODAY, "min_interval")], days) == "held"
    assert (
        svc._classify_missing([_status(TODAY, "nordpool: not_published")], days)
        == "not_published"
    )
    assert (
        svc._classify_missing([_status(TODAY, "min_interval", "not_published")], days)
        == "not_published"
    )
    assert (
        svc._classify_missing([_status(TODAY, "unparseable:X", "not_published")], days)
        == "real_error"
    )
    # no attempt record at all (exception / refused store) is a real error
    assert svc._classify_missing([svc.DayStatus(TODAY, False)], days) == "real_error"
    assert svc._classify_missing([], days) == "real_error"
    # an ok attempt that still produced no day is a real error
    assert svc._classify_missing([_status(TODAY, None, ok=True)], days) == "real_error"
    both = [_status(TODAY, "min_interval"), _status(TOMORROW, "not_published")]
    assert svc._classify_missing(both, [TODAY, TOMORROW]) == "not_published"


async def test_min_interval_only_day_leaves_failures_unchanged() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": None, "energy-charts": None})
    service = svc.PriceService(store, client)
    await service.async_refresh(_local(13))
    assert service.failures == 1
    service._failures = 3

    async def held(day, now):
        return (
            SimpleNamespace(
                day=None,
                attempts=[
                    SimpleNamespace(source="nordpool", ok=False, reason="min_interval")
                ],
                plausibility=None,
            ),
            0,
        )

    service._select_day = held
    status = await service.async_refresh(_local(13, 1))
    assert status.failures == 3


async def test_store_refusing_the_day_counts_as_failure() -> None:
    store = FakeStore((TODAY,))
    client = FakeClient({"nordpool": BAD, "energy-charts": BAD})
    status = await svc.PriceService(store, client).async_refresh(_local(13))
    assert status.failures == 1


NO_CONTENT = FetchResult(ok=True, status=204, body="")
BLANK = FetchResult(ok=True, status=200, body="  ")
NOT_FOUND = FetchResult(ok=False, status=404, error="http_404")


@pytest.mark.parametrize("answer", [NO_CONTENT, BLANK, NOT_FOUND])
async def test_empty_or_404_is_not_published(answer: FetchResult) -> None:
    service = svc.PriceService(FakeStore(), FakeClient({"nordpool": answer}))
    day, reason, called = await service._fetch_source("nordpool", TODAY, _local(13))
    assert (day, reason, called) == (None, "not_published", True)


async def test_garbage_body_and_503_stay_failures() -> None:
    service = svc.PriceService(
        FakeStore(), FakeClient({"nordpool": "<html>", "energy-charts": None})
    )
    day, _, _ = await service._fetch_source("nordpool", TODAY, _local(13))
    assert day is not None and "unparseable:JSONDecodeError" in str(day.reason)
    _, reason, _ = await service._fetch_source("energycharts", TODAY, _local(13))
    assert reason == "http_503"


async def test_not_published_leaves_health_untouched() -> None:
    service = svc.PriceService(
        FakeStore((TODAY,)), FakeClient({"nordpool": NO_CONTENT, "energy-charts": OK})
    )
    await service.async_refresh(_local(13))
    health = {h.source: h for h in service.source_health}
    assert health["nordpool"].consecutive_failures == 0
    assert health["nordpool"].last_failure is None
    assert health["nordpool"].last_failure_reason is None


async def test_all_not_published_today_is_not_all_down() -> None:
    store = FakeStore()
    client = FakeClient({"nordpool": NO_CONTENT, "energy-charts": NOT_FOUND})
    service = svc.PriceService(store, client)
    status = await service.async_refresh(_local(13))
    assert not status.all_sources_down
    assert all(h.consecutive_failures == 0 for h in service.source_health)
    assert all(h.last_failure is None for h in service.source_health)
    assert service.fallback_history == ()
    assert any(f"{TODAY}: no source delivered a valid day" in e for e in status.errors)


async def test_all_503_today_still_all_down() -> None:
    service = svc.PriceService(
        FakeStore(), FakeClient({"nordpool": None, "energy-charts": None})
    )
    status = await service.async_refresh(_local(13))
    assert status.all_sources_down
    assert [e.kind for e in service.fallback_history] == ["all_down"]


async def test_all_sources_down_warns_once_on_the_transition(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    service = svc.PriceService(
        FakeStore(), FakeClient({"nordpool": None, "energy-charts": None})
    )
    await service.async_refresh(_local(13))
    await service.async_refresh(_local(14))
    warnings = [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and "All price sources are down" in r.message
    ]
    assert len(warnings) == 1


async def test_not_published_primary_falls_back_for_today() -> None:
    store = FakeStore()
    service = svc.PriceService(
        store, FakeClient({"nordpool": NOT_FOUND, "energy-charts": OK})
    )
    await service.async_refresh(_local(13))
    assert TODAY in store.days
    assert [e.kind for e in service.fallback_history] == ["fallback"]
    assert service.source_health[0].consecutive_failures == 0


def test_safe_reason_scrubs_urls_from_failure_reasons() -> None:
    service = svc.PriceService(FakeStore(), FakeClient({}), entsoe_token=TOKEN)
    text = f"GET https://example.invalid/api?a=1&k={TOKEN} failed; http://h.invalid/x"
    result = service._safe_reason(text)
    assert result == "GET <url> failed; <url>"
    assert "://" not in result and TOKEN not in result
    assert service._safe_reason("plain failure") == "plain failure"


@pytest.mark.parametrize(
    "day", [date(2026, 6, 16), date(2026, 3, 29), date(2026, 10, 25)]
)
async def test_energycharts_request_asks_for_exactly_the_market_day(day: date) -> None:
    client = FakeClient({"energy-charts": NOT_FOUND})
    service = svc.PriceService(FakeStore(), client)
    await service._fetch_source("energycharts", day, _local(13))
    assert len(client.calls) == 1
    assert client.calls[0][1] == {
        "bzn": "NL",
        "start": day.isoformat(),
        "end": day.isoformat(),
    }


async def test_energycharts_404_for_tomorrow_is_not_published() -> None:
    client = FakeClient({"energy-charts": NOT_FOUND})
    service = svc.PriceService(FakeStore(), client)
    day, reason, called = await service._fetch_source(
        "energycharts", TOMORROW, _local(13)
    )
    assert (day, reason, called) == (None, "not_published", True)


class _CorrectingStore(FakeStore):
    """FakeStore that replaces a complete day and reports content changes."""

    def __init__(self, complete: tuple[date, ...] = ()) -> None:
        super().__init__(complete)
        self.changes = 0

    def put_day(self, day: PriceDay, fetched_at: datetime) -> bool:
        if day.day in self.days and self.days[day.day][0].prices != day.prices:
            self.changes += 1
        return super().put_day(day, fetched_at)


def _corrected(d: date, price: float) -> PriceDay:
    return PriceDay(
        d, "nordpool", tuple((q, price) for q in market_day_quarters(d)), True
    )


def _selecting(day_prices: dict[date, float | None]):
    async def _select(day, now):
        price = day_prices[day]
        if price is None:
            return SimpleNamespace(day=None, attempts=(), plausibility=None), 1
        return (
            SimpleNamespace(
                day=_corrected(day, price),
                attempts=(),
                plausibility=SimpleNamespace(status="ok"),
            ),
            1,
        )

    return _select


async def test_recheck_replaces_a_corrected_price_once() -> None:
    store = _CorrectingStore((TODAY, TOMORROW))
    service = svc.PriceService(store, FakeClient({}))
    service._select_day = _selecting({TODAY: 0.1, TOMORROW: 0.25})
    await service.async_refresh(_local(14), recheck=True)
    assert store.changes == 1  # only tomorrow differs from the stored 0.1
    assert store.days[TOMORROW][0].prices[0][1] == 0.25
    await service.async_refresh(_local(14, 30), recheck=True)
    assert store.changes == 1  # identical re-poll: no further change


async def test_no_recheck_without_the_flag_or_with_a_missing_day() -> None:
    store = _CorrectingStore((TODAY, TOMORROW))
    client = FakeClient({})
    await svc.PriceService(store, client).async_refresh(_local(14))
    assert client.calls == []
    partial = _CorrectingStore((TODAY,))
    client = FakeClient({"nordpool": OK})
    await svc.PriceService(partial, client).async_refresh(_local(14), recheck=True)
    # only the missing day (plus its one cross-check), not a recheck of today
    assert len([c for c in client.calls if "nordpool" in c[0]]) == 1


async def test_failed_recheck_keeps_the_day_and_counts_no_failure() -> None:
    store = _CorrectingStore((TODAY, TOMORROW))
    service = svc.PriceService(store, FakeClient({}))
    service._select_day = _selecting({TODAY: None, TOMORROW: None})
    status = await service.async_refresh(_local(14), recheck=True)
    assert set(store.days) == {TODAY, TOMORROW}
    assert status.failures == 0
    assert status.all_sources_down is False


# --- second-source plausibility check -----------------------------------------

DEVIATING = json.dumps({"complete": True, "price": 0.9})


def _deviating_parsers(monkeypatch: pytest.MonkeyPatch) -> None:
    def parse(document: Any, day: date, *args: Any) -> PriceDay:
        data = json.loads(document) if isinstance(document, str) else document
        price = data.get("price", 0.1)
        return PriceDay(
            day,
            "energycharts",
            tuple((q, price) for q in market_day_quarters(day)),
            data["complete"],
        )

    monkeypatch.setattr(svc, "parse_energycharts", parse)


def _service(store, client) -> svc.PriceService:
    return svc.PriceService(store, client)


async def test_cross_check_fills_last_plausibility_ok_and_deviating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        price_source_diagnostics,
    )

    _deviating_parsers(monkeypatch)
    now = _local(13)
    for body, expected in ((OK, "ok"), (DEVIATING, "deviation")):
        store = FakeStore((TOMORROW,))
        client = FakeClient({"nordpool": OK, "energy-charts": body})
        status = await _service(store, client).async_refresh(now)
        assert status.days[0].plausibility == expected
        assert status.last_plausibility.status == expected
        assert status.last_plausibility.compared_with == "energycharts"
        assert status.last_plausibility.checked_at == now
        days = list(store.days)
        block = price_source_diagnostics(
            status,
            SimpleNamespace(days=lambda d=days: d, fetched_at=lambda _d: None),
            sources=("nordpool", "energycharts"),
        )
        assert block["last_plausibility"] == expected
        assert block["plausibility_compared_with"] == "energycharts"
        assert block["plausibility_checked_at"] is not None


async def test_cross_check_runs_once_per_stored_day_and_survives_restart() -> None:
    store = FakeStore()
    client = FakeClient({"nordpool": OK, "energy-charts": OK})
    service = _service(store, client)
    first = await service.async_refresh(_local(13))
    ec = lambda: len([c for c in client.calls if "energy-charts" in c[0]])  # noqa: E731
    assert ec() == 1  # today only; tomorrow held back by the minimum interval
    second = await service.async_refresh(_local(13, 5))
    assert ec() == 1  # both days stored: no retry for tomorrow's skipped check
    await service.async_refresh(_local(14), recheck=True)
    await service.async_refresh(_local(14, 30))
    assert ec() == 1  # recheck and a complete store: nothing further
    restarted = _service(store, client)
    await restarted.async_refresh(_local(15))
    assert ec() == 1
    assert restarted._last_plausibility is None
    assert first.last_plausibility is not None
    # carried on a refresh that stores nothing
    assert second.last_plausibility is not None


async def test_cross_check_honours_min_interval() -> None:
    store = FakeStore((TOMORROW,))
    client = FakeClient({"nordpool": OK, "energy-charts": OK})
    service = _service(store, client)
    service._last_request["energycharts"] = _local(13)
    status = await service.async_refresh(_local(13, 0))
    assert [c for c in client.calls if "energy-charts" in c[0]] == []
    assert status.days[0].plausibility == "unchecked"
    assert status.last_plausibility is None


async def test_cross_check_never_changes_stored_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deviating_parsers(monkeypatch)
    now = _local(13)
    with_check = FakeStore()
    await _service(
        with_check, FakeClient({"nordpool": OK, "energy-charts": DEVIATING})
    ).async_refresh(now)
    without = FakeStore()
    await _service(without, FakeClient({"nordpool": OK})).async_refresh(now)
    assert with_check.days == without.days
    assert with_check.days[TODAY][0].source == "nordpool"
    assert with_check.days[TODAY][0].prices[0][1] == 0.1


@pytest.mark.parametrize(
    "answer",
    [
        None,
        FetchResult(ok=True, body="", status=200),
        FetchResult(ok=True, status=404),
        "not json",
        json.dumps({"complete": False}),
    ],
)
async def test_cross_check_failure_is_health_only(answer) -> None:
    store = FakeStore((TOMORROW,))
    client = FakeClient({"nordpool": OK, "energy-charts": answer})
    service = _service(store, client)
    status = await service.async_refresh(_local(13))
    assert store.days[TODAY][0].source == "nordpool"
    assert store.days[TODAY][0].prices[0][1] == 0.1
    assert service._failures == 0
    assert status.failures == 0
    assert status.errors == ()
    assert status.days[0].plausibility == "unchecked"
    assert status.last_plausibility is None
    health = {h.source: h for h in service.source_health}
    assert health["nordpool"].consecutive_failures == 0
    if answer is None or answer == "not json" or isinstance(answer, str):
        assert health["energycharts"].consecutive_failures == 1
