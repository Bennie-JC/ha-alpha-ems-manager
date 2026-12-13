"""Tests for late-phase network shedding proposals."""

from __future__ import annotations

import ast
from pathlib import Path

from custom_components.alpha_ems_manager.ems.outage.budget import compute_budget
from custom_components.alpha_ems_manager.ems.outage.network_shedding import (
    PHASE_EARLY,
    PHASE_LATE,
    SheddableDevice,
    plan_network_shedding,
    restore_order,
)
from custom_components.alpha_ems_manager.ems.outage.protected import DeviceRef
from tests.ems.test_core_purity import PURE_SUBPACKAGES

SRC = (
    Path(__file__).resolve().parents[3]
    / "custom_components/alpha_ems_manager/ems/outage/network_shedding.py"
)


def _budget(load_w=None):
    return compute_budget(0.5, 10.0, 0.1, 0.9, load_w=load_w)


def _devs():
    return [
        SheddableDevice("switch.test_ap_2", DeviceRef(frozenset({"poe"})), 8.0),
        SheddableDevice("switch.test_ap_1", DeviceRef(), 5.0),
    ]


def test_no_proposals_before_late_phase():
    res = plan_network_shedding(_budget(), _devs(), PHASE_EARLY)
    assert res.proposals == () and res.gain_w == 0.0
    assert plan_network_shedding(_budget(), _devs(), "").proposals == ()


def test_late_phase_proposes_allowlisted_with_gain():
    res = plan_network_shedding(_budget(), _devs(), PHASE_LATE)
    assert [p.candidate.target_id for p in res.proposals] == [
        "switch.test_ap_1",
        "switch.test_ap_2",
    ]
    assert all(p.candidate.action == "turn_off" for p in res.proposals)
    assert res.gain_w == 13.0


def test_only_allowlisted_devices_are_proposed():
    res = plan_network_shedding(_budget(), [], PHASE_LATE)
    assert res.proposals == () and res.gain_w == 0.0
    res = plan_network_shedding(_budget(), {"x": _devs()[1]}, PHASE_LATE)
    assert {p.candidate.target_id for p in res.proposals} == {"switch.test_ap_1"}


def test_protected_devices_never_proposed():
    devs = [
        SheddableDevice("switch.test_uplink", DeviceRef(frozenset({"uplink"})), 10.0),
        SheddableDevice("switch.x", DeviceRef(frozenset({"custom"})), 3.0),
        SheddableDevice("switch.test_ok", DeviceRef(), 2.0),
    ]
    res = plan_network_shedding(
        _budget(), devs, PHASE_LATE, extra_protected_categories=("custom",)
    )
    assert [p.candidate.target_id for p in res.proposals] == ["switch.test_ok"]
    assert res.gain_w == 2.0
    assert set(res.refused) == {"switch.test_uplink", "switch.x"}


def test_gain_capped_by_sheddable_load_and_unknown_power():
    res = plan_network_shedding(_budget(load_w=100.0), _devs(), PHASE_LATE)
    assert res.gain_w == 13.0
    from custom_components.alpha_ems_manager.ems.outage.ups import UpsTelemetry

    b = compute_budget(
        0.5, 10.0, 0.1, 0.9, load_w=100.0, ups=UpsTelemetry(network_power_w=95.0)
    )
    assert plan_network_shedding(b, _devs(), PHASE_LATE).gain_w == 5.0
    unknown = [SheddableDevice("switch.a", DeviceRef(), None)]
    res = plan_network_shedding(_budget(), unknown, PHASE_LATE)
    assert len(res.proposals) == 1 and res.gain_w == 0.0


def test_restore_order_marks_restore_first():
    res = plan_network_shedding(_budget(), _devs(), PHASE_LATE)
    assert all(p.restore_first for p in res.proposals)
    order = restore_order(res.proposals)
    assert [c.target_id for c in order] == ["switch.test_ap_1", "switch.test_ap_2"]
    assert all(c.action == "turn_on" for c in order)


def test_module_source_is_pure_and_never_builds_approved_action():
    tree = ast.parse(SRC.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("homeassistant")
        elif isinstance(node, ast.Import):
            assert not any(a.name.startswith("homeassistant") for a in node.names)
        if isinstance(node, ast.Name):
            assert node.id not in {"ApprovedAction", "_GATE_TOKEN"}
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"ApprovedAction", "_GATE_TOKEN"}
    assert "ApprovedAction(" not in SRC.read_text().replace("``ApprovedAction``", "")


def test_outage_is_a_pure_subpackage():
    assert "outage" in PURE_SUBPACKAGES
