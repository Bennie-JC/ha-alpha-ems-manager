"""Tests for the temperature/COP model."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    CopParams,
    ThermalModel,
    cop_cooling,
    cop_heating,
)

START = datetime(2025, 1, 1, tzinfo=UTC)
DAYS = 60
N = DAYS * 96


def _truth(q: int) -> tuple[float, float, float]:
    return 0.1 + 0.001 * q, 0.2 + 0.002 * q, 0.4 + 0.002 * q


def _fixture(seed: int = 0):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(N):
        ts = START + timedelta(minutes=15 * i)
        temp = 15 - 15 * np.cos(2 * np.pi * i / N * 5)  # 0..30, five cycles
        a, b, c = _truth(i % 96)
        load = a + b * max(0, 18 - temp) + c * max(0, temp - 24)
        out.append((ts, float(temp), float(load + rng.normal(0, 0.05))))
    return out


def test_recovers_coefficients_per_group():
    samples = _fixture()
    model = ThermalModel().fit(samples, START + timedelta(days=DAYS), UTC)
    for q in range(96):
        _, b, c, _, _ = model._groups[q]
        _, tb, tc = _truth(q)
        assert b == pytest.approx(tb, rel=0.05)
        assert c == pytest.approx(tc, rel=0.05)


def test_cop_monotone_clipped_and_sign_checked():
    temps = np.linspace(-30, 50, 161)
    heat = [cop_heating(t, CopParams(2.5, 0.08)) for t in temps]
    cool = [cop_cooling(t, CopParams(6.0, -0.08)) for t in temps]
    assert all(x <= y for x, y in itertools.pairwise(heat))
    assert all(x >= y for x, y in itertools.pairwise(cool))
    assert all(1.5 <= v <= 6.0 for v in heat + cool)
    with pytest.raises(ValueError, match="c1 >= 0"):
        cop_heating(5.0, CopParams(2.5, -0.01))
    with pytest.raises(ValueError, match="c1 <= 0"):
        cop_cooling(5.0, CopParams(6.0, 0.01))


def _temps(n: int = 200):
    return [
        (START + timedelta(days=DAYS, minutes=15 * i), 10.0 + i % 25) for i in range(n)
    ]


def test_causality():
    samples = _fixture()
    as_of = START + timedelta(days=40)
    base = ThermalModel().fit(samples, as_of, UTC).predict(_temps(), UTC)
    changed = [(t, T, v + 100.0) if t >= as_of else (t, T, v) for t, T, v in samples]
    assert ThermalModel().fit(changed, as_of, UTC).predict(_temps(), UTC) == base


def test_predict_length_and_ordering():
    model = ThermalModel().fit(_fixture(), START + timedelta(days=DAYS), UTC)
    temps = _temps(333)
    s = model.predict(temps, UTC)
    assert len(s.p10) == len(s.p50) == len(s.p90) == len(temps)
    assert s.start == temps[0][0]
    assert all(a <= b <= c for a, b, c in zip(s.p10, s.p50, s.p90, strict=True))
    assert any(a < c for a, c in zip(s.p10, s.p90, strict=True))


def test_state_roundtrip():
    model = ThermalModel(17.0, 25.0).fit(_fixture(), START + timedelta(days=DAYS), UTC)
    again = ThermalModel.from_state(model.to_state())
    assert again.predict(_temps(), UTC) == model.predict(_temps(), UTC)


def test_small_group_falls_back_to_mean_and_dst_wall_clock():
    tz = ZoneInfo("Europe/Amsterdam")
    # 5 samples at 12:00 local on different days -> mean fallback.
    samples = [
        (datetime(2025, 3, d, 12, 0, tzinfo=tz), 10.0 + d, float(d))
        for d in range(1, 6)
    ]
    model = ThermalModel().fit(samples, datetime(2025, 4, 1, tzinfo=tz), tz)
    # Same wall-clock time after the DST switch maps to the same group.
    s = model.predict([(datetime(2025, 4, 1, 12, 0, tzinfo=tz), -5.0)], tz)
    assert s.p50[0] == pytest.approx(3.0)


def test_errors():
    with pytest.raises(ValueError, match="not fitted"):
        ThermalModel().predict(_temps(), UTC)
    with pytest.raises(ValueError, match="no samples"):
        ThermalModel().fit([], START, UTC)
