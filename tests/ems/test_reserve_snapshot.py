"""ReserveSnapshot: layers, ordering, unknown inputs and the rounding boundary."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.alphaess_device import device_cutoff_percent
from custom_components.alpha_ems_manager.ems.reserve_model import (
    EmergencyState,
    build_reserve_snapshot,
    rounded_cutoff_percent,
)

PKG = Path(__file__).parents[2] / "custom_components" / "alpha_ems_manager"
MODEL = PKG / "ems" / "reserve_model"
STATES = list(EmergencyState)


LEVELS = [30.0, 40.0, 60.0, 80.0, 100.0]
ON_STATES = [EmergencyState.ON_NOT_RAISED, EmergencyState.ON_RAISED]


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("manual", [0.0, 2.0, 4.0, 10.2, 55.5, 100.0, 150.0])
def test_off_floor_is_manual_min_never_below_protection(state, manual):
    s = build_reserve_snapshot(
        manual_min_percent=manual,
        emergency_state=state,
        level_target_percent=30.0,
    )
    if state is EmergencyState.OFF:
        assert s.active_floor_percent == max(4.0, min(100.0, manual))
        assert s.economic.reason == "manual_min"
    else:
        assert s.active_floor_percent == 30.0
    assert s.active_floor_percent >= 4.0
    assert s.rounded_write_floor_percent == rounded_cutoff_percent(
        s.active_floor_percent
    )


@pytest.mark.parametrize("state", ON_STATES)
@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("manual", [None, 4.0, 50.0, 95.0])
def test_on_floor_is_the_level_target_and_ignores_manual_min(state, level, manual):
    s = build_reserve_snapshot(
        manual_min_percent=manual,
        emergency_state=state,
        level_target_percent=level,
    )
    assert s.active_floor_percent == level
    assert s.economic.reason == "emergency_level"


@pytest.mark.parametrize("state", ON_STATES)
def test_level_target_is_capped_at_100(state):
    s = build_reserve_snapshot(
        manual_min_percent=10.0, emergency_state=state, level_target_percent=140.0
    )
    assert s.active_floor_percent == 100.0


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("manual", [10.0, 90.0])
def test_outage_gives_the_protection_floor_and_grid_back_restores(state, manual):
    kw = {
        "manual_min_percent": manual,
        "emergency_state": state,
        "level_target_percent": 60.0,
    }
    out = build_reserve_snapshot(outage_confirmed=True, **kw)
    back = build_reserve_snapshot(outage_confirmed=False, **kw)
    assert out.active_floor_percent == 4.0
    assert out.rounded_write_floor_percent == 5
    assert out.outage.active and out.outage.floor_percent == 4.0
    assert out.outage.reason == "outage_release"
    expected = manual if state is EmergencyState.OFF else 60.0
    assert back.active_floor_percent == expected
    assert not back.outage.active


@pytest.mark.parametrize("bad", [None, math.nan, math.inf])
@pytest.mark.parametrize("state", STATES)
def test_unknown_input_gives_none_with_reason_not_zero(bad, state):
    s = build_reserve_snapshot(
        manual_min_percent=bad, emergency_state=state, level_target_percent=bad
    )
    assert s.economic.floor_percent is None
    assert s.active_floor_percent is None
    assert s.rounded_write_floor_percent is None
    assert s.usable_ac_kwh is None
    assert s.reason and s.economic.reason


def test_unknown_input_still_releases_to_protection_in_an_outage():
    s = build_reserve_snapshot(
        manual_min_percent=None,
        emergency_state=EmergencyState.ON_RAISED,
        outage_confirmed=True,
    )
    assert s.active_floor_percent == 4.0
    assert s.reason == "emergency level target unknown"


def test_usable_energy_unknown_is_none_not_zero():
    s = build_reserve_snapshot(manual_min_percent=10.0, soc_percent=50.0)
    assert s.usable_ac_kwh is None
    assert s.reason


def test_usable_energy_value_and_floor_at_zero():
    kw = {
        "capacity_kwh": 10.0,
        "discharge_efficiency": 0.9,
        "manual_min_percent": 9.0,
    }
    s = build_reserve_snapshot(soc_percent=60.0, **kw)
    assert s.usable_ac_kwh == pytest.approx(50 / 100 * 10 * 0.9)
    s = build_reserve_snapshot(soc_percent=5.0, **kw)
    assert s.usable_ac_kwh == 0.0


def test_usable_energy_monotonic_and_bounded_by_capacity():
    prev = -1.0
    for soc in range(0, 101, 5):
        s = build_reserve_snapshot(
            manual_min_percent=10.0,
            soc_percent=float(soc),
            capacity_kwh=10.0,
            discharge_efficiency=1.0,
        )
        assert prev <= s.usable_ac_kwh <= 10.0
        prev = s.usable_ac_kwh


def test_floor_is_monotonic_in_physical_floor():
    prev = -1
    for f in range(0, 101):
        w = build_reserve_snapshot(
            manual_min_percent=float(f)
        ).rounded_write_floor_percent
        assert prev <= w <= 100
        prev = w


@pytest.mark.parametrize("x", [0, 3.2, 4, 10, 10.0001, 99, 99.5, 100, 120])
def test_rounding_is_idempotent_in_range_and_matches_device(x):
    r = rounded_cutoff_percent(x)
    assert 4 <= r <= 100
    assert device_cutoff_percent(x) == r
    assert r >= min(100, math.ceil(x) + 1) or r == 4


def test_rounding_nonfinite_is_maximum():
    assert rounded_cutoff_percent(math.nan) == 100


def _is_ceil_call(node):
    return isinstance(node, ast.Call) and (
        (isinstance(node.func, ast.Attribute) and node.func.attr == "ceil")
        or (isinstance(node.func, ast.Name) and node.func.id == "ceil")
    )


def _has_ceil_plus_one(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            sides = (node.left, node.right)
            if (
                any(_is_ceil_call(s) for s in sides)
                and any(isinstance(s, ast.Constant) and s.value == 1 for s in sides)
                and any(w in ast.unparse(node).lower() for w in ("floor", "cutoff"))
            ):
                yield node


def test_ceil_plus_one_lives_only_in_reserve_model():
    offenders = []
    for path in PKG.rglob("*.py"):
        if MODEL in path.parents:
            continue
        for node in _has_ceil_plus_one(ast.parse(path.read_text())):
            offenders.append(f"{path.relative_to(PKG)}:{node.lineno}")
    assert not offenders, offenders
    assert list(_has_ceil_plus_one(ast.parse((MODEL / "rounding.py").read_text())))


def test_only_the_floor_consumers_import_the_rounding_outside_the_model():
    """The +1 rounding lives in the model; these modules call it, never copy it.

    ``battery.py`` (usable energy) and ``safety.py`` (the export check) use the
    same function as the device write so that one floor gives one cutoff (#1906).
    The test above keeps the arithmetic itself in ``rounding.py`` only.
    """
    users = []
    for path in PKG.rglob("*.py"):
        if MODEL in path.parents:
            continue
        if "rounded_cutoff_percent" in path.read_text():
            users.append(path.name)
    # The planning floor (ems_bridge, emergency-reserve runtime) rounds with the
    # same helper, so the LP floor is the floor the writer can enforce.
    assert sorted(users) == [
        "alphaess_device.py",
        "battery.py",
        "ems_bridge.py",
        "runtime.py",
        "safety.py",
    ]


def test_model_has_no_homeassistant_import_and_no_io():
    banned_calls = {"open", "print"}
    for path in MODEL.glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("homeassistant") for a in node.names)
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("homeassistant")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in banned_calls
