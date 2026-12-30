"""EV charge sessions: folding, bounded pruning, store round trip and migration."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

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
    merge_sessions,
    minutes_to_soc,
    power_profile,
    prune_sessions,
    registered_kwh_from_payload,
    season_key,
    sessions_from_payload,
    sessions_to_payload,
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
    # Run end and charging minutes come from the run's own samples.
    assert session.run_end == T0 + 4 * STEP
    assert session.charging_min == pytest.approx(60.0)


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


_NEW = (
    "plug_in",
    "unplug",
    "run_end",
    "available_min",
    "charging_min",
    "soc_plug_in",
    "soc_unplug",
)
_BASE = {"start": "2026-01-07T18:00:00", "kwh": 5.0, "peak_kw": 7.0}


def test_new_fields_default_to_unknown_and_are_not_invented() -> None:
    session = ChargeSession(T0, 2, 18, 5.0, 7.0, "winter")
    assert all(getattr(session, k) is None for k in _NEW)
    assert not set(_NEW) & set(session.to_dict())


def test_old_payload_loads_with_unknown_window_not_derived_from_start() -> None:
    (session,) = sessions_from_payload({"sessions": [_BASE]})
    assert session.start == T0 and session.kwh == 5.0
    assert all(getattr(session, k) is None for k in _NEW)


def test_window_round_trips_with_available_minutes() -> None:
    plug, unplug = T0, T0 + timedelta(hours=10)
    session = ChargeSession(
        T0,
        2,
        18,
        5.0,
        7.0,
        "winter",
        plug_in=plug,
        unplug=unplug,
        run_end=T0 + timedelta(hours=1),
        available_min=(unplug - plug).total_seconds() / 60,
        charging_min=45.0,
        soc_plug_in=30.0,
        soc_unplug=80.0,
    )
    payload = sessions_to_payload([session])
    (back,) = sessions_from_payload(payload)
    assert back == session
    assert back.available_min == 600.0


@pytest.mark.parametrize(
    "extra",
    [
        {"plug_in": "2026-01-07T18:00:00", "unplug": "2026-01-07T17:00:00"},
        {"available_min": 60.0},  # no timestamps: never accepted
        {"charging_min": -1},
        {"charging_min": float("inf")},
        {"charging_min": "x"},
        {"soc_plug_in": -0.1},
        {"soc_unplug": 100.1},
        {"soc_unplug": float("nan")},
        {"plug_in": "garbage"},
    ],
)
def test_invalid_window_values_load_as_unknown(extra: dict) -> None:
    (session,) = sessions_from_payload([{**_BASE, **extra}])
    assert session.available_min is None
    assert session.charging_min is None
    assert session.soc_plug_in is None and session.soc_unplug is None
    assert session.plug_in is None and session.unplug is None


def test_unplug_before_plug_in_clears_the_whole_window() -> None:
    raw = {
        **_BASE,
        "plug_in": "2026-01-07T18:00:00",
        "unplug": "2026-01-07T17:00:00",
        "available_min": 60.0,
    }
    (session,) = sessions_from_payload([raw])
    assert session.plug_in is None and session.unplug is None
    assert session.available_min is None


def test_mixed_naive_and_aware_window_is_unknown() -> None:
    raw = {**_BASE, "plug_in": "2026-01-07T18:00:00", "unplug": "2026-01-08T06:00:00Z"}
    (session,) = sessions_from_payload([raw])
    assert session.plug_in is None and session.unplug is None


_PROFILE = {
    "power_avg_kw": 6.5,
    "power_p10_kw": 4.2,
    "power_max_kw": 7.4,
    "minutes_to_90pct": 95.0,
}


def test_power_profile_round_trips_through_payload() -> None:
    session = ChargeSession(T0, 2, 18, 5.0, 7.0, "winter", **_PROFILE)
    (back,) = sessions_from_payload(sessions_to_payload([session]))
    assert back == session
    assert {k: getattr(back, k) for k in _PROFILE} == _PROFILE


def test_payload_without_profile_keys_loads_with_none() -> None:
    (session,) = sessions_from_payload({"sessions": [_BASE]})
    assert all(getattr(session, k) is None for k in _PROFILE)
    assert not set(_PROFILE) & set(session.to_dict())


@pytest.mark.parametrize("bad", [-1, float("nan"), "x", True])
def test_invalid_profile_values_load_as_none(bad) -> None:
    (session,) = sessions_from_payload([{**_BASE, **dict.fromkeys(_PROFILE, bad)}])
    assert all(getattr(session, k) is None for k in _PROFILE)


async def test_store_round_trip_keeps_profile(
    hass: HomeAssistant, hass_storage
) -> None:
    store = EvSessionStore(hass, "e1")
    session = ChargeSession(T0, 2, 18, 5.0, 7.0, "winter", **_PROFILE)
    await store.async_save_sessions([session])
    await hass.async_block_till_done()
    (back,) = await EvSessionStore(hass, "e1").async_load_sessions()
    assert {k: getattr(back, k) for k in _PROFILE} == _PROFILE


def _pts(*kws: float) -> list[tuple[datetime, float]]:
    return [(T0 + timedelta(minutes=i), kw) for i, kw in enumerate(kws)]


def test_power_profile_avg_max_and_p10() -> None:
    out = power_profile(_pts(*range(1, 12)))  # 1..11 kW
    assert out["power_avg_kw"] == pytest.approx(6.0)
    assert out["power_max_kw"] == 11.0
    assert out["power_p10_kw"] == pytest.approx(2.0)  # index 1.0 of 11 values
    assert power_profile(_pts(2.0, 4.0))["power_p10_kw"] == pytest.approx(2.2)


def test_power_profile_without_usable_samples_is_none() -> None:
    assert power_profile([]) == dict.fromkeys(
        ("power_avg_kw", "power_p10_kw", "power_max_kw")
    )
    assert power_profile(_pts(float("nan"), -1.0))["power_avg_kw"] is None


def test_minutes_to_90_only_when_soc_crosses() -> None:
    samples = _pts(7, 7, 7, 7)
    at = lambda m, v: (T0 + timedelta(minutes=m), v)  # noqa: E731
    assert minutes_to_soc(samples, [at(0, 50), at(2, 91)]) == 2.0
    assert minutes_to_soc(samples, [at(0, 50), at(3, 89.9)]) is None  # never reached
    assert minutes_to_soc(samples, [at(0, 92), at(2, 95)]) is None  # started above
    assert minutes_to_soc(samples, []) is None
    assert minutes_to_soc([], [at(0, 50), at(2, 91)]) is None
    assert minutes_to_soc(samples, [at(-5, 50), at(2, 91)]) is None  # before run


def test_fold_sessions_stores_kwh_per_interval_and_round_trips() -> None:
    q = timedelta(minutes=15)
    samples = [(T0 + q * i, k) for i, k in enumerate((0.5, 1.5, 1.0, 2.0, 0.0))]
    (session,) = fold_sessions(samples, q)
    assert session.quarter_kwh == (0.5, 1.5, 1.0, 2.0)
    (back,) = sessions_from_payload(sessions_to_payload([session]))
    assert back.quarter_kwh == session.quarter_kwh
    assert session.to_dict()["quarter_kwh"] == [0.5, 1.5, 1.0, 2.0]


def test_fold_sessions_skips_list_for_overlong_run() -> None:
    q = timedelta(minutes=15)
    samples = [(T0 + q * i, 1.0) for i in range(98)] + [(T0 + q * 200, 0.0)]
    (session,) = fold_sessions(samples, q)
    assert session.quarter_kwh is None
    assert "quarter_kwh" not in session.to_dict()


def test_legacy_and_invalid_quarter_kwh_load_as_none() -> None:
    (legacy,) = sessions_from_payload({"sessions": [_BASE]})
    assert legacy.quarter_kwh is None
    for bad in ("x", [1.0, -1.0], [1.0, "a"], [], [True]):
        (s,) = sessions_from_payload([{**_BASE, "quarter_kwh": bad}])
        assert s.quarter_kwh is None


_PLAN = {"kwh": 62.0, "max_kw": 11.0, "cost_eur": 12.5, "plan_source": "side"}


def test_plan_round_trips_and_old_or_malformed_load_as_none() -> None:
    s = replace(_session(1), plan=dict(_PLAN))
    back = sessions_from_payload(sessions_to_payload([s]))[0]
    assert back.plan == _PLAN
    raw = s.to_dict()
    assert "plan" not in _session(1).to_dict()
    for bad in ("x", [1], {}, {"kwh": -1, "start": "nope"}, None):
        raw["plan"] = bad
        assert sessions_from_payload([raw])[0].plan is None
    raw["plan"] = {"kwh": float("nan"), "max_kw": 5.0, "start": 7}
    assert sessions_from_payload([raw])[0].plan == {"max_kw": 5.0}


def test_merge_keeps_stored_plan_when_newer_has_none_or_another() -> None:
    old = replace(_session(1), plan=dict(_PLAN))
    newer = replace(_session(1), kwh=9.0)
    merged = merge_sessions([old], [newer])
    assert len(merged) == 1 and merged[0].kwh == 9.0 and merged[0].plan == _PLAN
    other = replace(_session(1), kwh=9.0, plan={"kwh": 1.0})
    assert merge_sessions([old], [other])[0].plan == _PLAN
    assert merge_sessions([_session(1)], [other])[0].plan == {"kwh": 1.0}


def test_refold_of_same_run_keeps_plan() -> None:
    folded = fold_sessions(_run(T0, [7.0] * 8 + [0.0, 0.0]), STEP)
    assert len(folded) == 1
    stored = replace(folded[0], plan=dict(_PLAN))
    again = fold_sessions(_run(T0, [7.0] * 8 + [0.0, 0.0]), STEP)
    merged = merge_sessions([stored], again)
    assert len(merged) == 1 and merged[0].plan == _PLAN


_SNAP = {"kwh": 7.75, "plan_source": "side", "cost_eur": None}


async def test_plan_snapshots_round_trip(hass: HomeAssistant, hass_storage) -> None:
    """AC-6: snapshots survive save/load; ``async_load_state`` keeps its shape."""
    store = EvSessionStore(hass, "E")
    assert await store.async_load_plan_snapshots() == {}
    await store.async_save_sessions(
        [_session(1)], {"connected": True}, {"2026-01-01T10:00:00": _SNAP}
    )
    other = EvSessionStore(hass, "E")
    assert await other.async_load_plan_snapshots() == {
        "2026-01-01T10:00:00": {"kwh": 7.75, "plan_source": "side"}
    }
    sessions, tracker = await other.async_load_state()
    assert sessions == [_session(1)] and tracker == {"connected": True}


async def test_plan_snapshots_absent_legacy_and_unreadable(
    hass: HomeAssistant,
) -> None:
    store = EvSessionStore(hass, "E")
    for raw in ({"sessions": []}, [], None, {"plan_snapshots": [1]}):
        store.async_load = AsyncMock(return_value=raw)
        assert await store.async_load_plan_snapshots() == {}
    store.async_load = AsyncMock(side_effect=OSError("x"))
    assert await store.async_load_plan_snapshots() == {}


_NOW = datetime(2026, 6, 2, 12, 0, tzinfo=UTC)
_TODAY = date(2026, 6, 2)


def _reg_payload(days, saved_at=_NOW - timedelta(seconds=60)):
    return sessions_to_payload([], None, None, days, saved_at)


def test_registered_kwh_round_trip() -> None:
    """AC-1: a fresh save restores today and yesterday."""
    days = {_TODAY: 4.25, _TODAY - timedelta(days=1): 7.5}
    assert registered_kwh_from_payload(_reg_payload(days), _NOW, _TODAY) == days


def test_registered_kwh_boundary_age() -> None:
    """AC-1/AC-2: exactly 900 s restores, one second more does not."""
    days = {_TODAY: 1.0}
    at = lambda s: _reg_payload(days, _NOW - timedelta(seconds=s))  # noqa: E731
    assert registered_kwh_from_payload(at(900), _NOW, _TODAY) == days
    assert registered_kwh_from_payload(at(901), _NOW, _TODAY) == {}
    assert registered_kwh_from_payload(at(-5), _NOW, _TODAY) == {}


def test_registered_kwh_other_days_not_restored() -> None:
    """AC-3: only today and yesterday come back."""
    days = {
        _TODAY: 1.0,
        _TODAY - timedelta(days=1): 2.0,
        _TODAY - timedelta(days=2): 3.0,
        _TODAY + timedelta(days=1): 4.0,
    }
    got = registered_kwh_from_payload(_reg_payload(days), _NOW, _TODAY)
    assert got == {_TODAY: 1.0, _TODAY - timedelta(days=1): 2.0}


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        "x",
        {},
        {"registered_kwh": {"2026-06-02": 1.0}},  # no save time
        {"registered_kwh": [1], "registered_kwh_saved_at": "2026-06-02T11:59:00+00:00"},
        {"registered_kwh": {}, "registered_kwh_saved_at": "garbage"},
        {
            "registered_kwh": {"2026-06-02": 1.0},
            "registered_kwh_saved_at": "2026-06-02T11:59:00",
        },
        {"registered_kwh": {"2026-06-02": 1.0}, "registered_kwh_saved_at": 5},
    ],
)
def test_registered_kwh_malformed_restores_nothing(raw) -> None:
    """AC-2: missing key or bad save time restores nothing and never raises."""
    assert registered_kwh_from_payload(raw, _NOW, _TODAY) == {}


def test_registered_kwh_bad_values_dropped() -> None:
    """AC-2: negative, non-finite, bool, string and bad date keys are dropped."""
    saved = "2026-06-02T11:59:00+00:00"
    raw = {
        "registered_kwh_saved_at": saved,
        "registered_kwh": {
            "2026-06-02": 2.0,
            "2026-06-01": -1.0,
            "bad": 1.0,
            "2026-06-03": 1.0,
            5: 1.0,
        },
    }
    assert registered_kwh_from_payload(raw, _NOW, _TODAY) == {_TODAY: 2.0}
    for bad in (float("nan"), float("inf"), True, "3", None):
        raw["registered_kwh"] = {"2026-06-02": bad}
        assert registered_kwh_from_payload(raw, _NOW, _TODAY) == {}


def test_payload_without_registered_kwh_still_loads() -> None:
    """AC-5: older payloads (no key) keep sessions and tracker."""
    payload = sessions_to_payload([], {"connected": False})
    assert "registered_kwh" not in payload
    assert sessions_to_payload([], None, None, {}, _NOW).keys() == {"sessions"}
    assert sessions_from_payload(payload) == []
    assert registered_kwh_from_payload(payload, _NOW, _TODAY) == {}


def test_start_plan_round_trips_capped_and_old_records_load() -> None:
    from custom_components.alpha_ems_manager.ems.ev.plan_compare import (
        start_plan_from_side,
    )

    plan = start_plan_from_side([1.0] * 120, [0.2, None] * 60, T0, 0.25)
    assert len(plan) == 96 and plan[1]["price"] is None
    s = replace(_session(1), plan={**_PLAN, "start_plan": plan})
    back = sessions_from_payload(sessions_to_payload([s], {}))[0]
    assert back.plan["start_plan"] == plan
    # a stored list longer than the cap is cut on load; junk entries are dropped
    raw = s.to_dict()
    raw["plan"]["start_plan"] = plan + plan + [{"slot": "x", "kwh": 1.0}, 5]
    assert len(sessions_from_payload([raw])[0].plan["start_plan"]) == 96
    # old records without the field load with start_plan absent
    old = replace(_session(1), plan=dict(_PLAN))
    assert "start_plan" not in sessions_from_payload([old.to_dict()])[0].plan


# --- #5036: the open run in the payload


def test_open_run_round_trip_is_exact_and_legacy_payload_is_empty() -> None:
    from custom_components.alpha_ems_manager.ems.ev.sessions import (
        open_run_from_payload,
        open_run_to_payload,
    )

    first = datetime(2026, 6, 3, 3, 0, tzinfo=UTC)
    samples = [(first + timedelta(minutes=15 * i), 2.6) for i in range(3)]
    points = [(first + timedelta(minutes=i), 10.4) for i in range(3)]
    folded = first - timedelta(minutes=15)
    payload = sessions_to_payload(
        [], open_run=open_run_to_payload(samples, points, folded)
    )
    assert open_run_from_payload(payload, 400, 3000) == (samples, points, folded)
    # Caps keep the newest entries.
    assert open_run_from_payload(payload, 2, 1) == (samples[-2:], points[-1:], folded)
    # AC-2: a payload from before this key loads empty.
    assert open_run_from_payload(sessions_to_payload([]), 400, 3000) == ([], [], None)
    assert open_run_from_payload([], 400, 3000) == ([], [], None)
    assert open_run_to_payload([], [], None) is None


@pytest.mark.parametrize(
    "bad",
    [
        "x",
        5,
        [],
        {"samples": "x", "power_points": 3, "folded_until": 7},
        {"samples": [["nope", 1.0], [None], 5, ["2026-06-03T03:00:00+00:00", "x"]]},
        {"samples": [["2026-06-03T03:00:00", 1.0]], "folded_until": "bad"},
    ],
)
def test_corrupt_open_run_is_ignored_and_does_not_stop_the_load(bad) -> None:
    from custom_components.alpha_ems_manager.ems.ev.sessions import (
        open_run_from_payload,
    )

    payload = {"sessions": [], "open_run": bad}
    assert open_run_from_payload(payload, 400, 3000) == ([], [], None)
    assert sessions_from_payload(payload) == []


async def test_store_loads_open_run_and_survives_a_corrupt_one(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager.ems.ev.sessions import open_run_to_payload

    store = EvSessionStore(hass, "e1")
    first = datetime(2026, 6, 3, 3, 0, tzinfo=UTC)
    run = open_run_to_payload([(first, 2.6)], [(first, 10.4)], None)
    store.async_load = AsyncMock(return_value=sessions_to_payload([], open_run=run))
    assert await store.async_load_open_run(400, 3000) == (
        [(first, 2.6)],
        [(first, 10.4)],
        None,
    )
    store.async_load = AsyncMock(return_value={"sessions": [], "open_run": "bad"})
    assert await store.async_load_open_run(400, 3000) == ([], [], None)
    store.async_load = AsyncMock(side_effect=OSError("x"))
    assert await store.async_load_open_run(400, 3000) == ([], [], None)
