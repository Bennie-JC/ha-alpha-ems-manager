"""Shadow surplus routing (#3940): boiler first, 1-phase car second, memory only."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
from custom_components.alpha_ems_manager.ems.insight import surplus_routing as sr
from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
    shadow_joint_block,
)

from ...test_ems_ev_bridge import _run
from ...test_ev_shadow_joint import ON, _coord

KW = {"step_h": 0.25, "ev_min_current_a": 6.0, "ev_max_kw": 3.68}


def test_ac1_boiler_first_then_one_phase_car():
    out = sr.route_surplus([1.0], [0.4], car_connected=True, ev_phases=1, **KW)
    assert out.boiler_kwh == pytest.approx(0.4)
    assert out.car_kwh == pytest.approx(0.6)  # 2.4 kW >= 1.38 kW
    assert out.export_after_kwh == pytest.approx(0.0)
    assert out.routed_kwh == pytest.approx(1.0)


def test_ac1_remaining_export_is_reported_and_car_below_minimum_gets_nothing():
    # 0.4 left after the boiler is 1.6 kW; car cap 3.68 kW = 0.92 kWh per quarter
    out = sr.route_surplus([2.0], [0.4], car_connected=True, ev_phases=1, **KW)
    assert out.car_kwh == pytest.approx(0.92)
    assert out.export_after_kwh == pytest.approx(2.0 - 0.4 - 0.92)
    # 0.3 kWh = 1.2 kW < 1.38 kW: the charger cannot start
    low = sr.route_surplus([0.3], [0.0], car_connected=True, ev_phases=1, **KW)
    assert low.car_kwh == 0.0 and low.export_after_kwh == pytest.approx(0.3)


def test_no_car_when_not_connected():
    out = sr.route_surplus([1.0], [0.4], car_connected=False, ev_phases=1, **KW)
    assert (out.boiler_kwh, out.car_kwh) == (pytest.approx(0.4), 0.0)
    assert out.export_after_kwh == pytest.approx(0.6)


def test_ac2_three_phases_need_4_14_kw():
    below = sr.route_surplus([1.0], [0.0], car_connected=True, ev_phases=3, **KW)
    assert below.car_kwh == 0.0  # 4.0 kW < 4.14 kW
    ok = sr.route_surplus([1.1], [0.0], car_connected=True, ev_phases=3, **KW)
    assert ok.car_kwh > 0.0  # 4.4 kW


def test_ac4_no_surplus_data_gives_none():
    assert sr.route_surplus([], [0.4], car_connected=True, ev_phases=1, **KW) is None
    assert (
        sr.route_surplus([float("nan")], None, car_connected=True, ev_phases=1, **KW)
        is None
    )
    assert (
        sr.route_surplus(
            [1.0], None, car_connected=True, ev_phases=1, **{**KW, "step_h": 0}
        )
        is None
    )


def test_ac3_result_is_not_executable_and_imports_no_dispatch():
    out = sr.route_surplus([1.0], [0.4], car_connected=True, ev_phases=1, **KW)
    assert out.executable is False
    root = Path(sr.__file__).parents[2]
    tree = ast.parse(Path(sr.__file__).read_text())
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mods.append(("." * node.level) + (node.module or ""))
        elif isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
    assert mods and all(
        "optimizer" not in m and "dispatch" not in m and "coordinator" not in m
        for m in mods
    )
    # no other module reads the new fields except the runner, report and result
    readers = {
        p.name
        for p in root.rglob("*.py")
        if "surplus_routed_kwh" in p.read_text()
        or "surplus_export_after_kwh" in p.read_text()
    }
    assert readers == {"shadow_joint.py", "shadow_joint_report.py", "ems_runner.py"}


def test_result_defaults_and_block_expose_the_fields():
    assert sj.ShadowJointResult("ok").surplus_routed_kwh is None
    block = shadow_joint_block(sj.ShadowJointResult("ok"))
    assert block["surplus_routed_kwh"] is None
    assert block["surplus_export_after_kwh"] is None
    res = replace(
        sj.ShadowJointResult("ok"), surplus_routed_kwh=1.5, surplus_export_after_kwh=0.5
    )
    block = shadow_joint_block(res)
    assert (block["surplus_routed_kwh"], block["surplus_export_after_kwh"]) == (
        1.5,
        0.5,
    )


def test_runner_fills_the_fields_through_async_shadow_joint():
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.status == "ok"
    assert res.surplus_routed_kwh is not None
    assert res.surplus_export_after_kwh is not None
    assert res.surplus_routed_kwh >= 0.0 and res.surplus_export_after_kwh >= 0.0
    coord.hass.services.async_call.assert_not_called()


def test_runner_failure_in_the_rule_keeps_the_joint_result(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(ems_runner, "route_surplus", boom)
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.status == "ok" and res.export_kwh is not None
    assert res.surplus_routed_kwh is None and res.surplus_export_after_kwh is None


def test_runner_passes_the_configured_phase_count(monkeypatch):
    seen = []
    real = ems_runner.route_surplus

    def spy(*a, **k):
        seen.append(k["ev_phases"])
        return real(*a, **k)

    monkeypatch.setattr(ems_runner, "route_surplus", spy)
    coord, _ = _coord({**ON, "ev_phases": 3})
    _run(coord)
    assert seen == [3]
