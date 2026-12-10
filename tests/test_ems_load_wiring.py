"""The shadow runner's LP load series: learned with a legacy fallback."""

from __future__ import annotations

import asyncio
import math
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.forecast.load import (
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_history import FixedSeriesForecaster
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
