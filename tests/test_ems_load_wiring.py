"""The shadow runner's LP load series: learned with a legacy fallback."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.forecast.load import (
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.weather import WeatherPoint
from custom_components.alpha_ems_manager.ems_history import FixedSeriesForecaster
from custom_components.alpha_ems_manager.ems_runtime.weather_refresh import (
    WeatherState,
)
from custom_components.alpha_ems_manager.storage import DayRecord
from custom_components.alpha_ems_manager.weather_source import WeatherFetch
from tests.test_ems_shadow_runner import NOW, _coordinator, _view


def _trained_state(ratio: float = 1.5, samples: int = 10) -> dict:
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for hour in range(24):
        for day in range(7):  # 2027-01-04 is a Monday: all 48 buckets
            ts = (
                NOW.replace(hour=hour, minute=0)
                - timedelta(days=1)
                + timedelta(days=day)
            )
            for _ in range(samples):
                learner.record(ts, ratio, 1.0)
    return learner.to_state()


def _coord(state: dict | None):
    coord = _coordinator()
    coord.store = MagicMock()
    coord.store.learned_days.return_value = []
    coord.ems_learned = LearnedState(load=state or {})
    return coord


def _run(coord, view):
    captured = {}
    real = ems_runner.build_problem_inputs

    def spy(snapshot):
        captured["snapshot"] = snapshot
        return real(snapshot)

    ems_runner.build_problem_inputs = spy
    try:
        asyncio.run(coord.ems_shadow.async_run(coord, NOW, view))
    finally:
        ems_runner.build_problem_inputs = real
    return captured["snapshot"]


def test_learned_series_reaches_the_bridge():
    view = _view()
    state = _trained_state()
    snap = _run(_coord(state), view)
    legacy = ems_runner.snapshot_from_refresh(_coordinator_legacy(), NOW, view)
    expected = BiasCorrectedLoadForecaster.from_state(
        state, FixedSeriesForecaster(legacy.load_forecast)
    ).forecast([], NOW, len(legacy.load_forecast.p50))
    assert snap.load_forecast.p50 != legacy.load_forecast.p50
    assert snap.load_forecast.p50 == pytest.approx(expected.p50)
    assert snap.load_forecast.p50[0] > legacy.load_forecast.p50[0]


def _coordinator_legacy():
    return _coord(None)


def test_load_source_learned_and_legacy():
    view = _view()
    coord = _coord(_trained_state())
    _run(coord, view)
    assert coord.ems_shadow.load_source == ems_runner.LOAD_SOURCE_LEARNED
    coord = _coord(None)
    _run(coord, view)
    assert coord.ems_shadow.load_source == ems_runner.LOAD_SOURCE_LEGACY


def test_empty_state_equals_baseline_exactly():
    view = _view()
    sources: dict[str, str] = {}
    snap = ems_runner.snapshot_from_refresh(_coord(None), NOW, view, sources)
    plain = SimpleNamespace(config=_coordinator().config)
    old = ems_runner.snapshot_from_refresh(plain, NOW, view)  # 3 args, no learner
    assert snap.load_forecast == old.load_forecast
    assert sources == {"load": "legacy", "pv": "legacy"}


def test_too_few_samples_stay_legacy():
    state = _trained_state()
    state["count"] = [7] * len(state["count"])
    sources: dict[str, str] = {}
    ems_runner.snapshot_from_refresh(_coord(state), NOW, _view(), sources)
    assert sources["load"] == "legacy"


def test_raising_learner_gives_legacy(monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("nope")

    monkeypatch.setattr(ems_runner, "learned_load_series", boom)
    sources: dict[str, str] = {}
    ems_runner.snapshot_from_refresh(_coord(_trained_state()), NOW, _view(), sources)
    assert sources["load"] == "legacy"
    assert "using legacy" in caplog.text


def test_corrupt_state_gives_legacy():
    state = _trained_state()
    state["ratio"] = [1.0]  # wrong bucket count: ValueError in from_state
    sources: dict[str, str] = {}
    ems_runner.snapshot_from_refresh(_coord(state), NOW, _view(), sources)
    assert sources["load"] == "legacy"


@pytest.mark.parametrize("bad", ["short", "nan"])
def test_bad_series_gives_legacy(monkeypatch, bad):
    class Bad:
        def __init__(self, *a, **k):
            pass

        @classmethod
        def from_state(cls, state, base, **kw):
            return cls()

        def forecast(self, history, issued_at, steps):
            n = steps - 1 if bad == "short" else steps
            vals = tuple(float("nan") if bad == "nan" else 1.0 for _ in range(n))
            return SimpleNamespace(p10=vals, p50=vals, p90=vals)

    from custom_components.alpha_ems_manager import ems_history

    monkeypatch.setattr(ems_history, "BiasCorrectedLoadForecaster", Bad)
    sources: dict[str, str] = {}
    ems_runner.snapshot_from_refresh(_coord(_trained_state()), NOW, _view(), sources)
    assert sources["load"] == "legacy"


def test_three_argument_call_still_works():
    snap = ems_runner.snapshot_from_refresh(_coord(None), NOW, _view())
    assert all(math.isfinite(v) for v in snap.load_forecast.p50)


def test_real_coordinator_has_the_attributes_read():
    source = Path(AlphaEmsCoordinator.__module__.replace(".", "/") + ".py").read_text()
    assert "self.ems_learned: LearnedState = LearnedState()" in source
    assert "self.store" in source
    assert hasattr(AlphaEmsCoordinator, "async_learn_battery")


# --- weather-driven house load (opt-in third source) -------------------------

BASE = {
    "status": "learned",
    "k0": 9.6,
    "k_h": 0.4,
    "k_c": 0.2,
    "t_heat": 15.0,
    "t_cool": 22.0,
}


HEATING_OK = {"status": "ok", "slope_kwh_per_k": 0.5, "t_heat": 16.0, "days": 30}


def _fetch(temp: float = 5.0) -> WeatherFetch:
    first = NOW.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    points = tuple(
        WeatherPoint(first + timedelta(hours=h), temp, None, None, None, None)
        for h in range(72)
    )
    return WeatherFetch("weather.test_primary", "hourly", NOW, points, None)


def _day(offset: int) -> DayRecord:
    return DayRecord(
        day=NOW.date() - timedelta(days=offset),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=[0.1] * 96,
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )


def _gate(promoted: bool, switched: bool = False) -> dict:
    """Synthetic challenger gate: 14 closed days, challenger 20% better or not."""
    chal = 0.8 if promoted else 1.2
    recent = [
        {
            "day": (NOW.date() - timedelta(days=d)).isoformat(),
            "champion_mae_kwh": 1.0,
            "challenger_mae_kwh": chal,
            "champion_bias_pct": 1.0,
            "challenger_bias_pct": 1.0,
            "n": 96,
        }
        for d in range(1, 15)
    ]
    return {"streak": 0, "last_day": None, "switched": switched, "recent": recent}


def _wcoord(
    enabled: bool = True,
    extra: dict | None = None,
    base=BASE,
    promoted: bool = True,
    switched: bool = False,
):
    coord = _coord(_trained_state())
    options = {"weather_load_enabled": enabled, **(extra or {})}
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.weather = WeatherState(primary=_fetch())
    coord.store.learned_days.return_value = [_day(2), _day(1)]
    thermal = {"base": base, "heating": dict(HEATING_OK)} if base is not None else {}
    coord.ems_learned = LearnedState(
        load=_trained_state(),
        thermal=thermal,
        extra={"challenger": _gate(promoted, switched)},
    )
    return coord


def _load(coord, legacy="view"):
    view = _view()
    if legacy == "view":
        legacy = ems_runner.snapshot_from_refresh(
            _coordinator_legacy(), NOW, view
        ).load_forecast
    return ems_runner._load_series(coord, NOW, view, legacy)


def _absent(coord):
    coord.entry = SimpleNamespace(data={}, options={})
    return coord


@pytest.mark.parametrize("option", ["absent", True])
def test_not_promoted_keeps_learned_even_when_allowed(option):
    coord = _wcoord(promoted=False)
    if option == "absent":
        _absent(coord)
    series, source = _load(coord)
    assert source == "learned"
    assert series.p50 == _load(_wcoord(enabled=False))[0].p50
    assert coord._ems_load_fallback == "shadow_not_promoted"


def test_promoted_uses_weather_and_absent_option_is_allowed():
    off, _ = _load(_wcoord(enabled=False))
    series, source = _load(_absent(_wcoord(promoted=True)))
    assert source == "weather"
    assert series.p50 != off.p50


def test_stored_switched_without_promotion_does_not_activate():
    assert _load(_wcoord(promoted=False, switched=True))[1] == "learned"


def test_explicit_off_never_uses_weather_even_when_promoted():
    coord = _wcoord(enabled=False, promoted=True, switched=True)
    coord._ems_issued_challenger = {}
    assert _load(coord)[1] == "learned"
    assert coord._ems_issued_challenger == {}


def test_shadow_is_scored_while_not_promoted():
    coord = _wcoord(promoted=False)
    coord._ems_issued_challenger = {}
    coord._ems_issued_components = {}
    assert _load(coord)[1] == "learned"
    assert coord._ems_issued_challenger
    # Shadow composition does not change what other consumers see.
    assert coord._ems_issued_components == {}


def test_control_returns_to_learned_after_promotion_is_lost():
    coord = _wcoord(promoted=True)
    assert _load(coord)[1] == "weather"
    coord.ems_learned = LearnedState(
        load=_trained_state(),
        thermal=coord.ems_learned.thermal,
        extra={"challenger": _gate(False, switched=True)},
    )
    assert _load(coord)[1] == "learned"


def test_promotion_error_falls_back_to_shadow(monkeypatch):
    coord = _wcoord(promoted=True)
    coord._ems_issued_challenger = {}

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(ems_runner, "promotion_status", boom)
    assert _load(coord)[1] == "learned"
    assert coord._ems_issued_challenger


def test_weather_source_selected():
    series, source = _load(_wcoord())
    assert source == "weather"
    assert len(series.p50) == len(_load(_wcoord(enabled=False))[0].p50)
    assert all(math.isfinite(v) for v in series.p50 + series.p10 + series.p90)
    assert all(
        lo <= mid <= hi
        for lo, mid, hi in zip(series.p10, series.p50, series.p90, strict=True)
    )
    assert series.p50 != _load(_wcoord(enabled=False))[0].p50
    mild = _wcoord()
    mild.weather = WeatherState(primary=_fetch(temp=15.0))
    assert sum(series.p50) > sum(_load(mild)[0].p50)  # cold weather: more load


def test_weather_source_without_legacy():
    assert _load(_wcoord(), legacy=None)[1] == "weather"
    assert _load(_wcoord(enabled=False), legacy=None) == (None, "legacy")


@pytest.mark.parametrize("failure", ["raises", "no_weather", "no_signature"])
def test_error_falls_back(monkeypatch, failure):
    coord = _wcoord()
    if failure == "raises":

        def boom(*a, **k):
            raise RuntimeError("nope")

        monkeypatch.setattr(ems_runner, "compose_load", boom)
    elif failure == "no_weather":
        coord.weather = WeatherState()
        monkeypatch.setattr(ems_runner, "select_weather", lambda *a, **k: None)
    else:
        coord.ems_learned = LearnedState(load=_trained_state())
    series, source = _load(coord)
    assert source == "learned" and series is not None
    assert _load(coord, legacy=None) == (None, "legacy")


def test_no_double_counting():
    coord = _wcoord(
        extra={
            "airco_planning_enabled": True,
            "airco_outdoor_temperature_entity": "sensor.test_out",
            "airco_indoor_temperature_entity": "sensor.test_in",
        }
    )
    coord.hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: SimpleNamespace(state="10.0", attributes={})
        )
    )
    assert ems_runner._modelled_roles(coord, ems_runner.entry_options(coord)) == {
        "airco"
    }
    assert _load(coord)[1] == "learned"


def test_snapshot_records_weather_source():
    sources: dict[str, str] = {}
    snap = ems_runner.snapshot_from_refresh(_wcoord(), NOW, _view(), sources)
    assert sources["load"] == "weather"
    assert snap.load_forecast.p50 == _load(_wcoord())[0].p50


# --- composed load: base + heating + boiler ----------------------------------


def _hcoord(heating=HEATING_OK, temp: float = 5.0, extra: dict | None = None):
    coord = _wcoord(extra=extra)
    coord.weather = WeatherState(primary=_fetch(temp=temp))
    thermal = {"base": BASE}
    if heating is not None:
        thermal["heating"] = heating
    coord.ems_learned = LearnedState(
        load=_trained_state(),
        thermal=thermal,
        extra={"challenger": _gate(True)},
    )
    return coord


def _wl(coord):
    return ems_runner._weather_load(coord, NOW, _view(), None)


def test_no_temperature_returns_none_and_equals_option_off(monkeypatch):
    coord = _hcoord()
    monkeypatch.setattr(ems_runner, "select_weather", lambda *a, **k: None)
    assert _wl(coord) is None
    assert coord._ems_load_fallback == "no_temperature"
    off = _wcoord(enabled=False)
    assert _load(coord) == _load(off)


def test_missing_history_returns_none():
    coord = _hcoord()
    coord.ems_learned = LearnedState(load=_trained_state(), thermal={})
    assert _wl(coord) is None
    assert coord._ems_load_fallback == "no_history"
    empty = _hcoord()
    empty.store.learned_days.return_value = []
    assert _wl(empty) is None
    assert empty._ems_load_fallback == "no_history"


@pytest.mark.parametrize(
    "heating",
    [
        None,
        {**HEATING_OK, "status": "no_slope"},
        {**HEATING_OK, "status": "too_few_days"},
    ],
)
def test_heating_not_ok_equals_base_only(heating):
    coord = _hcoord(heating)
    series = _wl(coord)
    assert coord._ems_load_fallback == "no_heating"
    zero = _hcoord({**HEATING_OK, "slope_kwh_per_k": 0.0})
    assert series.p50 == pytest.approx(_wl(zero).p50)
    assert all(c[1] == 0.0 for c in coord._ems_issued_components.values())


def test_heating_adds_and_components_sum_to_the_series():
    coord = _hcoord()
    series = _wl(coord)
    assert coord._ems_load_fallback == "none"
    base_only = _wl(_hcoord(None))
    assert sum(series.p50) > sum(base_only.p50)
    comps = coord._ems_issued_components
    assert len(comps) == len(series.p50)
    assert sum(series.p50) == pytest.approx(sum(sum(c) for c in comps.values()))
    assert all(k.tzinfo is not None and k.utcoffset() == timedelta(0) for k in comps)
    mild = _wl(_hcoord(temp=20.0))
    assert sum(mild.p50) == pytest.approx(sum(base_only.p50))


def test_boiler_profile_receives_the_tracker_window_dates(monkeypatch):
    tz = ZoneInfo("Europe/Amsterdam")
    view = SimpleNamespace(tz=tz, today=NOW.date())
    seen = {}

    def spy(days, *args, **kwargs):
        seen.update(kwargs)
        return [0.0] * 96, "no_role"

    monkeypatch.setattr(ems_runner, "boiler_profile", spy)
    monkeypatch.setattr(ems_runner, "learned_days", lambda c, before=None: [])
    monkeypatch.setattr(ems_runner, "_modelled_roles", lambda c, o: frozenset())
    # 23:30 UTC on 4 Jan is already 5 Jan in Amsterdam: dates are local.
    windows = [
        {"start": "2026-01-04T23:30:00+00:00", "end": "2026-01-05T00:30:00+00:00"},
        {"start": "2026-01-10T10:00:00+00:00", "end": "2026-01-10T11:00:00+00:00"},
    ]
    coord = SimpleNamespace(legionella_tracker=SimpleNamespace(windows=windows))
    ems_runner._boiler_quarters(coord, {}, view, NOW, 4)
    assert seen["skip_days"] == {date(2026, 1, 5), date(2026, 1, 10)}
    ems_runner._boiler_quarters(SimpleNamespace(), {}, view, NOW, 4)
    assert seen["skip_days"] == frozenset()


@pytest.mark.parametrize(
    "reserve",
    [
        {},
        {"emergency_reserve_enabled": True},
        {"emergency_reserve_enabled": True, "emergency_reserve_override_percent": 40},
    ],
    ids=["off", "on-not-raised", "on-raised"],
)
def test_load_series_is_identical_across_reserve_states(reserve):
    reference = _wl(_hcoord())
    assert _wl(_hcoord(extra=reserve)) == reference
    snap = _run(_hcoord(extra=reserve), _view())
    assert snap.load_forecast.p50 == pytest.approx(reference.p50)


def test_component_bias_reaches_the_weather_series_through_the_runner():
    from custom_components.alpha_ems_manager.ems.forecast.load import (
        MIN_ERRORS_FOR_BAND,
    )
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        ComponentBias,
    )

    plain = _hcoord()
    base_series = _wl(plain)
    coord = _hcoord()
    bias = ComponentBias()
    for _ in range(MIN_ERRORS_FOR_BAND):
        bias.record("base", 2.0, 1.0)
    coord._ems_component_bias = bias
    series = _wl(coord)
    assert sum(series.p50) > sum(base_series.p50)
    # recorded components stay raw, so the bias learns against the raw forecast
    assert coord._ems_issued_components == plain._ems_issued_components


# --- learned boiler profile in the composed load -----------------------------


def _boiler_day(offset: int, kwh: float = 0.2) -> DayRecord:
    day = _day(offset)
    day.role_kwh = {"boiler": [kwh * (1 + i % 4) for i in range(96)]}
    return day


def _bcoord(days=None, extra: dict | None = None):
    coord = _hcoord(extra=extra)
    coord.store.learned_days.return_value = (
        [_boiler_day(2), _boiler_day(1)] if days is None else days
    )
    return coord


def _spy_compose(monkeypatch):
    seen = {}
    real = ems_runner.compose_load

    def spy(*args, **kwargs):
        seen["boiler"] = args[2]
        return real(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "compose_load", spy)
    return seen


def test_boiler_profile_is_added_by_local_slot(monkeypatch):
    seen = _spy_compose(monkeypatch)
    plain = _wl(_bcoord(days=[_day(2), _day(1)]))
    assert seen["boiler"] is None
    coord = _bcoord()
    series = _wl(coord)
    boiler = seen["boiler"]
    assert len(boiler) == len(series.p50)
    local = _view().tz
    for i, value in enumerate(boiler):
        t = (ems_runner._quarter_floor(NOW) + timedelta(minutes=15 * i)).astimezone(
            local
        )
        slot = t.hour * 4 + t.minute // 15
        assert value == pytest.approx(0.2 * (1 + slot % 4))
    assert sum(series.p50) > sum(plain.p50)
    assert sum(c[2] for c in coord._ems_issued_components.values()) == pytest.approx(
        sum(boiler)
    )


def test_modelled_boiler_gets_no_boiler_part(monkeypatch):
    seen = _spy_compose(monkeypatch)
    coord = _bcoord()
    monkeypatch.setattr(
        ems_runner, "_modelled_roles", lambda c, o: frozenset({"boiler"})
    )
    _wl(coord)
    assert seen["boiler"] is None


@pytest.mark.parametrize(
    ("start", "steps"),
    [
        (datetime(2026, 3, 28, 22, 0, tzinfo=UTC), 96),
        (datetime(2026, 10, 24, 22, 0, tzinfo=UTC), 100),
        (datetime(2026, 6, 1, 10, 15, tzinfo=UTC), 60),
    ],
    ids=["spring-forward", "fall-back", "mid-day"],
)
def test_boiler_quarters_follow_local_slots_over_midnight_and_dst(
    monkeypatch, start, steps
):
    tz = ZoneInfo("Europe/Amsterdam")
    view = SimpleNamespace(tz=tz, today=NOW.date())
    monkeypatch.setattr(
        ems_runner, "learned_days", lambda c, before=None: [_boiler_day(1)]
    )
    monkeypatch.setattr(ems_runner, "_modelled_roles", lambda c, o: frozenset())
    out = ems_runner._boiler_quarters(SimpleNamespace(), {}, view, start, steps)
    assert len(out) == steps
    for i, v in enumerate(out):
        t = (start + timedelta(minutes=15 * i)).astimezone(tz)
        assert v == pytest.approx(0.2 * (1 + (t.hour * 4 + t.minute // 15) % 4))


@pytest.mark.parametrize(
    "reserve",
    [
        {},
        {"emergency_reserve_enabled": True},
        {"emergency_reserve_enabled": True, "emergency_reserve_override_percent": 40},
    ],
    ids=["off", "on-not-raised", "on-raised"],
)
def test_boiler_wiring_is_identical_across_reserve_states(reserve):
    assert _wl(_bcoord(extra=reserve)) == _wl(_bcoord())


def _spy_pattern(monkeypatch):
    seen = {}
    real = ems_runner.compose_load

    def spy(*args, **kwargs):
        seen["pattern"] = kwargs.get("heating_pattern")
        return real(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "compose_load", spy)
    return seen


def test_learned_heating_pattern_reaches_compose_and_keeps_the_day_sum(monkeypatch):
    seen = _spy_pattern(monkeypatch)
    flat = _wl(_hcoord())
    assert seen["pattern"] is None  # too few learned days: flat
    pattern = np.zeros(96)
    pattern[72:88] = 1 / 16
    monkeypatch.setattr(ems_runner, "_heating_pattern", lambda *a: pattern)
    shaped = _wl(_hcoord())
    assert seen["pattern"] is pattern
    assert shaped.p50 != flat.p50
    assert sum(shaped.p50) == pytest.approx(sum(flat.p50))


def test_no_heating_pattern_is_learned_without_a_heating_fit(monkeypatch):
    seen = _spy_pattern(monkeypatch)

    def boom(*a):
        raise AssertionError("pattern learned without heating slope")

    monkeypatch.setattr(ems_runner, "_heating_pattern", boom)
    _wl(_hcoord(None))
    assert seen["pattern"] is None


def test_previous_release_state_without_a_pattern_key_loads_unchanged(monkeypatch):
    """AC-5: the heating state has no pattern key; the flat spread is kept."""
    seen = _spy_pattern(monkeypatch)
    coord = _hcoord()
    assert set(coord.ems_learned.thermal["heating"]) == set(HEATING_OK)
    series = _wl(coord)
    assert seen["pattern"] is None
    assert coord._ems_load_fallback == "none"
    assert len(series.p50) > 0


# --- base-load P10/P90 band from the backtest spread --------------------------


def _noisy_day(offset: int) -> DayRecord:
    day = _day(offset)
    scale = 1.0 + 0.3 * ((offset * 7) % 5 - 2) / 2
    day.measured = [0.1 * scale] * 96
    return day


def test_base_band_reaches_the_series_through_the_runner_and_p50_is_equal():
    few = _hcoord()
    many = _hcoord()
    many.store.learned_days.return_value = [_noisy_day(i) for i in range(1, 31)]
    few_series, many_series = _wl(few), _wl(many)
    assert few_series is not None and many_series is not None
    # fewer than 14 scored days: the base band is as before (heating only)
    base_only = _wl(_hcoord())
    assert few_series.p10 == base_only.p10 and few_series.p90 == base_only.p90
    gap_few = sum(few_series.p90) - sum(few_series.p10)
    gap_many = sum(many_series.p90) - sum(many_series.p10)
    assert gap_many > gap_few
    assert all(
        lo <= mid <= hi
        for lo, mid, hi in zip(
            many_series.p10, many_series.p50, many_series.p90, strict=True
        )
    )
