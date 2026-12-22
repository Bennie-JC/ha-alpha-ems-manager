"""EV charge sessions: folding, bounded pruning, store round trip and migration."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    EV_SESSIONS_STORAGE_KEY,
    EV_SESSIONS_STORAGE_VERSION,
)
from custom_components.alpha_ems_manager.ems.ev.sessions import (
    MAX_SESSIONS,
    ChargeSession,
    fold_sessions,
    prune_sessions,
    season_key,
    sessions_from_payload,
)
from custom_components.alpha_ems_manager.ems_store import EvSessionStore

STEP = timedelta(minutes=15)
T0 = datetime(2026, 1, 7, 18, 0)  # a Wednesday


def _run(start: datetime, kws: list[float]) -> list[tuple[datetime, float]]:
    return [(start + i * STEP, kw * 0.25) for i, kw in enumerate(kws)]


def test_charge_run_becomes_one_session() -> None:
    samples = (
        _run(T0 - STEP, [0.0])
        + _run(T0, [2.0, 7.0, 7.0, 3.0])
        + _run(T0 + 4 * STEP, [0.0, 0.0])
    )
    (session,) = fold_sessions(samples, STEP)
    assert session.kwh == pytest.approx(4.75)
    assert session.peak_kw == pytest.approx(7.0)
    assert session.weekday == 2
    assert session.start_hour == 18
    assert session.start == T0
    assert session.season == "winter"


def test_two_runs_and_a_gap_give_two_sessions() -> None:
    later = T0 + timedelta(days=1)
    samples = _run(T0, [4.0, 4.0, 0.0]) + _run(later, [6.0, 0.0])
    sessions = fold_sessions(samples, STEP)
    assert [s.weekday for s in sessions] == [2, 3]
    # A missing interval splits a run.
    split = fold_sessions(_run(T0, [4.0]) + _run(T0 + 2 * STEP, [4.0, 0.0]), STEP)
    assert len(split) == 2


def test_open_run_and_tiny_run_are_not_sessions() -> None:
    assert fold_sessions(_run(T0, [4.0, 4.0]), STEP) == []
    assert fold_sessions(_run(T0, [0.2, 0.0]), STEP) == []
    assert fold_sessions([], STEP) == []
    assert fold_sessions(_run(T0, [4.0, 0.0]), timedelta(0)) == []


def test_season_keys() -> None:
    assert [season_key(datetime(2026, m, 1)) for m in (1, 4, 7, 10, 12)] == [
        "winter",
        "spring",
        "summer",
        "autumn",
        "winter",
    ]


def _session(day: int) -> ChargeSession:
    start = datetime(2024, 1, 1) + timedelta(days=day)
    return ChargeSession(start, start.weekday(), 20, 5.0, 7.0, season_key(start))


def test_prune_keeps_the_newest_and_is_bounded() -> None:
    many = [_session(i) for i in range(MAX_SESSIONS + 50)]
    kept = prune_sessions(reversed(many))
    assert len(kept) == MAX_SESSIONS
    assert kept[0] == many[50]
    assert kept[-1] == many[-1]
    assert prune_sessions([_session(1), _session(1)]) == [_session(1)]


async def test_store_round_trip_and_bound(hass: HomeAssistant, hass_storage) -> None:
    store = EvSessionStore(hass, "E")
    assert await store.async_load_sessions() == []
    many = [_session(i) for i in range(MAX_SESSIONS + 5)]
    await store.async_save_sessions(many)
    key = EV_SESSIONS_STORAGE_KEY.format(entry_id="E")
    assert hass_storage[key]["version"] == EV_SESSIONS_STORAGE_VERSION
    assert len(hass_storage[key]["data"]["sessions"]) == MAX_SESSIONS
    loaded = await EvSessionStore(hass, "E").async_load_sessions()
    assert loaded == prune_sessions(many)


async def test_older_payload_migrates_without_losing_sessions(
    hass: HomeAssistant, hass_storage
) -> None:
    key = EV_SESSIONS_STORAGE_KEY.format(entry_id="E")
    legacy = [{"start": "2025-03-05T07:00:00", "kwh": 6.5}, {"start": "bad"}]
    hass_storage[key] = {"version": 0, "key": key, "data": legacy}
    (session,) = await EvSessionStore(hass, "E").async_load_sessions()
    assert (session.kwh, session.weekday, session.start_hour, session.season) == (
        6.5,
        2,
        7,
        "spring",
    )
    # Current-version payload with missing optional fields also loads.
    hass_storage[key] = {
        "version": EV_SESSIONS_STORAGE_VERSION,
        "key": key,
        "data": {"sessions": [{"start": "2025-07-01T10:00:00", "kwh": 3}]},
    }
    assert len(await EvSessionStore(hass, "E").async_load_sessions()) == 1


def test_bad_payloads_read_as_empty() -> None:
    for raw in (None, 5, {"sessions": "x"}, {"sessions": [1, None, {"kwh": 1}]}):
        assert sessions_from_payload(raw) == []
    assert DOMAIN in EV_SESSIONS_STORAGE_KEY
