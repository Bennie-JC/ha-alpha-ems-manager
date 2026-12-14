"""Power-profile scoring on generated, seeded profiles (no owner data)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from custom_components.alpha_ems_manager.ems.discovery.classify.power_profile import (
    PowerSample,
    Shape,
    extract_features,
    score_power_profile,
)

T0 = datetime(2026, 1, 1)
STEP = 300  # seconds
DAYS = 3


def _series(fn, seed=1, days=DAYS):
    rng = random.Random(seed)
    n = days * 86400 // STEP
    return [
        PowerSample(T0 + timedelta(seconds=i * STEP), fn(i * STEP, rng))
        for i in range(n)
    ]


def _wash(t, rng):
    # One 2 h programme per day at 08:00 with a varying level.
    s = t % 86400
    if 8 * 3600 <= s < 10 * 3600:
        k = (s - 8 * 3600) // STEP
        return (2000.0 if k % 6 < 3 else 300.0) + rng.uniform(-20, 20)
    return 2 + rng.uniform(0, 1)


def _charge(t, rng):
    s = t % 86400
    if s >= 22 * 3600 or s < 4 * 3600:
        return 7000.0 + rng.uniform(-30, 30)
    return 1.0


def _thermostat(t, rng):
    return (150.0 if (t // 600) % 3 == 0 else 0.0) + rng.uniform(0, 2)


def _standby(t, rng):
    return 3.0 + rng.uniform(0, 0.5)


def test_wash_programme():
    sig = score_power_profile(_series(_wash))
    assert sig is not None and sig.matched is Shape.CYCLIC_PROGRAMME


def test_long_constant_charge():
    sig = score_power_profile(_series(_charge))
    assert sig is not None and sig.matched is Shape.LONG_CONSTANT_CHARGE


def test_thermostat_duty_cycle():
    sig = score_power_profile(_series(_thermostat))
    assert sig is not None and sig.matched is Shape.THERMOSTAT_DUTY_CYCLE


def test_always_on_standby():
    sig = score_power_profile(_series(_standby))
    assert sig is not None and sig.matched is Shape.ALWAYS_ON_STANDBY


def test_short_history_returns_no_signal():
    assert score_power_profile(_series(_wash, days=0)) is None
    # Enough samples but under 24 h span.
    s = [PowerSample(T0 + timedelta(seconds=i * 60), 5.0) for i in range(100)]
    assert score_power_profile(s) is None
    assert score_power_profile([]) is None


def test_mostly_gaps_returns_no_signal():
    s = [
        PowerSample(x.timestamp, x.watts if i % 20 == 0 else None)
        for i, x in enumerate(_series(_wash))
    ]
    assert score_power_profile(s) is None


def test_gaps_are_not_zero():
    base = _series(_charge)
    gapped = [
        PowerSample(s.timestamp, None if i % 7 == 0 else s.watts)
        for i, s in enumerate(base)
    ]
    zeroed = [
        PowerSample(s.timestamp, 0.0 if i % 7 == 0 else s.watts)
        for i, s in enumerate(base)
    ]
    fg = extract_features(gapped)
    fz = extract_features(zeroed)
    assert fg is not None and fz is not None
    # Gaps cannot pull the stand-by level or duty cycle the way zeros do.
    assert fg.standby_w >= 1.0
    assert fz.standby_w == 0.0
    sig = score_power_profile(gapped)
    assert sig is not None and sig.matched is Shape.LONG_CONSTANT_CHARGE


def test_scores_bounded_and_deterministic():
    for fn in (_wash, _charge, _thermostat, _standby):
        a = score_power_profile(_series(fn))
        b = score_power_profile(list(reversed(_series(fn))))
        assert a == b
        assert a is not None
        assert set(a.scores) == set(Shape)
        assert all(0.0 <= v <= 1.0 for v in a.scores.values())
