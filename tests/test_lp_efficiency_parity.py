"""The LP plans with the round-trip efficiency the diagnostics show as resolved."""

from __future__ import annotations

import dataclasses
from datetime import date
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import (
    diagnostics,
    ems_bridge,
    ems_runner,
)
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    BatteryEstimate,
)
from custom_components.alpha_ems_manager.ems_runtime.learned import (
    restore_learned_battery,
)

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

TODAY = date(2026, 12, 16)
TRUSTED = {"value_pct": 86.0, "confidence": 0.8, "day": TODAY.isoformat()}


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    monkeypatch.setattr(
        ems_bridge.dt_util, "now", lambda: SimpleNamespace(date=lambda: TODAY)
    )


def _coord(round_trip, confidence, windows, last_trusted=None, override=None):
    coord = _coordinator(_lp_solver)
    coord.config.battery_round_trip_efficiency_percent = 90.0
    coord.config.battery_efficiency_override_percent = override
    coord.config.battery_charge_energy_entity = None
    coord.config.battery_discharge_energy_entity = None
    coord.learned_battery = SimpleNamespace(
        round_trip=round_trip,
        confidence={"round_trip": confidence},
        windows_valid=windows,
        last_trusted=last_trusted,
    )
    return coord


def _lp_pct(coord) -> float:
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    battery = ems_runner.build_problem_inputs(snap).inputs.problem.battery
    return battery.bands[0].eta_discharge ** 2 * 100.0


CASES = [
    ("learned", _coord(0.887, 0.657, 7), 88.7),
    ("low_confidence", _coord(0.887, 0.4, 7), 90.0),
    ("few_windows", _coord(0.887, 0.657, 3), 90.0),
    ("last_trusted", _coord(0.887, 0.657, None, TRUSTED), 86.0),
    ("override", _coord(0.887, 0.657, 7, override=85.0), 85.0),
    ("out_of_range", _coord(0.97, 0.9, 7), 90.0),
]


@pytest.mark.parametrize(
    ("name", "coord", "expected"), CASES, ids=[c[0] for c in CASES]
)
def test_lp_uses_the_resolved_efficiency(name, coord, expected):
    lp = _lp_pct(coord)
    resolved = ems_bridge.resolve_coordinator_efficiency(coord).value_pct
    assert lp == pytest.approx(resolved, abs=0.01)
    assert lp == pytest.approx(expected, abs=0.01)
    shown = diagnostics._battery_efficiency_report(coord)["resolved"]["value"]
    assert shown == pytest.approx(lp, abs=0.01)


def test_refresh_snapshot_carries_the_evidence_fields():
    snap = ems_runner.snapshot_from_refresh(
        _coord(0.887, 0.657, 7, TRUSTED), NOW, _view()
    )
    assert snap.battery_round_trip_windows_valid == 7
    assert snap.battery_round_trip_last_trusted.value_pct == 86.0
    assert snap.battery_efficiency_today == TODAY
    coord_snap = ems_bridge.snapshot_from_coordinator(
        _coord(0.887, 0.657, 7, TRUSTED), NOW
    )
    for f in (
        "battery_round_trip_windows_valid",
        "battery_round_trip_last_trusted",
        "battery_efficiency_today",
    ):
        assert getattr(snap, f) == getattr(coord_snap, f)


def _stored_coord(stored, override=None):
    """A coordinator whose learned model comes back from the stored section."""
    coord = _coordinator(_lp_solver)
    coord.config.battery_round_trip_efficiency_percent = 90.0
    coord.config.battery_efficiency_override_percent = override
    coord.config.battery_charge_energy_entity = None
    coord.config.battery_discharge_energy_entity = None
    coord.ems_learned = SimpleNamespace(battery=stored)
    coord.learned_battery = None
    restore_learned_battery(coord)
    return coord


def _estimate(confidence, windows):
    return BatteryEstimate(
        standby_w=30.0,
        round_trip=0.887,
        capacity_kwh=9.0,
        confidence={"round_trip": confidence},
        windows_valid=windows,
    )


SENSOR_CASES = [
    ("accepted_learned", _estimate(0.657, 7), None, "learned", 88.7),
    ("rejected_learned", _estimate(0.4, 7), None, "default", 90.0),
    ("override", _estimate(0.657, 7), 85.0, "override", 85.0),
    ("fallback", None, None, "default", 90.0),
]


@pytest.mark.parametrize(
    ("estimate", "override", "source", "expected"),
    [c[1:] for c in SENSOR_CASES],
    ids=[c[0] for c in SENSOR_CASES],
)
@pytest.mark.parametrize("restart", [False, True], ids=["live", "after_restart"])
def test_sensor_diagnostics_and_lp_agree(estimate, override, source, expected, restart):
    stored = dataclasses.asdict(estimate) if estimate else {}
    coord = _stored_coord(stored, override)
    if restart:
        # A second coordinator rebuilt only from the stored section.
        coord = _stored_coord(dict(stored), override)
    sensor = sensor_module._battery_efficiency_value(coord)
    attrs = sensor_module._battery_efficiency_attributes(coord)
    report = diagnostics._battery_efficiency_report(coord)["resolved"]
    lp = _lp_pct(coord)
    assert sensor == pytest.approx(report["value"], abs=0.01)
    assert lp == pytest.approx(sensor, abs=0.01)
    assert sensor == pytest.approx(expected, abs=0.01)
    assert attrs["applied_source"] == report["source"] == source
    if estimate and source == "learned":
        assert sensor != pytest.approx(90.0, abs=0.01)
