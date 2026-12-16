"""Tests for the learned-state COP gate wiring (invented data only)."""

from __future__ import annotations

import dataclasses
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.forecast.cop_learn import CopSample
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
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


def _quarter(coord, start, champion=2.0, challenger_kwh=1.0, actual=1.0, raw=1.0):
    coord._ems_issued_load[start] = raw
    if hasattr(coord, "_ems_issued_champion"):
        coord._ems_issued_champion[start] = champion
        coord._ems_issued_challenger[start] = challenger_kwh
    result = SimpleNamespace(start_utc=start, energy_kwh=actual)
    learned.teach_load(coord, result, None, False, _TZ)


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


def test_teach_load_without_bias_object_does_not_raise():
    coord = _gate_coord()
    start = _D0
    coord._ems_issued_load[start] = 1.0
    coord._ems_issued_components = {start: (1.0, 0.0, 0.0)}
    result = SimpleNamespace(start_utc=start, energy_kwh=1.0)
    learned.teach_load(coord, result, None, False, _TZ)
