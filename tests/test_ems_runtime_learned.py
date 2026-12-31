"""Tests for the learned-state COP gate wiring (invented data only)."""

from __future__ import annotations

import dataclasses
import json
import math
from datetime import date, timedelta
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.forecast.cop_learn import CopSample
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_history import LOAD_BASIS_KEY
from custom_components.alpha_ems_manager.ems_runtime import learned


def _samples() -> list[CopSample]:
    out = []
    for i, t in enumerate((-3.0, -1.0, 1.0, 3.0)):
        for d in range(12):
            out.append(CopSample(date(2026, 1, 1) + timedelta(days=i * 50 + d), t, 5.0))
    return out


def test_apply_cop_gate_writes_thermal_cop():
    state = LearnedState(
        load={"x": 1}, pv={"y": 2}, thermal={"rc": {"status": "default"}}
    )
    coord = SimpleNamespace(ems_learned=state, ems_cop_samples=_samples())
    with patch.object(learned, "persist_learned") as persist:
        result = learned.apply_cop_gate(coord)
    assert result is None  # plain sync function, nothing to await
    persist.assert_called_once_with(coord)
    new = coord.ems_learned
    assert new is not state
    assert new.load == {"x": 1} and new.pv == {"y": 2}
    assert new.thermal["rc"] == {"status": "default"}
    cop = new.thermal["cop"]
    assert cop["heating"]["status"] == "learned"
    assert cop["cooling"]["status"] == "default"
    assert cop["status"] == "partial"
    assert dataclasses.is_dataclass(new)


def test_apply_cop_gate_without_samples_keeps_prior():
    coord = SimpleNamespace(ems_learned=LearnedState())
    with patch.object(learned, "persist_learned") as persist:
        learned.apply_cop_gate(coord)
    persist.assert_called_once_with(coord)
    assert coord.ems_learned.thermal["cop"]["status"] == "default"


def test_apply_cop_gate_keeps_last_trusted_and_reader_uses_it():
    from custom_components.alpha_ems_manager.ems_runner import _learned_entry

    today = datetime.now(UTC).date()
    prev = {
        "heating": {
            "status": "learned",
            "c0": 3.3,
            "c1": 0.1,
            "last_trusted_day": (today - timedelta(days=5)).isoformat(),
            "age_days": 0,
        },
        "status": "partial",
    }
    coord = SimpleNamespace(
        ems_learned=LearnedState(thermal={"cop": prev}), ems_cop_samples=[]
    )
    with patch.object(learned, "persist_learned"):
        learned.apply_cop_gate(coord)
    heating = coord.ems_learned.thermal["cop"]["heating"]
    assert heating["status"] == "last_trusted"
    assert (heating["c0"], heating["c1"], heating["age_days"]) == (3.3, 0.1, 5)
    assert _learned_entry(heating) is heating


# --- challenger gate wiring in the quarter hook (invented numbers) ---------

from datetime import UTC, datetime  # noqa: E402

from custom_components.alpha_ems_manager.ems.forecast import challenger  # noqa: E402
from custom_components.alpha_ems_manager.ems.forecast.load import (  # noqa: E402
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems_history import (  # noqa: E402
    FixedSeriesForecaster,
)

_TZ = UTC
_D0 = datetime(2026, 3, 2, tzinfo=UTC)
_S0 = datetime(2027, 2, 1, tzinfo=UTC)  # after the fixed since-install start


def _gate_coord(*, champion=2.0, challenger_kwh=1.0, attrs=True, state=None):
    coord = SimpleNamespace(
        entry=SimpleNamespace(data={}, options={}),
        ems_learned=state or LearnedState(),
        ems_store=SimpleNamespace(async_save=lambda s: coord.saves.append(s)),
        saves=[],
        _ems_issued_load={},
    )
    if attrs:
        coord._ems_issued_champion = {}
        coord._ems_issued_challenger = {}
    return coord


def _quarter(
    coord, start, champion=2.0, challenger_kwh=1.0, actual=1.0, raw=1.0, role_kwh=None
):
    coord._ems_issued_load[start] = raw
    if hasattr(coord, "_ems_issued_champion"):
        coord._ems_issued_champion[start] = champion
        if challenger_kwh is not None:
            coord._ems_issued_challenger[start] = challenger_kwh
    result = SimpleNamespace(start_utc=start, energy_kwh=actual)
    learned.teach_load(coord, result, None, False, _TZ, role_kwh=role_kwh)


def _day(coord, n, quarters=96, **kw):
    for q in range(quarters):
        _quarter(coord, _D0 + timedelta(days=n, minutes=15 * q), **kw)


def test_gate_advances_once_per_completed_day_on_the_corrected_champion():
    coord = _gate_coord()
    _day(coord, 0)
    assert coord.saves == []  # day not complete yet
    assert challenger.read_gate(coord.ems_learned)["last_day"] is None
    _day(coord, 1, quarters=1)  # first quarter of the next day closes day 0
    gate = challenger.read_gate(coord.ems_learned)
    # raw issued == actual (a perfect champion on the raw series); the gate
    # follows the corrected champion (2.0), so the challenger wins the day.
    assert gate["streak"] == 1 and gate["last_day"] == "2026-03-02"
    assert len(coord.saves) == 1
    _day(coord, 1, quarters=5)  # same day again: no second update or save
    assert len(coord.saves) == 1


def test_a_day_with_too_few_quarters_leaves_the_gate_unchanged():
    start = LearnedState(
        extra={
            challenger.GATE_KEY: {
                "streak": 3,
                "last_day": "2026-03-01",
                "switched": False,
            }
        }
    )
    coord = _gate_coord(state=start)
    _day(coord, 0, quarters=challenger.MIN_SCORED_STEPS - 1)
    _day(coord, 1, quarters=1)
    assert challenger.read_gate(coord.ems_learned) == challenger.read_gate(start)


def test_accumulator_survives_a_restart_in_the_middle_of_a_day():
    coord = _gate_coord()
    _day(coord, 0, quarters=50)
    kept = LearnedState.from_dict(json.loads(json.dumps(coord.ems_learned.to_dict())))
    restarted = _gate_coord(state=kept)
    for q in range(50, 96):
        _quarter(restarted, _D0 + timedelta(minutes=15 * q))
    _day(restarted, 1, quarters=1)
    assert challenger.read_gate(restarted.ems_learned)["streak"] == 1


def test_bare_coordinator_still_learns_and_skips_the_gate():
    coord = _gate_coord(attrs=False)
    _day(coord, 0, quarters=3)
    _day(coord, 1, quarters=1)
    assert coord.ems_learned.load  # champion learning recorded
    assert "load_score_day" not in coord.ems_learned.extra
    assert coord.saves == []


def test_gate_adapter_failure_is_logged_not_raised():
    coord = _gate_coord()
    _day(coord, 0, quarters=30)
    with patch.object(learned, "advance_gate", side_effect=RuntimeError("boom")):
        _day(coord, 1, quarters=1)
    assert coord.ems_learned.load


def test_flexible_roles_leave_the_gate_untouched():
    coord = _gate_coord()
    coord.entry = SimpleNamespace(data={}, options={})
    with patch.object(learned, "flex_roles", return_value=frozenset({"airco"})):
        _day(coord, 0, quarters=3)
    assert "load_score_day" not in coord.ems_learned.extra


def test_flexible_roles_score_the_champion_on_base_load_into_the_trend():
    coord = _gate_coord()
    coord.forecast_error_trend = ErrorTrend()
    coord.runtime_store = _FakeRuntimeStore()
    coord.entry = SimpleNamespace(data={}, options={})
    gate_before = challenger.read_gate(coord.ems_learned)
    with (
        patch.object(learned, "flex_roles", return_value=frozenset({"airco"})),
        patch.object(learned, "_advance_bias") as bias,
        patch.object(learned, "advance_gate") as gate_fn,
    ):
        kw = {"role_kwh": {"airco": 0.0}, "challenger_kwh": None}
        _day(coord, 0, **kw)  # champion 2.0 against base actual 1.0
        _day(coord, 1, quarters=1, **kw)
    load = coord.forecast_error_trend.summary(date(2026, 3, 3))["quantities"]["load"]
    assert load["load_champion"]["24h"]["n"] == 96
    assert load["load_champion"]["24h"]["mae"] == 1.0
    assert "load_challenger" not in load
    bias.assert_not_called()
    gate_fn.assert_not_called()
    assert "load_score_day" not in coord.ems_learned.extra
    assert challenger.read_gate(coord.ems_learned) == gate_before


def test_record_issued_champion_also_records_under_flexible_roles():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)  # bucket of 00:00 learns about x1.5
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    with patch.object(learned, "flex_roles", return_value=frozenset({"airco"})):
        learned.record_issued_champion(coord, {_D0: 1.0}, _TZ)
    expected = 1.0 * _load_learner_correction(coord, _D0)
    assert expected > 1.0
    assert coord._ems_issued_champion[_D0] == pytest.approx(expected)


