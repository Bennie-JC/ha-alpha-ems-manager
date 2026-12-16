"""Bias correction wiring: day gate, restore, apply sites and the reset (synthetic)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    LOAD_CHAMPION_ID,
    PV_CORRECTION_ID,
    BiasCorrectionState,
    ErrorTrend,
)
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_runtime import learned

START = date(2026, 3, 1)
T0 = datetime(2026, 3, 20, tzinfo=UTC)


class FakeStore:
    def __init__(self) -> None:
        self.sections: dict = {}

    def get(self, key):
        return self.sections.get(key)

    def set_section(self, key, value) -> bool:
        self.sections[key] = value
        return True


class FakeEvidence:
    def __init__(self, regret_by_day: dict[str, dict]) -> None:
        self.days = regret_by_day

    def get_day(self, day: str):
        rec = self.days.get(day)
        return None if rec is None else {"regret": rec}


def _regret(execution, forecast, model):
    return {
        "split": "computed",
        "components": {
            "execution": {"value": execution},
            "forecast": {"value": forecast},
            "model_threshold": {"value": model},
        },
    }


def _coord(regret: dict, load_bias=10.0, pv_bias=-5.0, days=12):
    trend = ErrorTrend()
    for i in range(days):
        day = START + timedelta(days=i)
        score = lambda b: ForecastScore(1.0, b, 0.0, 0.0, 0.0, 1.0, 10)  # noqa: E731
        trend.record("load", LOAD_CHAMPION_ID, day, score(load_bias))
        trend.record("pv", PV_CORRECTION_ID, day, score(pv_bias))
    evidence = {(START + timedelta(days=i)).isoformat(): regret for i in range(days)}
    return SimpleNamespace(
        forecast_error_trend=trend,
        runtime_store=FakeStore(),
        evidence_store=FakeEvidence(evidence),
    )


def _roll(coord, days=12, quantities=("load", "pv")):
    for i in range(days):
        learned._advance_bias(coord, START + timedelta(days=i + 1), quantities)


def _series(value=2.0):
    return ForecastSeries(T0, T0, 15, (value,), (value,), (value,))


def test_forecast_dominated_days_move_each_quantity_by_its_own_sign():
    coord = _coord(_regret(0.1, 1.0, 0.1))
    _roll(coord)
    state = coord.bias_correction
    assert state.items["load"].factor < 1.0 < state.items["pv"].factor
    assert coord.runtime_store.sections["bias_correction"] == state.to_dict()


def test_execution_or_model_dominated_days_move_neither_quantity():
    for regret in (_regret(1.0, 0.2, 0.1), _regret(0.1, 0.2, 1.0)):
        coord = _coord(regret)
        _roll(coord)
        assert coord.bias_correction.items["load"].factor == 1.0
        assert coord.bias_correction.items["pv"].factor == 1.0
        assert coord.bias_correction.items["load"].evidence_days == 0


def test_a_day_without_a_regret_record_moves_nothing():
    coord = _coord(_regret(0.1, 1.0, 0.1))
    coord.evidence_store = FakeEvidence({})
    _roll(coord)
    assert coord.bias_correction.items["load"].factor == 1.0


def test_state_is_restored_through_learned_after_a_restart():
    coord = _coord(_regret(0.1, 1.0, 0.1))
    _roll(coord)
    saved = coord.runtime_store.sections
    fresh = SimpleNamespace(runtime_store=FakeStore())
    fresh.runtime_store.sections = dict(saved)
    restored = learned.restore_bias_correction(fresh)
    assert restored.items == coord.bias_correction.items
    assert learned.restore_bias_correction(fresh) is restored
    assert isinstance(
        learned.restore_bias_correction(SimpleNamespace()), BiasCorrectionState
    )


def _view():
    return SimpleNamespace(today=date(2026, 3, 13))


def _factor_coord(load=None, pv=None):
    state = BiasCorrectionState()
    for q, f in (("load", load), ("pv", pv)):
        if f is not None:
            state.items[q] = state.items[q].__class__(
                factor=f, evidence_days=9, evidence_day="2026-03-12"
            )
    return SimpleNamespace(bias_correction=state)


def test_each_apply_site_uses_only_its_own_factor(monkeypatch):
    base = _series()
    monkeypatch.setattr(
        ems_runner,
        "_load_series_unscaled",
        lambda *a: (base, ems_runner.LOAD_SOURCE_LEARNED),
    )
    monkeypatch.setattr(
        ems_runner,
        "_pv_series_unscaled",
        lambda *a: (base, ems_runner.PV_SOURCE_CORRECTED),
    )
    load_only = _factor_coord(load=0.9)
    assert ems_runner._load_series(load_only, T0, _view(), None)[0].p50 == (1.8,)
    assert ems_runner._pv_series(load_only, T0, _view(), None)[0] is base
    pv_only = _factor_coord(pv=1.1)
    assert ems_runner._pv_series(pv_only, T0, _view(), None)[0].p50 == (2.2,)
    assert ems_runner._load_series(pv_only, T0, _view(), None)[0] is base


def test_source_other_than_learned_and_expired_factor_stay_unscaled(monkeypatch):
    base = _series()
    monkeypatch.setattr(
        ems_runner,
        "_load_series_unscaled",
        lambda *a: (base, ems_runner.LOAD_SOURCE_WEATHER),
    )
    coord = _factor_coord(load=0.9)
    assert ems_runner._load_series(coord, T0, _view(), None)[0] is base
    monkeypatch.setattr(
        ems_runner,
        "_load_series_unscaled",
        lambda *a: (base, ems_runner.LOAD_SOURCE_LEARNED),
    )
    late = SimpleNamespace(today=date(2026, 4, 30))  # past the expiry
    assert ems_runner._load_series(coord, T0, late, None)[0] is base
    assert coord.bias_correction.diagnostics(late.today)["load"]["source"] == (
        "insufficient_evidence"
    )
    assert coord.bias_correction.diagnostics(date(2026, 3, 13))["load"] == {
        "applied_factor": 0.9,
        "source": "bias_correction",
        "reason": "",
        "stored_factor": 0.9,
        "evidence_days": 9,
        "evidence_day": "2026-03-12",
    }
