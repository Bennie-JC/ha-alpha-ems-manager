"""Evidence gates, row history and serialisation of SignatureModel."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.forecast.signature import (
    MAX_ROWS,
    SignatureModel,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.types import (
    ForecastSeries,
    History,
    assert_causal,
)

D0 = date(2026, 1, 1)


def _day(i: int) -> date:
    return D0 + timedelta(days=i)


def _energy(t: float) -> float:
    return 10.0 + 1.5 * max(15.0 - t, 0.0) + 2.0 * max(t - 22.0, 0.0)


def _model(temps: list[float]) -> SignatureModel:
    m = SignatureModel()
    for i, t in enumerate(temps):
        m.update(_day(i), t, _energy(t))
    return m


def _cold(n: int = 30) -> list[float]:
    return [2.0 + (i % 10) for i in range(n)]  # 2..11, spread 9


def test_under_21_days_default() -> None:
    assert SignatureModel().predict(5.0) == 0.0
    temps = _cold(20)
    m = _model(temps)
    assert m.status == "default"
    expected = sum(_energy(t) for t in temps) / 20
    assert m.predict(-10.0) == pytest.approx(expected)


def test_learned_when_gates_pass() -> None:
    m = _model(_cold())
    assert m.status == "learned"
    assert m.predict(5.0) == pytest.approx(_energy(5.0), rel=0.05)
    assert m.predict(0.0) > m.predict(10.0)


def test_small_spread_is_partial_and_zeroes_slopes() -> None:
    m = _model([5.0 + (i % 3) for i in range(30)])  # spread 2, cold side
    assert m.status == "partial"
    assert m.predict(-20.0) == m.predict(40.0)


def test_no_side_evidence_is_partial() -> None:
    m = _model([14.0 + (i % 9) for i in range(30)])  # 14..22, spread 8
    assert m.status == "partial"
    assert m.predict(0.0) == m.predict(30.0)


def test_one_side_evidence_only() -> None:
    heat = _model(_cold())
    assert heat.status == "learned"
    assert heat.predict(30.0) == heat.predict(22.0)  # c zeroed
    assert heat.predict(5.0) > heat.predict(15.0)  # b active
    cool = _model([20.0 + (i % 10) for i in range(30)])  # 20..29
    assert cool.status == "learned"
    assert cool.predict(0.0) == cool.predict(15.0)  # b zeroed
    assert cool.predict(29.0) > cool.predict(22.0)  # c active


def test_update_ignores_unclean_rows() -> None:
    m = _model(_cold())
    before = (m.status, m.predict(5.0), m.rows)
    for t, e in [
        (None, 1.0),
        (1.0, None),
        (math.nan, 1.0),
        (1.0, math.inf),
        (math.inf, 1.0),
        (1.0, -1.0),
    ]:
        m.update(_day(99), t, e)
    assert (m.status, m.predict(5.0), m.rows) == before


def test_row_cap_120_and_same_day_replaces() -> None:
    m = SignatureModel()
    for i in range(130):
        m.update(_day(i), 5.0, 1.0)
    assert len(m.rows) == MAX_ROWS
    assert m.rows[0][0] == _day(10)
    m.update(_day(129), 7.0, 3.0)
    assert len(m.rows) == MAX_ROWS
    assert m.rows[-1] == (_day(129), 7.0, 3.0)


class _SignatureForecaster:
    def __init__(self, temps, t_heat: float = 15.0, t_cool: float = 22.0) -> None:
        self._temps = dict(temps)
        self._t_heat = t_heat
        self._t_cool = t_cool

    def forecast(self, history: History, issued_at: datetime, horizon_steps: int):
        daily: dict[date, float] = defaultdict(float)
        for ts, kwh in history:
            if ts < issued_at and ts.date() < issued_at.date():
                daily[ts.date()] += kwh
        model = SignatureModel(self._t_heat, self._t_cool)
        fed = []
        for day in sorted(daily):
            if day in self._temps:
                model.update(day, self._temps[day], daily[day])
                fed.append(self._temps[day])
        fallback = sum(fed) / len(fed) if fed else self._t_heat
        values = []
        for i in range(horizon_steps):
            target = issued_at + timedelta(minutes=15 * i)
            temp = self._temps.get(target.date(), fallback)
            values.append(model.predict(temp) / 96)
        out = tuple(values)
        return ForecastSeries(issued_at, issued_at, 15, out, out, out)


def _fixture(days: int = 45):
    temps = {_day(i): 2.0 + (i % 10) for i in range(days + 3)}
    start = datetime(2026, 1, 1, tzinfo=UTC)
    history = [
        (start + timedelta(days=i, minutes=15 * q), _energy(temps[_day(i)]) / 96)
        for i in range(days)
        for q in range(96)
    ]
    return temps, history, start + timedelta(days=days, hours=3)


def test_signature_causal() -> None:
    temps, history, issued = _fixture()
    assert_causal(_SignatureForecaster(temps), history, issued, 8)


def test_signature_forecaster_series_shape() -> None:
    temps, history, issued = _fixture()
    series = _SignatureForecaster(temps).forecast(history, issued, 12)
    assert series.issued_at == issued
    assert series.start == issued
    assert series.step_minutes == 15
    assert len(series.p50) == 12
    model = SignatureModel()
    for i in range(45):
        model.update(_day(i), temps[_day(i)], _energy(temps[_day(i)]))
    expected = model.predict(temps[issued.date()]) / 96
    assert series.p50[0] == pytest.approx(expected)
    assert series.p10 == series.p50 == series.p90


def test_signature_roundtrip_keeps_unknown_keys() -> None:
    m = _model(_cold())
    m.extra = {"future": {"x": [1, 2]}}
    raw = m.to_dict()
    assert raw["future"] == {"x": [1, 2]}
    back = SignatureModel.from_dict(raw)
    assert back.status == m.status
    for t in (-5.0, 5.0, 15.0, 30.0):
        assert back.predict(t) == pytest.approx(m.predict(t), abs=1e-4)
    assert back.to_dict()["future"] == {"x": [1, 2]}
    raw["version"] = 1
    raw2 = dict(raw, rows=raw["rows"], t_heat=15.0, version=1)
    assert SignatureModel.from_dict(raw2).extra["future"] == {"x": [1, 2]}


def _walk(x) -> None:
    if isinstance(x, dict):
        for v in x.values():
            _walk(v)
    elif isinstance(x, list):
        for v in x:
            _walk(v)
    elif isinstance(x, float):
        assert math.isfinite(x)
        assert round(x, 6) == x


def test_to_dict_finite_and_rounded() -> None:
    m = SignatureModel()
    for i in range(130):
        m.update(_day(i), 1 / 3 + i * 0.1234567891, 2 / 3 + i)
    raw = m.to_dict()
    assert len(raw["rows"]) == 120
    _walk(raw)


def test_signature_in_learned_state() -> None:
    m = _model(_cold())
    state = LearnedState(thermal=m.to_dict())
    back = LearnedState.from_dict(state.to_dict())
    again = SignatureModel.from_dict(back.thermal)
    assert again.status == m.status
    assert again.predict(5.0) == pytest.approx(m.predict(5.0), abs=1e-4)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "x",
        [],
        {},
        {"version": "1", "rows": []},
        {"version": 1, "rows": "no"},
        {"version": 1, "rows": [["not-a-date", 1.0, 1.0]]},
        {"version": 1, "rows": [[1, 2]]},
        {"version": 1, "t_heat": "hot", "rows": []},
    ],
)
def test_signature_corrupt_state(raw) -> None:
    m = SignatureModel.from_dict(raw)
    assert m.status == "default"
    assert m.rows == []


def test_from_dict_skips_unclean_rows() -> None:
    raw = {"version": 1, "rows": [["2026-01-01", None, 1.0], ["2026-01-02", 3, 4]]}
    assert len(SignatureModel.from_dict(raw).rows) == 1