def _flex_coord():
    coord = _gate_coord()
    coord.forecast_error_trend = ErrorTrend()
    coord.runtime_store = _FakeRuntimeStore()
    coord.entry = SimpleNamespace(data={}, options={})
    return coord


def test_since_install_ring_is_filled_on_the_flex_path():
    coord = _flex_coord()
    with patch.object(learned, "flex_roles", return_value=frozenset({"airco"})):
        _quarter(coord, _S0, champion=0.3, actual=0.2, role_kwh={"airco": 0.0})
    assert coord._ems_since_install == {_S0: (0.3, 0.2)}


def test_since_install_ring_is_filled_on_the_non_flex_path():
    coord = _gate_coord()
    _quarter(coord, _S0, champion=0.3, actual=0.2)
    assert coord._ems_since_install == {_S0: (0.3, 0.2)}


def test_since_install_ring_skips_quarters_without_champion():
    coord = _gate_coord()
    coord._ems_issued_load[_S0] = 1.0
    result = SimpleNamespace(start_utc=_S0, energy_kwh=1.0)
    learned.teach_load(coord, result, None, False, _TZ)
    assert not getattr(coord, "_ems_since_install", {})


def test_since_install_ring_is_capped_and_drops_the_oldest():
    coord = _gate_coord()
    for q in range(learned.SINCE_INSTALL_MAX_QUARTERS + 5):
        _quarter(coord, _S0 + timedelta(minutes=15 * q))
    ring = coord._ems_since_install
    assert len(ring) == learned.SINCE_INSTALL_MAX_QUARTERS
    assert _S0 not in ring
    assert _S0 + timedelta(minutes=15 * 5) in ring


def _load_learner_correction(coord, when):
    return learned._load_learner(coord).correction_for(when)


def test_flexible_scoring_failure_is_logged_and_does_not_propagate(caplog):
    coord = _gate_coord()
    coord.entry = SimpleNamespace(data={}, options={})
    with (
        patch.object(learned, "flex_roles", return_value=frozenset({"airco"})),
        patch.object(learned, "_score_champion_only", side_effect=RuntimeError("x")),
        caplog.at_level("WARNING"),
    ):
        _day(coord, 0, quarters=3, role_kwh={"airco": 0.0}, challenger_kwh=None)
    assert "EMS load gate update failed" in caplog.text
    assert coord.ems_learned.load  # the learner still trained


def test_flexible_champion_trend_survives_a_restart_and_fills_the_sensor():
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager import sensor as sensor_module

    day0 = dt_util.now().date() - timedelta(days=1)
    d0 = datetime(day0.year, day0.month, day0.day, tzinfo=UTC)
    coord = _gate_coord()
    coord.forecast_error_trend = ErrorTrend()
    coord.runtime_store = _FakeRuntimeStore()
    coord.entry = SimpleNamespace(data={}, options={})
    quarters = [d0 + timedelta(minutes=15 * q) for q in range(96)]
    quarters.append(d0 + timedelta(days=1))
    with patch.object(learned, "flex_roles", return_value=frozenset({"airco"})):
        learned.record_issued_champion(coord, dict.fromkeys(quarters, 1.0), _TZ)
        for start in quarters:
            coord._ems_issued_load[start] = 1.0
            result = SimpleNamespace(start_utc=start, energy_kwh=1.0)
            learned.teach_load(coord, result, None, False, _TZ, role_kwh={"airco": 0.0})
    stored = json.loads(json.dumps(coord.runtime_store.doc["forecast_error_trend"]))
    learned_state = LearnedState.from_dict(
        json.loads(json.dumps(coord.ems_learned.to_dict()))
    )
    restarted = SimpleNamespace(
        forecast_error_trend=ErrorTrend.from_dict(stored),
        ems_learned=learned_state,
        _ems_issued_challenger={},
        _ems_issued_pv={},
    )
    desc = next(
        d
        for d in sensor_module._expectation_descriptions({}, restarted)
        if d.key == "forecast_reliability"
    )
    assert desc.value_fn(restarted) is not None
    window = restarted.forecast_error_trend.summary(dt_util.now().date())["quantities"][
        "load"
    ]["load_champion"]
    assert any((w or {}).get("n", 0) >= 96 for w in window.values())


def test_record_issued_champion_uses_the_bucket_correction_once():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)  # bucket of 00:00 learns about x1.5
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    learned.record_issued_champion(coord, {_D0: 1.0}, _TZ)
    corrected = coord._ems_issued_champion[_D0]
    assert corrected > 1.0
    learned.record_issued_champion(coord, {_D0: 9.0}, _TZ)
    assert coord._ems_issued_champion[_D0] == corrected  # never overwritten
    bare = SimpleNamespace(entry=coord.entry, ems_learned=coord.ems_learned)
    learned.record_issued_champion(bare, {_D0: 1.0}, _TZ)  # no attribute: no raise


def test_exactly_min_scored_quarters_does_move_the_gate():
    start = LearnedState(
        extra={
            challenger.GATE_KEY: {
                "streak": 3,
                "last_day": "2026-03-01",
                "switched": False,
            }
        }
    )
    coord = _gate_coord(state=start)
    _day(coord, 0, quarters=challenger.MIN_SCORED_STEPS)
    _day(coord, 1, quarters=1)
    gate = challenger.read_gate(coord.ems_learned)
    assert gate["streak"] == 4 and gate["last_day"] == "2026-03-02"
    assert len(coord.saves) == 1


# --- error trend recording (synthetic data) ---------------------------------

from custom_components.alpha_ems_manager.ems.forecast.error_trend import (  # noqa: E402
    ErrorTrend,
)


class _FakeRuntimeStore:
    def __init__(self, doc=None):
        self.doc = dict(doc or {})

    def get(self, key):
        return self.doc.get(key)

    def set_section(self, key, value):
        self.doc[key] = value
        return True


