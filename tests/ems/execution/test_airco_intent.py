"""Airco intent: mode, offset, gating and dwell (invented values only)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.execution import airco
from custom_components.alpha_ems_manager.ems.execution.airco import (
    AircoIntent,
    airco_intent,
    target_setpoint_c,
)

T0 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
ALLOWED = {"heat_allowed": True, "cool_allowed": True}


def _go(heat, cool, previous=None, now=T0, **kw):
    return airco_intent(heat, cool, previous, now=now, **{**ALLOWED, **kw})


def test_heating_offset():
    i = _go(1.2, 0.0)
    assert (i.mode, i.offset_c, i.since) == ("heat", 1.0, T0)


def test_cooling_offset():
    i = _go(0.0, 0.6)
    assert (i.mode, i.offset_c) == ("cool", -0.5)


@pytest.mark.parametrize(("heat", "cool"), [(0.0, 0.0), (0.05, 0.09)])
def test_off(heat, cool):
    i = _go(heat, cool)
    assert (i.mode, i.offset_c) == ("off", 0.0)


def test_offset_is_clamped():
    assert _go(5.0, 0.0).offset_c == 2.0
    assert _go(0.0, 5.0).offset_c == -2.0


def test_never_heat_and_cool_together():
    i = _go(1.0, 1.0)
    assert (i.mode, i.offset_c) == ("off", 0.0)


@pytest.mark.parametrize(
    ("heat", "cool", "gate"),
    [(1.2, 0.0, "heat_allowed"), (0.0, 1.2, "cool_allowed")],
)
def test_gated_mode_is_refused(heat, cool, gate):
    i = _go(heat, cool, **{gate: False})
    assert (i.mode, i.offset_c) == ("off", 0.0)


def test_gated_mode_leaves_other_mode_alone():
    assert _go(1.2, 1.2, heat_allowed=False).mode == "cool"


def test_rounding_to_half_degrees():
    assert _go(0.9, 0.0).offset_c == 1.0
    assert _go(0.84, 0.0).offset_c == 0.5


def test_dwell_holds_mode_changes():
    prev = AircoIntent("heat", 1.0, T0)
    held = _go(0.0, 0.0, prev, now=T0 + timedelta(minutes=10))
    assert held is prev
    made = _go(0.0, 0.0, prev, now=T0 + timedelta(minutes=15))
    assert (made.mode, made.since) == ("off", T0 + timedelta(minutes=15))


def test_offset_change_in_same_mode_is_not_held():
    prev = AircoIntent("heat", 1.0, T0)
    i = _go(2.4, 0.0, prev, now=T0 + timedelta(minutes=5))
    assert (i.mode, i.offset_c, i.since) == ("heat", 2.0, T0)


def test_unchanged_returns_previous():
    prev = AircoIntent("heat", 1.0, T0)
    assert _go(1.2, 0.0, prev, now=T0 + timedelta(minutes=30)) is prev


def test_target_setpoint_and_base_validation():
    assert target_setpoint_c(21.0, AircoIntent("heat", 1.0, T0)) == 22.0
    assert target_setpoint_c(21.0, AircoIntent("cool", -0.5, T0)) == 20.5
    for bad in (9.9, 35.1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError, match=r"must|base_c"):
            target_setpoint_c(bad, AircoIntent("off", 0.0, T0))


@pytest.mark.parametrize("bad", [-0.1, float("nan"), float("inf"), True])
def test_invalid_power_is_rejected(bad):
    with pytest.raises(ValueError, match=r"must|base_c"):
        _go(bad, 0.0)
    with pytest.raises(ValueError, match=r"must|base_c"):
        _go(0.0, bad)


def test_module_is_pure():
    tree = ast.parse(Path(airco.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all("homeassistant" not in a.name for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert "homeassistant" not in (node.module or "")
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            assert "service" not in name.lower() and name != "async_call"
