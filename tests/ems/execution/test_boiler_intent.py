"""Boiler intent: setpoint pair, hysteresis and dwell (invented values only)."""

from __future__ import annotations

import ast
import math
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.execution import boiler
from custom_components.alpha_ems_manager.ems.execution.boiler import (
    BoilerIntent,
    boiler_intent,
)

T0 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
PAIR = {"low_c": 44.0, "high_c": 52.0}


def _kw(kwh: float) -> float:
    return kwh * 4.0


def _run(kws, **extra):
    prev = None
    out = []
    for i, kw in enumerate(kws):
        prev = boiler_intent(
            kw, prev, now=T0 + timedelta(minutes=15 * i), **PAIR, **extra
        )
        out.append(prev)
    return out


def test_hysteresis_band():
    off = boiler_intent(_kw(0.09), None, now=T0, **PAIR)
    assert not off.boost
    assert boiler_intent(_kw(0.10), None, now=T0, **PAIR).boost
    on = BoilerIntent(True, 52.0, T0)
    later = T0 + timedelta(hours=2)
    assert boiler_intent(_kw(0.06), on, now=later, **PAIR).boost
    assert not boiler_intent(_kw(0.04), on, now=later, **PAIR).boost


def test_first_call_has_no_dwell():
    got = boiler_intent(0.5, None, now=T0, **PAIR)
    assert got == BoilerIntent(True, 52.0, T0)


def test_dwell_sequence():
    r = _run([0.5, 0, 0, 0.5, 0.5])
    assert [i.boost for i in r] == [True, True, False, False, True]
    assert r[2].since == T0 + timedelta(minutes=30)
    assert r[4].since == T0 + timedelta(minutes=60)


def test_single_step_boost_does_not_flip_flop():
    r = _run([0, 0.5, 0, 0, 0])
    changes = sum(1 for a, b in pairwise(r) if a != b)
    assert changes <= 1


def test_steps_one_to_three_of_a_boost_block():
    r = _run([0.5, 0.5, 0.5, 0.5, 0.5, 0, 0, 0])
    assert all(i.setpoint_c == 52.0 for i in r[:5])
    assert r[0].since == T0 and r[4].since == T0
    assert r[7].setpoint_c == 44.0 and not r[7].boost


@pytest.mark.parametrize("kw", [i * 0.1 for i in range(31)])
def test_setpoint_is_always_one_of_the_pair(kw):
    got = boiler_intent(kw, None, now=T0, **PAIR)
    assert got.setpoint_c in (44.0, 52.0)
    assert got.setpoint_c == (52.0 if got.boost else 44.0)


@pytest.mark.parametrize(
    ("low", "high"),
    [
        (44.0, 44.0),
        (52.0, 44.0),
        (30.0, 52.0),
        (44.0, 65.0),
        (math.nan, 52.0),
        (44.0, math.inf),
        (True, 52.0),
        (44.0, True),
    ],
)
def test_invalid_pair_is_rejected(low, high):
    with pytest.raises(ValueError, match="must"):
        boiler_intent(0.5, None, now=T0, low_c=low, high_c=high)


@pytest.mark.parametrize("kw", [-0.1, math.nan, math.inf, True])
def test_invalid_power_is_rejected(kw):
    with pytest.raises(ValueError, match="must"):
        boiler_intent(kw, None, now=T0, **PAIR)


def test_module_is_pure():
    tree = ast.parse(Path(boiler.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all("homeassistant" not in a.name for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert "homeassistant" not in (node.module or "")
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            assert "service" not in name.lower() and name != "async_call"


def test_range_constants():
    assert const.BOILER_SETPOINT_MIN_C == 35.0
    assert const.BOILER_SETPOINT_MAX_C == 60.0
    assert const.BOILER_SETPOINT_MIN_C <= const.BOILER_SETPOINT_MAX_C