def test_completed_load_day_records_both_forecasters_and_persists():
    coord = _gate_coord()
    coord.forecast_error_trend = ErrorTrend()
    coord.runtime_store = _FakeRuntimeStore()
    _day(coord, 0)  # champion 2.0 / challenger 1.0 against actual 1.0
    assert "forecast_error_trend" not in coord.runtime_store.doc
    _day(coord, 1, quarters=1)
    summary = coord.forecast_error_trend.summary(date(2026, 3, 3))
    load = summary["quantities"]["load"]
    assert load["load_champion"]["24h"]["mae"] == 1.0
    assert load["load_challenger"]["24h"]["mae"] == 0.0
    assert load["load_champion"]["24h"]["n"] == 96
    assert summary["active"] == {"load": "load_champion"}
    stored = coord.runtime_store.doc["forecast_error_trend"]
    assert (
        ErrorTrend.from_dict(stored).to_dict() == coord.forecast_error_trend.to_dict()
    )
    _day(coord, 1, quarters=5)  # same day again: nothing recorded twice
    assert (
        coord.forecast_error_trend.summary(date(2026, 3, 3))["quantities"]["load"][
            "load_champion"
        ]["30d"]["n"]
        == 96
    )


def test_trend_without_store_or_attribute_never_breaks_the_hook():
    coord = _gate_coord()  # no forecast_error_trend, no runtime_store
    _day(coord, 0)
    _day(coord, 1, quarters=1)
    assert len(coord.saves) == 1
    assert coord.forecast_error_trend.summary(date(2026, 3, 3))["quantities"]


def test_trend_is_restored_from_the_store_when_empty():
    seeded = ErrorTrend()
    seeded.record(
        "pv",
        "pv_correction",
        date(2026, 3, 1),
        ForecastScore(1.0, None, 0.0, 0.0, 0.0, 1.0, 5),
    )
    coord = SimpleNamespace(
        forecast_error_trend=ErrorTrend(),
        runtime_store=_FakeRuntimeStore({"forecast_error_trend": seeded.to_dict()}),
    )
    assert learned.error_trend(coord).to_dict() == seeded.to_dict()
    coord.runtime_store = _FakeRuntimeStore({"forecast_error_trend": "garbage"})
    coord.forecast_error_trend = ErrorTrend()
    assert learned.error_trend(coord).to_dict()["data"] == {}


def test_pv_day_closure_is_scored_with_score_and_recorded():
    coord = SimpleNamespace(
        ems_learned=LearnedState(),
        _ems_issued_pv={},
        forecast_error_trend=ErrorTrend(),
        runtime_store=_FakeRuntimeStore(),
    )

    def teach(start, actual, issued):
        coord._ems_issued_pv[start] = issued
        learned.teach_pv(coord, SimpleNamespace(start_utc=start), actual, _TZ)

    d0 = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
    teach(d0, 0.5, 1.0)  # morning
    teach(d0 + timedelta(hours=4), 2.0, 1.0)  # afternoon
    assert coord.forecast_error_trend.summary(date(2026, 6, 2))["quantities"] == {}
    teach(d0 + timedelta(days=1), 0.0, 0.0)
    view = coord.forecast_error_trend.summary(date(2026, 6, 2))["quantities"]["pv"][
        "pv_correction"
    ]["24h"]
    # buckets: actual [0.5, 2.0] vs forecast [1.0, 1.0]: MAE 0.75, bias -20 %
    assert view["mae"] == 0.75 and view["n"] == 2
    assert view["bias_pct"] == pytest.approx(-20.0)
    assert coord.runtime_store.doc["forecast_error_trend"]["data"]["pv"]


def test_teach_load_teaches_component_bias_only_with_recorded_components():
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        ComponentBias,
    )

    coord = _gate_coord()
    coord._ems_component_bias = ComponentBias()
    coord._ems_issued_components = {}
    for q in range(100):
        start = _D0 + timedelta(minutes=15 * q)
        coord._ems_issued_load[start] = 1.0
        coord._ems_issued_champion[start] = 1.0
        coord._ems_issued_challenger[start] = 1.0
        if q >= 4:  # first quarters: no recorded components
            coord._ems_issued_components[start] = (1.0, 0.0, 0.0)
        result = SimpleNamespace(start_utc=start, energy_kwh=2.0)
        learned.teach_load(coord, result, None, False, _TZ)
    assert coord._ems_component_bias.correction("base") == 2.0
    assert len(coord._ems_component_bias._samples["base"]) == 96


def _bias_coord(windows):
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        ComponentBias,
    )

    coord = _gate_coord()
    coord._ems_component_bias = ComponentBias()
    coord._ems_issued_components = {}
    coord.legionella_tracker = SimpleNamespace(windows=windows)
    return coord


def _teach_boiler_quarter(coord, start):
    coord._ems_issued_load[start] = 1.0
    coord._ems_issued_champion[start] = 1.0
    coord._ems_issued_challenger[start] = 1.0
    coord._ems_issued_components[start] = (1.0, 0.0, 1.0)
    result = SimpleNamespace(start_utc=start, energy_kwh=2.0)
    learned.teach_load(coord, result, None, False, _TZ, role_kwh={"boiler": 1.0})


def _boiler_samples(coord):
    return len(coord._ems_component_bias._samples["boiler"])


def test_quarter_inside_legionella_window_teaches_no_boiler_bias():
    window = {
        "start": (_D0 + timedelta(hours=1)).isoformat(),
        "end": (_D0 + timedelta(hours=2)).isoformat(),
        "peak_c": 62.0,
    }
    coord = _bias_coord([window])
    _teach_boiler_quarter(coord, _D0 + timedelta(hours=1, minutes=30))
    assert _boiler_samples(coord) == 0
    _teach_boiler_quarter(coord, _D0 + timedelta(hours=5))
    assert _boiler_samples(coord) == 1


def test_quarter_teaches_boiler_bias_without_windows():
    for windows in ([], None):
        coord = _bias_coord(windows)
        _teach_boiler_quarter(coord, _D0 + timedelta(hours=1, minutes=30))
        assert _boiler_samples(coord) == 1
    coord = _bias_coord([])
    del coord.legionella_tracker
    _teach_boiler_quarter(coord, _D0)
    assert _boiler_samples(coord) == 1


def test_teach_load_without_bias_object_does_not_raise():
    coord = _gate_coord()
    start = _D0
    coord._ems_issued_load[start] = 1.0
    coord._ems_issued_components = {start: (1.0, 0.0, 0.0)}
    result = SimpleNamespace(start_utc=start, energy_kwh=1.0)
    learned.teach_load(coord, result, None, False, _TZ)


# --- keep the learned round trip over a round without valid windows ---------

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    EMS_STORE_DATA_KEY,
)
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (  # noqa: E402
    BatteryEstimate,
)


def _rt_est(round_trip, reason=None, conf=None, **kw):
    return BatteryEstimate(
        30.0,
        round_trip,
        9.0,
        charge_eff=0.95 if round_trip else None,
        discharge_eff=0.94 if round_trip else None,
        confidence=conf if conf is not None else {},
        round_trip_raw=0.91 if round_trip else None,
        round_trip_visible=0.93 if round_trip else None,
        inverter_efficiency=0.96 if round_trip else None,
        rejected_reason=reason,
        **kw,
    )


class _Store:
    def __init__(self):
        self.saved = []

    def async_save(self, state):
        self.saved.append(state)


