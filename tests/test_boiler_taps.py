"""Tap detection from the boiler temperature series (synthetic data only)."""

from __future__ import annotations

import ast
import random
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.const import BOILER_AMBIENT_C
from custom_components.alpha_ems_manager.ems.forecast import boiler_taps
from custom_components.alpha_ems_manager.ems.forecast.boiler_taps import (
    TapSample,
    detect_taps,
)

LOSS = 0.002
STEP = 300.0


def _series(n, taps=None, *, t0=55.0, heating=(), noise=0.0, seed=1, legio=()):
    """Cooling series, 5-min samples; ``taps`` maps index -> drop in K."""
    rng = random.Random(seed)
    taps = taps or {}
    t = t0
    out = []
    for i in range(n):
        t = BOILER_AMBIENT_C + (t - BOILER_AMBIENT_C) * (1 - LOSS) ** (STEP / 900)
        t -= taps.get(i, 0.0)
        out.append(
            TapSample(
                i * STEP,
                t + rng.uniform(-noise, noise),
                2.0 if i in heating else 0.0,
                i in legio,
            )
        )
    return out


def test_known_taps_found():
    ev = detect_taps(_series(60, {10: 4.0, 11: 2.0, 40: 3.0}), LOSS, volume_l=200)
    assert len(ev) == 2
    assert ev[0].drop_k == pytest.approx(6.0, abs=0.1)
    assert ev[0].start == pytest.approx(9 * STEP)
    assert ev[0].kwh_th == pytest.approx(200 * 4.186 / 3600 * 6.0, rel=0.02)
    assert ev[1].drop_k == pytest.approx(3.0, abs=0.1)


def test_standing_loss_alone_yields_nothing():
    assert detect_taps(_series(200), LOSS) == []


def test_noise_below_threshold_yields_nothing():
    assert detect_taps(_series(300, noise=0.2), LOSS) == []


def test_small_drop_below_min_is_ignored():
    assert detect_taps(_series(30, {10: 0.7}), LOSS) == []


def test_heating_period_is_ignored():
    s = _series(40, {10: 5.0}, heating={10})
    assert detect_taps(s, LOSS) == []


def test_legionella_run_is_ignored():
    s = _series(40, {10: 5.0}, legio={9, 10, 11})
    assert detect_taps(s, LOSS) == []


def test_gap_breaks_comparison():
    s = _series(30, {10: 5.0})
    s = [x for x in s if x.ts / STEP != 10]  # 2 samples missing around the drop
    s = [TapSample(x.ts, x.temp_c) for x in s]
    assert detect_taps(s, LOSS, max_gap_s=400.0) == []


def test_single_false_reading_is_rejected():
    s = _series(40)
    s[20] = TapSample(s[20].ts, 5.0)
    assert detect_taps(s, LOSS) == []


def test_unknown_loss_uses_default_and_bad_samples_skipped():
    s = _series(40, {10: 4.0})
    s.insert(5, TapSample(float("nan"), 50.0))
    s.insert(6, TapSample(5.5 * STEP, None))
    assert len(detect_taps(s, None)) == 1


def test_module_is_pure():
    tree = ast.parse(Path(boiler_taps.__file__).read_text())
    mods = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            mods.append(("." * n.level) + (n.module or ""))
    assert not [m for m in mods if "homeassistant" in m or "storage" in m]