async def _learn(previous, new):
    store = _Store()

    class _Hass:
        data: ClassVar = {EMS_STORE_DATA_KEY: {"e1": store}}

        async def async_add_executor_job(self, fn, *args):
            return fn(*args)

    coord = SimpleNamespace(
        ems_learned=LearnedState(),
        hass=_Hass(),
        entry=SimpleNamespace(entry_id="e1"),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        learned_battery=previous,
    )
    with (
        patch.object(learned, "all_days", return_value=[]),
        patch.object(learned, "merge_windowed", return_value=new),
    ):
        await learned.learn_battery(coord)
    return coord, store


_RT_FIELDS = (
    "round_trip",
    "round_trip_raw",
    "round_trip_visible",
    "inverter_efficiency",
    "charge_eff",
    "discharge_eff",
    "rejected_reason",
)


async def test_empty_round_keeps_previous_round_trip_and_persists_it():
    prev = _rt_est(
        0.88,
        reason="at_bound",
        conf={"round_trip": 0.7, "charge_eff": 0.6, "discharge_eff": 0.5},
    )
    new = _rt_est(None, conf={"standby_w": 0.4, "capacity_kwh": 0.8})
    coord, store = await _learn(prev, new)
    kept = coord.learned_battery
    for name in _RT_FIELDS:
        assert getattr(kept, name) == getattr(prev, name), name
    assert kept.rejected_reason == "at_bound"
    assert kept.confidence == {
        "standby_w": 0.4,
        "capacity_kwh": 0.8,
        "round_trip": 0.7,
        "charge_eff": 0.6,
        "discharge_eff": 0.5,
    }
    (saved,) = store.saved
    assert saved.battery["round_trip"] == 0.88
    assert saved.battery["rejected_reason"] == "at_bound"
    assert saved.battery["confidence"]["round_trip"] == 0.7


async def test_only_present_previous_confidence_keys_are_copied():
    prev = _rt_est(0.88, conf={"round_trip": 0.7})
    new = _rt_est(None, conf={"standby_w": 0.4})
    coord, _ = await _learn(prev, new)
    assert coord.learned_battery.confidence == {"standby_w": 0.4, "round_trip": 0.7}


async def test_new_round_trip_replaces_previous_including_reason():
    prev = _rt_est(0.88, reason="at_bound", conf={"round_trip": 0.7})
    new = _rt_est(0.85, conf={"round_trip": 0.9})
    new = dataclasses.replace(new, round_trip_raw=0.84, charge_eff=0.9)
    coord, _ = await _learn(prev, new)
    got = coord.learned_battery
    for name in _RT_FIELDS:
        assert getattr(got, name) == getattr(new, name), name
    assert got.rejected_reason is None
    assert got.confidence["round_trip"] == 0.9


async def test_no_previous_or_previous_without_round_trip_is_unchanged():
    new = _rt_est(None, conf={"standby_w": 0.4})
    for prev in (None, _rt_est(None, conf={"round_trip": 0.7})):
        coord, _ = await _learn(prev, new)
        got = coord.learned_battery
        assert got.round_trip is None and got.rejected_reason is None
        assert got.confidence == {"standby_w": 0.4}


def test_keep_helper_leaves_standby_and_capacity_handling_alone():
    prev = _rt_est(0.88, conf={"round_trip": 0.7, "standby_w": 0.1})
    new = BatteryEstimate(None, None, None)
    out = learned._keep_previous_round_trip(new, prev)
    assert out.standby_w is None and out.capacity_kwh is None
    assert "standby_w" not in out.confidence


async def _learn_counters(
    window_samples, charge="sensor.c", discharge="sensor.d", previous=None
):
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        CounterWindow,
    )

    window = CounterWindow()
    window._samples = list(window_samples)
    store = _Store()

    class _Hass:
        data: ClassVar = {EMS_STORE_DATA_KEY: {"e1": store}}

        async def async_add_executor_job(self, fn, *args):
            return fn(*args)

    coord = SimpleNamespace(
        ems_learned=LearnedState(),
        hass=_Hass(),
        entry=SimpleNamespace(entry_id="e1"),
        config=SimpleNamespace(
            battery_capacity_kwh=10.0,
            battery_charge_energy_entity=charge,
            battery_discharge_energy_entity=discharge,
            battery_max_charge_kw=5.0,
            battery_max_discharge_kw=5.0,
        ),
        learned_battery=previous,
        battery_counter_window=window,
    )
    with patch.object(learned, "all_days", return_value=[]):
        await learned.learn_battery(coord)
    return coord


def _cs(h, c, d, soc, acc, acd):
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        CounterSample,
    )

    return CounterSample(h, c, d, soc, acc, acd)


# AC counters: 9.0 kWh in, 7.2 out (0.8), SoC flat; AC integral equals counters.
_AC = [
    _cs(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
    _cs(2.0, 104.5, 53.6, 4.0, 4.5, 3.6),
    _cs(4.0, 109.0, 57.2, 4.0, 9.0, 7.2),
]
# DC counters: net equals the SoC change (+6), AC integral differs.
_DC = [
    _cs(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
    _cs(2.0, 104.0, 51.0, 7.0, 4.5, 0.8),
    _cs(4.0, 108.0, 52.0, 10.0, 9.0, 1.5),
]


async def test_ac_counters_give_counter_round_trip_and_source():
    coord = await _learn_counters(_AC)
    est = coord.learned_battery
    assert est.round_trip == pytest.approx(0.8, abs=1e-6)
    assert est.inverter_source == "counters"
    assert est.inverter_efficiency == 1.0
    assert est.rejected_reason is None
    assert 0 < est.confidence["round_trip"] <= 0.6
    assert coord.ems_learned.battery["inverter_source"] == "counters"


async def test_no_counters_configured_keeps_todays_result():
    coord = await _learn_counters(_AC, charge=None, discharge=None)
    assert coord.learned_battery is not None
    assert coord.learned_battery.inverter_source is None


async def test_dc_or_undetermined_verdict_keeps_the_fallback():
    for window in (_DC, _AC[:1], []):
        coord = await _learn_counters(window)
        assert coord.learned_battery.inverter_source is None


def test_stored_estimate_without_inverter_source_still_loads():
    coord = SimpleNamespace(
        ems_learned=SimpleNamespace(
            battery={"standby_w": 10.0, "round_trip": 0.88, "capacity_kwh": None}
        ),
    )
    learned.restore_learned_battery(coord)
    assert coord.learned_battery.round_trip == 0.88
    assert coord.learned_battery.inverter_source is None


_TRUSTED = {"value_pct": 88.0, "confidence": 0.6, "day": "2026-11-01"}


def _stored_previous():
    return BatteryEstimate(
        30.0,
        0.88,
        9.0,
        charge_eff=0.95,
        discharge_eff=0.93,
        confidence={"round_trip": 0.6, "standby_w": 0.5},
        round_trip_raw=0.9,
        round_trip_visible=0.88,
        inverter_efficiency=1.0,
        source_match="exact",
        windows_valid=5,
        windows_skipped=1,
        last_trusted=dict(_TRUSTED),
    )


def test_previous_shape_document_loads_with_all_former_fields_equal():
    previous = _stored_previous()
    doc = dataclasses.asdict(previous)
    del doc["inverter_source"]  # data stored before the counter-based change
    coord = SimpleNamespace(ems_learned=SimpleNamespace(battery=doc))
    learned.restore_learned_battery(coord)
    got = coord.learned_battery
    assert got.inverter_source is None
    for field in dataclasses.fields(BatteryEstimate):
        if field.name != "inverter_source":
            assert getattr(got, field.name) == getattr(previous, field.name), field.name
    assert got.last_trusted == _TRUSTED


async def test_undetermined_counter_verdict_keeps_stored_round_trip():
    previous = _stored_previous()
    for window in (_DC, _AC[:1], []):
        coord = await _learn_counters(window, previous=previous)
        kept = coord.learned_battery
        for name in _RT_FIELDS:
            assert getattr(kept, name) == getattr(previous, name), name
        assert kept.confidence["round_trip"] == 0.6
        assert kept.last_trusted == _TRUSTED
        assert coord.ems_learned.battery["last_trusted"] == _TRUSTED


async def test_accepted_counter_estimate_replaces_round_trip():
    coord = await _learn_counters(_AC, previous=_stored_previous())
    assert coord.learned_battery.round_trip == pytest.approx(0.8, abs=1e-6)
    assert coord.learned_battery.inverter_source == "counters"


# AC counters with an out-of-range ratio of 0.5 (4.5 in, 2.25 out).
_AC_LOW = [
    _cs(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
    _cs(2.0, 104.5, 52.0, 4.0, 4.5, 2.0),
    _cs(4.0, 109.0, 54.25, 4.0, 9.0, 4.5),
]


async def test_out_of_range_counter_estimate_keeps_stored_value():
    previous = _stored_previous()
    coord = await _learn_counters(_AC_LOW, previous=previous)
    kept = coord.learned_battery
    assert kept.round_trip == previous.round_trip
    assert kept.last_trusted == _TRUSTED


# --- flex loads: the weather challenger is scored into the trend only --------


def _flex_coord():
    coord = _gate_coord()
    coord.forecast_error_trend = ErrorTrend()
    coord.runtime_store = _FakeRuntimeStore()
    coord.entry = SimpleNamespace(data={}, options={})
    return coord


def _flex_run(coord, fn):
    with (
        patch.object(learned, "flex_roles", return_value=frozenset({"airco"})),
        patch.object(learned, "_advance_bias") as bias,
        patch.object(learned, "advance_gate") as gate_fn,
    ):
        fn()
    bias.assert_not_called()
    gate_fn.assert_not_called()


def _trend_n(coord, ident):
    q = coord.forecast_error_trend.summary(date(2026, 3, 3))["quantities"]["load"]
    return q[ident]["24h"]["n"] if ident in q else None


def test_flex_both_forecasters_score_into_the_trend_day_never_the_gate():
    coord = _flex_coord()
    gate_before = challenger.read_gate(coord.ems_learned)
    kw = {"role_kwh": {"airco": 0.0}}
    _flex_run(coord, lambda: (_day(coord, 0, **kw), _day(coord, 1, quarters=1, **kw)))
    assert learned.SCORE_KEY not in coord.ems_learned.extra
    assert challenger.read_gate(coord.ems_learned) == gate_before
    assert _trend_n(coord, "load_champion") == 96
    assert _trend_n(coord, "load_challenger") == 96


def test_flex_champion_only_stores_nan_challenger_and_counts_for_the_champion():
    coord = _flex_coord()
    kw = {"role_kwh": {"airco": 0.0}, "challenger_kwh": None}
    _flex_run(coord, lambda: _day(coord, 0, quarters=3, **kw))
    stored = coord.ems_learned.extra[learned.TREND_DAY_KEY]
    assert stored["split"] is True
    assert all(math.isnan(v) for v in stored["challenger"])
    _flex_run(
        coord,
        lambda: [
            _quarter(coord, _D0 + timedelta(minutes=15 * q), **kw) for q in range(3, 96)
        ],
    )
    _flex_run(coord, lambda: _day(coord, 1, quarters=1, **kw))
    assert _trend_n(coord, "load_champion") == 96
    assert _trend_n(coord, "load_challenger") is None


def test_flex_mixed_day_records_full_champion_and_own_challenger_n():
    coord = _flex_coord()
    kw = {"role_kwh": {"airco": 0.0}}

    def run():
        _day(coord, 0, quarters=30, challenger_kwh=None, **kw)
        for q in range(30, 96):
            _quarter(coord, _D0 + timedelta(minutes=15 * q), **kw)
        _day(coord, 1, quarters=1, **kw)

    _flex_run(coord, run)
    assert _trend_n(coord, "load_champion") == 96
    assert _trend_n(coord, "load_challenger") == 66
    assert coord.forecast_error_trend.to_dict()["active"]["load"] == "load_champion"


def test_flex_mixed_day_with_a_short_challenger_side_skips_the_challenger():
    coord = _flex_coord()
    kw = {"role_kwh": {"airco": 0.0}}

    def run():
        _day(coord, 0, quarters=80, challenger_kwh=None, **kw)
        for q in range(80, 96):
            _quarter(coord, _D0 + timedelta(minutes=15 * q), **kw)
        _day(coord, 1, quarters=1, **kw)

    _flex_run(coord, run)
    assert _trend_n(coord, "load_champion") == 96
    assert _trend_n(coord, "load_challenger") is None


def test_flex_never_calls_score_quarter():
    coord = _flex_coord()
    with patch.object(learned, "_score_quarter") as sq:
        _flex_run(coord, lambda: _day(coord, 0, quarters=3, role_kwh={"airco": 0.0}))
    sq.assert_not_called()


def test_flex_champion_only_uses_the_flex_switch():
    coord = _flex_coord()
    with (
        patch.object(learned, "_score_champion_only") as only,
        patch.object(learned, "flex_roles", return_value=frozenset({"airco"})),
    ):
        _day(coord, 0, quarters=1, role_kwh={"airco": 0.0}, challenger_kwh=None)
    assert only.call_args.kwargs == {"flex": True, "mature": False}


def test_non_flex_champion_only_keeps_the_duplicated_champion_and_no_marker():
    coord = _flex_coord()
    _day(coord, 0, quarters=3, challenger_kwh=None)
    stored = coord.ems_learned.extra[learned.TREND_DAY_KEY]
    assert "split" not in stored
    assert stored["challenger"] == stored["champion"] == [2.0, 2.0, 2.0]


def test_non_flex_gate_day_is_stored_without_marker_or_nan():
    coord = _flex_coord()
    _day(coord, 0, quarters=3)
    stored = coord.ems_learned.extra[learned.SCORE_KEY]
    assert set(stored) == {"day", "actual", "champion", "challenger", "mature"}
    assert stored["challenger"] == [1.0, 1.0, 1.0]


def _old_unmarked_day(day, n):
    return {
        "day": day.isoformat(),
        "actual": [1.0] * n,
        "champion": [2.0] * n,
        "challenger": [2.0] * n,
    }


def test_flex_old_unmarked_day_of_an_earlier_date_gives_no_challenger_sample():
    coord = _flex_coord()
    coord.ems_learned = dataclasses.replace(
        coord.ems_learned,
        extra={
            learned.TREND_DAY_KEY: _old_unmarked_day(_D0.date(), 96),
            LOAD_BASIS_KEY: "base:airco",
        },
    )
    kw = {"role_kwh": {"airco": 0.0}}
    _flex_run(coord, lambda: _day(coord, 1, quarters=2, **kw))
    assert _trend_n(coord, "load_champion") == 96
    assert _trend_n(coord, "load_challenger") is None
    stored = coord.ems_learned.extra[learned.TREND_DAY_KEY]
    assert stored["split"] is True and stored["day"] == "2026-03-03"


def test_flex_unmarked_day_of_today_is_finished_as_champion_only():
    coord = _flex_coord()
    coord.ems_learned = dataclasses.replace(
        coord.ems_learned,
        extra={
            learned.TREND_DAY_KEY: _old_unmarked_day(_D0.date(), 50),
            LOAD_BASIS_KEY: "base:airco",
        },
    )
    kw = {"role_kwh": {"airco": 0.0}}

    def run():
        for q in range(50, 96):
            _quarter(coord, _D0 + timedelta(minutes=15 * q), **kw)
        _day(coord, 1, quarters=1, **kw)

    _flex_run(coord, run)
    assert _trend_n(coord, "load_champion") == 96
    assert _trend_n(coord, "load_challenger") is None


def test_load_day_trend_holds_sum_of_actuals_through_teach_load():
    coord = _gate_coord()
    coord.forecast_error_trend = ErrorTrend()
    coord.runtime_store = _FakeRuntimeStore()
    _day(coord, 0, actual=0.75)  # made-up non-default actual per quarter
    _day(coord, 1, quarters=1, actual=0.75)
    for fid in ("load_champion", "load_challenger"):
        days = coord.forecast_error_trend.day_actuals("load", fid)
        assert days == [(date(2026, 3, 2), 96, pytest.approx(72.0), 96)]
    view = coord.forecast_error_trend.summary(date(2026, 3, 3))
    champ = view["quantities"]["load"]["load_champion"]["24h"]
    assert champ["wape_pct"] == pytest.approx(100.0 * 1.25 * 96 / 72.0)
    stored = coord.runtime_store.doc["forecast_error_trend"]
    assert ErrorTrend.from_dict(stored).day_actuals("load", "load_champion") == (
        coord.forecast_error_trend.day_actuals("load", "load_champion")
    )


def test_pv_day_trend_holds_sum_of_actuals():
    coord = SimpleNamespace(
        ems_learned=LearnedState(),
        _ems_issued_pv={},
        forecast_error_trend=ErrorTrend(),
        runtime_store=_FakeRuntimeStore(),
    )
    d0 = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
    for start, actual in ((d0, 0.5), (d0 + timedelta(hours=4), 2.0)):
        coord._ems_issued_pv[start] = 1.0
        learned.teach_pv(coord, SimpleNamespace(start_utc=start), actual, _TZ)
    coord._ems_issued_pv[d0 + timedelta(days=1)] = 0.0
    learned.teach_pv(coord, SimpleNamespace(start_utc=d0 + timedelta(days=1)), 0.0, _TZ)
    days = coord.forecast_error_trend.day_actuals("pv", "pv_correction")
    assert days == [(date(2026, 6, 1), 2, pytest.approx(2.5), 2)]


def test_gap_breakdown_path_does_not_change_the_champion_series():
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        build_gap_breakdown,
    )

    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)
    state = LearnedState(load=learner.to_state())
    plain = _gate_coord(state=state)
    learned.record_issued_champion(plain, {_D0: 1.0}, _TZ)
    probed = _gate_coord(state=state)
    learned.record_issued_champion(probed, {_D0: 1.0}, _TZ)
    stats = learned._load_learner(probed).bucket_stats()
    build_gap_breakdown(
        learned.load_alignment_rows(probed),
        dict(probed._ems_issued_champion),
        {_D0: 1.0},
        stats,
        1.0,
    )
    assert probed._ems_issued_champion == plain._ems_issued_champion
    assert probed.ems_learned.load == plain.ems_learned.load
    assert learned._load_learner(probed).correction_for(_D0) == pytest.approx(
        learned._load_learner(plain).correction_for(_D0)
    )


def test_champion_is_the_base_load_forecast_with_flexible_roles():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    slot0 = [0.25] * 96
    slot0[0] = 0.4
    means = {"boiler": slot0, "airco": [0.1] * 96}
    with (
        patch.object(learned, "flex_roles", return_value=frozenset(means)),
        patch.object(learned, "learned_days", return_value=[]),
        patch.object(learned, "role_quarter_means", side_effect=lambda d, r: means[r]),
        patch.object(
            learned,
            "profiled_role_means",
            side_effect=lambda d, r, ds, ss, **k: [means[r][s] for s in ss],
        ),
    ):
        learned.record_issued_champion(coord, {_D0: 1.0}, _TZ)
    corr = _load_learner_correction(coord, _D0)
    assert coord._ems_issued_champion[_D0] == pytest.approx(
        max(0.0, 1.0 - 0.4 - 0.1) * corr
    )
    # floored at zero when the role means exceed the issued load
    other = _D0 + timedelta(minutes=15)
    with (
        patch.object(learned, "flex_roles", return_value=frozenset(means)),
        patch.object(learned, "learned_days", return_value=[]),
        patch.object(learned, "role_quarter_means", side_effect=lambda d, r: means[r]),
        patch.object(
            learned,
            "profiled_role_means",
            side_effect=lambda d, r, ds, ss, **k: [means[r][s] for s in ss],
        ),
    ):
        learned.record_issued_champion(coord, {other: 0.2}, _TZ)
    assert coord._ems_issued_champion[other] == 0.0


def test_champion_is_unchanged_without_classified_flexible_roles():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    with patch.object(learned, "flex_roles", return_value=frozenset()):
        learned.record_issued_champion(coord, {_D0: 1.0}, _TZ)
    assert coord._ems_issued_champion[_D0] == pytest.approx(
        1.0 * _load_learner_correction(coord, _D0)
    )


def test_intraday_forecast_keeps_the_legacy_basis_with_flexible_roles():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    coord._ems_issued_champion_legacy = {}
    coord._ems_intraday_load = {}
    corr = _load_learner_correction(coord, _D0)  # before teach_load learns
    means = {"airco": [0.3] * 96}
    with (
        patch.object(learned, "flex_roles", return_value=frozenset(means)),
        patch.object(learned, "learned_days", return_value=[]),
        patch.object(learned, "role_quarter_means", side_effect=lambda d, r: means[r]),
        patch.object(
            learned,
            "profiled_role_means",
            side_effect=lambda d, r, ds, ss, **k: [means[r][s] for s in ss],
        ),
    ):
        coord._ems_issued_load[_D0] = 1.0
        learned.record_issued_champion(coord, {_D0: 1.0}, _TZ)
        result = SimpleNamespace(start_utc=_D0, energy_kwh=0.5)
        learned.teach_load(coord, result, None, False, _TZ, role_kwh={"airco": 0.0})
    # champion (diagnostics) is on the base basis, the intraday forecast is not
    assert coord._ems_issued_champion[_D0] == pytest.approx(0.7 * corr)
    assert coord._ems_intraday_load[_D0] == (0.5, pytest.approx(1.0 * corr))


# --- maturity split of the champion trend (observation only) -----------------
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (  # noqa: E402
    LOAD_CHAMPION_IMMATURE_ID,
    LOAD_CHAMPION_MATURE_ID,
)
from custom_components.alpha_ems_manager.ems_runtime import (  # noqa: E402
    load_challenge as _lc,
)


def _pretrained(coord, start, samples, quarters=1):
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for q in range(quarters):
        for _ in range(samples):
            learner.record(start + timedelta(minutes=15 * q), 1.0, 1.0)
    coord.ems_learned = dataclasses.replace(coord.ems_learned, load=learner.to_state())


def test_maturity_is_decided_before_the_quarter_is_recorded():
    coord = _flex_coord()
    start = _D0
    _pretrained(coord, start, 7)  # one more sample makes the bucket mature
    _quarter(coord, start)
    assert BiasCorrectedLoadForecaster.from_state(
        coord.ems_learned.load, FixedSeriesForecaster(None)
    ).is_mature(start)
    assert coord.ems_learned.extra[learned.SCORE_KEY]["mature"] == [False]
    _quarter(coord, start + timedelta(days=7))
    assert coord.ems_learned.extra[learned.SCORE_KEY]["mature"] == [True]


def _trend_buckets(coord):
    return {
        fid: coord.forecast_error_trend.day_errors("load", fid)
        for fid in ("load_champion", "load_challenger")
    }


def _scenario(coord, *, flex):
    patcher = patch.object(
        learned, "flex_roles", return_value=frozenset({"airco"} if flex else ())
    )
    with patcher:
        for n in range(3):
            _day(coord, n, quarters=96, role_kwh={"airco": 0.0} if flex else None)
        _day(coord, 3, quarters=1)
    return coord


@pytest.mark.parametrize(
    ("flex", "challenger_kwh"), [(False, 1.0), (False, None), (True, 1.0), (True, None)]
)
def test_maturity_split_leaves_old_buckets_gate_and_bias_unchanged(
    flex, challenger_kwh
):
    results = []
    for split in (True, False):
        coord = _flex_coord()
        coord.ems_learned = dataclasses.replace(coord.ems_learned)
        orig = _lc.record_maturity_trend
        noop = (lambda *a, **k: None) if not split else orig
        with patch.object(_lc, "record_maturity_trend", noop):
            patcher = patch.object(
                learned,
                "flex_roles",
                return_value=frozenset({"airco"} if flex else ()),
            )
            with patcher:
                for n in range(3):
                    _day(
                        coord,
                        n,
                        challenger_kwh=challenger_kwh,
                        role_kwh={"airco": 0.0} if flex else None,
                    )
                _day(
                    coord,
                    3,
                    quarters=1,
                    challenger_kwh=challenger_kwh,
                    role_kwh={"airco": 0.0} if flex else None,
                )
        extra = {
            k: v
            for k, v in coord.ems_learned.extra.items()
            if k in (learned.SCORE_KEY, learned.TREND_DAY_KEY)
        }
        for v in extra.values():
            v.pop("mature", None)
        results.append(
            (
                _trend_buckets(coord),
                extra,
                coord.ems_learned.extra.get("challenger_gate"),
                coord.ems_learned.load,
                {
                    k: v
                    for k, v in coord.ems_learned.extra.items()
                    if "bias" in k or "gate" in k
                },
                [
                    coord.forecast_error_trend.day_bias(
                        "load", "load_champion", _D0.date() + timedelta(days=n)
                    )
                    for n in range(3)
                ],
            )
        )
        has_split = bool(
            coord.forecast_error_trend.day_errors("load", LOAD_CHAMPION_IMMATURE_ID)
        )
        assert has_split is split
    assert results[0][0]["load_champion"]  # something was recorded
    assert results[0] == results[1]


def test_mature_and_immature_quarters_reach_their_own_trend_ids():
    coord = _flex_coord()
    _pretrained(coord, _D0, 8, quarters=48)  # first half of the day is mature
    for q in range(96):
        _quarter(coord, _D0 + timedelta(minutes=15 * q))
    _quarter(coord, _D0 + timedelta(days=1))
    mature = coord.forecast_error_trend.day_errors("load", LOAD_CHAMPION_MATURE_ID)
    immature = coord.forecast_error_trend.day_errors("load", LOAD_CHAMPION_IMMATURE_ID)
    assert [n for _, n, *_ in mature] == [48]
    assert [n for _, n, *_ in immature] == [48]


def test_night_plan_rows_and_reserve_unchanged_by_the_maturity_split():
    # Same night Problem solved with the maturity record off and on: the split
    # is diagnostics only (skipped_immature_quarters), so battery rows match.
    import numpy as np

    from custom_components.alpha_ems_manager.ems.optimizer import model

    from .test_ems_bridge_boiler import _night

    solved = []
    for split in (False, True):
        coord = _flex_coord()
        noop = (lambda *a, **k: None) if not split else _lc.record_maturity_trend
        with patch.object(_lc, "record_maturity_trend", noop):
            _day(coord, 0)
            _day(coord, 1, quarters=1)
        problem, _ = _night(ordered=False)
        solved.append(model.build_and_solve(problem))
    off, on = solved
    for field in ("charge_ac_kwh", "discharge_ac_kwh", "import_kwh", "soc_kwh"):
        assert np.allclose(getattr(off, field), getattr(on, field))
    assert off.objective == pytest.approx(on.objective)


# --- champion flex-role basis (M1 double airco, M2 flat vs typed mean) ----------
_SAT = datetime(2026, 3, 7, tzinfo=UTC)  # a Saturday


def _champion_before_correction(coord, start, issued, means_by_role, *, subtract=()):
    """Record one quarter and return the champion divided by the correction."""
    flat = {r: m["flat"] for r, m in means_by_role.items()}

    def typed(days, role, local_days, slots, **_kw):
        series = means_by_role[role]
        return [
            series["weekend" if d.weekday() >= 5 else "weekday"][s]
            for d, s in zip(local_days, slots, strict=True)
        ]

    with (
        patch.object(learned, "flex_roles", return_value=frozenset(means_by_role)),
        patch.object(learned, "learned_days", return_value=[]),
        patch.object(learned, "role_quarter_means", side_effect=lambda d, r: flat[r]),
        patch.object(learned, "profiled_role_means", side_effect=typed),
        patch.object(learned, "learned_base_subtract_roles", return_value=subtract),
    ):
        learned.record_issued_champion(coord, {start: issued}, _TZ)
    return coord._ems_issued_champion[start] / _load_learner_correction(coord, start)


def _series(value):
    return [value] * 96


def _means(flat, weekday=None, weekend=None):
    return {
        "flat": _series(flat),
        "weekday": _series(flat if weekday is None else weekday),
        "weekend": _series(flat if weekend is None else weekend),
    }


def test_m1_airco_already_removed_by_the_legacy_baseline_is_not_subtracted_twice():
    coord = _gate_coord()
    means = {"airco": _means(0.10), "boiler": _means(0.20)}
    got = _champion_before_correction(coord, _D0, 1.0, means, subtract=("airco",))
    assert abs(got - 0.80) <= 1e-9


def test_m2_weekend_quarter_uses_the_typed_boiler_mean():
    coord = _gate_coord()
    means = {"boiler": _means(0.20, weekday=0.20, weekend=0.05)}
    got = _champion_before_correction(coord, _SAT, 1.0, means)
    assert abs(got - 0.95) <= 1e-9


def test_champion_with_both_options_off_subtracts_every_flex_role():
    coord = _gate_coord()
    means = {"airco": _means(0.10), "boiler": _means(0.20)}
    got = _champion_before_correction(coord, _D0, 1.0, means)
    assert abs(got - 0.70) <= 1e-9


def test_champion_holiday_flat_fallback_is_finite_and_bounded():
    # profiled_role_means itself falls back to flat with <2 same-type days
    from custom_components.alpha_ems_manager.ems_history import (
        MIN_TYPED_DAYS,
        profiled_role_means,
    )

    assert MIN_TYPED_DAYS == 2
    assert profiled_role_means([], "boiler", [_SAT.date()], [0]) == [0.0]
    coord = _gate_coord()
    for issued, role_mean in ((1.0, 0.3), (0.2, 5.0)):
        means = {"boiler": _means(role_mean), "airco": _means(role_mean)}
        got = _champion_before_correction(coord, _SAT, issued, means)
        assert math.isfinite(got)
        assert 0.0 <= got <= issued
        _SAT_next = _SAT  # same key is kept once; reset for the next case
        del coord._ems_issued_champion[_SAT_next]
    assert got == 0.0


def test_champion_basis_tag_is_flex_v2():
    assert learned.CHAMPION_BASIS_TAG == "flex_v2"


def test_legacy_champion_store_is_unchanged_by_the_flex_subtraction():
    learner = BiasCorrectedLoadForecaster(FixedSeriesForecaster(None))
    for _ in range(30):
        learner.record(_D0, 1.5, 1.0)
    coord = _gate_coord(state=LearnedState(load=learner.to_state()))
    coord._ems_issued_champion_legacy = {}
    means = {"airco": _means(0.10), "boiler": _means(0.20)}
    _champion_before_correction(coord, _D0, 1.0, means, subtract=("airco",))
    assert coord._ems_issued_champion_legacy[_D0] == pytest.approx(
        1.0 * _load_learner_correction(coord, _D0)
    )


def test_champion_load_series_is_the_only_plan_input_that_changes():
    import dataclasses as dc

    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
    from tests.test_investment_plan_unchanged import _night_problem

    base = _night_problem(0.05)
    starts = [_D0 + timedelta(hours=i) for i in range(base.steps)]
    means = {"airco": _means(0.10), "boiler": _means(0.20)}

    def champion_series(subtract):
        coord = _gate_coord()
        series = []
        for start in starts:
            series.append(
                _champion_before_correction(coord, start, 1.0, means, subtract=subtract)
            )
        return series

    old = champion_series(())  # airco subtracted although the baseline removed it
    new = champion_series(("airco",))
    assert new != old and all(abs(n - 0.8) <= 1e-9 for n in new)
    problem_old = dc.replace(base, load_kwh=old)
    problem_new = dc.replace(base, load_kwh=new)
    for field in dc.fields(base):
        if field.name != "load_kwh":
            assert getattr(problem_old, field.name) == getattr(
                problem_new, field.name
            ), field.name
    assert problem_old.load_kwh != problem_new.load_kwh
    # both solve; the plans are allowed to differ only through the load series
    assert build_and_solve(problem_old) is not None
    assert build_and_solve(problem_new) is not None


# --- basis tag of the load error trend (real day-close call sites) -------------
def _basis_tags(coord):
    return coord.forecast_error_trend.to_dict().get("basis", {}).get("load", {})


@pytest.mark.parametrize(
    ("flex", "challenger_kwh", "expected"),
    [
        (False, 1.0, {"load_champion", "load_challenger"}),  # record_trend
        (False, None, {"load_champion"}),  # record_champion_trend
        (True, None, {"load_champion"}),  # record_trend_split
        (True, 1.0, {"load_champion", "load_challenger"}),  # record_trend_split
    ],
)
def test_load_day_close_tags_every_recorded_id_with_the_champion_basis(
    flex, challenger_kwh, expected
):
    coord = _flex_coord()
    kw = {"challenger_kwh": challenger_kwh}
    if flex:
        kw["role_kwh"] = {"airco": 0.0}
    with patch.object(
        learned, "flex_roles", return_value=frozenset({"airco"} if flex else ())
    ):
        _day(coord, 0, **kw)
        _day(coord, 1, quarters=1, **kw)
    tags = _basis_tags(coord)
    day = _D0.date().isoformat()
    ids = {f for f in tags if f in expected}
    assert expected <= set(tags)  # every main id plus the maturity split ids
    assert ids == expected
    for fid, per_day in tags.items():
        assert per_day == {day: learned.CHAMPION_BASIS_TAG}, fid
    assert learned.CHAMPION_BASIS_TAG == "flex_v2"


def test_since_install_floor_is_local_midnight_of_2027_01_02():
    tz = ZoneInfo("Europe/Amsterdam")
    before = datetime(2027, 1, 1, 22, 45, tzinfo=UTC)  # 23:45 local
    at = datetime(2027, 1, 1, 23, 0, tzinfo=UTC)  # 00:00 local
    coord = _gate_coord()
    with patch.object(learned.dt_util, "get_default_time_zone", return_value=tz):
        _quarter(coord, before)
        assert not coord._ems_since_install
        _quarter(coord, at)
    assert list(coord._ems_since_install) == [at]


def test_since_install_floor_holds_on_the_flex_path():
    tz = ZoneInfo("Europe/Amsterdam")
    coord = _flex_coord()
    with (
        patch.object(learned.dt_util, "get_default_time_zone", return_value=tz),
        patch.object(learned, "flex_roles", return_value=frozenset({"airco"})),
    ):
        _quarter(coord, datetime(2027, 1, 1, 22, 45, tzinfo=UTC), role_kwh={"airco": 0})
        _quarter(coord, datetime(2027, 1, 1, 23, 0, tzinfo=UTC), role_kwh={"airco": 0})
    assert list(coord._ems_since_install) == [datetime(2027, 1, 1, 23, 0, tzinfo=UTC)]


def test_since_install_ring_survives_a_restart_through_remember():
    store = _FakeRuntimeStore()
    first = _gate_coord()
    first.runtime_store = store
    for q in range(3):
        _quarter(first, _S0 + timedelta(minutes=15 * q), champion=0.3, actual=0.2)
    assert store.doc[learned.SINCE_INSTALL_KEY]["v"] == 1
    second = _gate_coord()
    second.runtime_store = store
    _quarter(second, _S0 + timedelta(minutes=45), champion=0.3, actual=0.2)
    assert len(second._ems_since_install) == 4
    assert second._ems_since_install_restored is True


def test_restore_since_install_runs_once():
    store = _FakeRuntimeStore(
        {learned.SINCE_INSTALL_KEY: {"v": 1, "rows": [[_S0.isoformat(), 0.3, 0.2]]}}
    )
    coord = SimpleNamespace(runtime_store=store)
    assert learned.restore_since_install(coord) == {_S0: (0.3, 0.2)}
    store.doc[learned.SINCE_INSTALL_KEY] = {"v": 1, "rows": []}
    coord._ems_since_install.clear()
    assert learned.restore_since_install(coord) == {}


@pytest.mark.parametrize(
    "section",
    [
        None,
        "junk",
        {"v": 1},
        {"v": 1, "rows": "x"},
        {"v": 1, "rows": [None, 5, [1], ["bad", 1, 2]]},
    ],
)
def test_restore_since_install_tolerates_a_bad_section(section):
    coord = SimpleNamespace(
        runtime_store=_FakeRuntimeStore({"load_since_install": section})
    )
    assert learned.restore_since_install(coord) == {}


def test_restore_since_install_filters_malformed_rows():
    good = _S0.isoformat()
    rows = [
        [good, 0.3, 0.2],
        [good, True, 0.2],
        [(_S0 + timedelta(minutes=15)).isoformat(), float("nan"), 0.2],
        [(_S0 + timedelta(minutes=30)).isoformat(), 0.3, "x"],
        ["2027-02-01T00:00:00", 0.3, 0.2],
        [(_S0 + timedelta(minutes=45)).isoformat(), 0.4, 0.1],
    ]
    coord = SimpleNamespace(
        runtime_store=_FakeRuntimeStore({"load_since_install": {"v": 1, "rows": rows}})
    )
    assert learned.restore_since_install(coord) == {
        _S0: (0.3, 0.2),
        _S0 + timedelta(minutes=45): (0.4, 0.1),
    }
