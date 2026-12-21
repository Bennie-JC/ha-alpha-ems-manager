"""Parity: the planner wear and the settlement/diagnostics wear agree.

``wear_for_battery`` (snapshot path: planner, missed value) and
``resolved_wear_dc`` (coordinator path: settlement, comparison, diagnostics)
both call ``resolve_wear_dc`` with separately derived inputs. These tests build
the real snapshot with ``snapshot_from_coordinator`` and assert both paths give
the same rate and the same inputs.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CAPACITY = 10.0
# A stored AC throughput cost above the derived wear: the floor binds, so the
# efficiency input reaches the rate.
FLOOR = {"battery_throughput_cost_eur_per_kwh": 0.2}


def _exposure(n_days: int, throughput_kwh: float = 10.0) -> SimpleNamespace:
    days = {
        f"2026-01-{i + 1:02d}": {"step_quarters": 96, "throughput_kwh": throughput_kwh}
        for i in range(n_days)
    }
    return SimpleNamespace(days=days)


def _coordinator(*, exposure, learned_capacity=None, override_pct=None, options=None):
    cfg = SimpleNamespace(
        battery_capacity_kwh=CAPACITY,
        battery_min_soc_percent=20.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        battery_efficiency_override_percent=override_pct,
    )
    coord = SimpleNamespace(
        config=cfg,
        entry=SimpleNamespace(
            data={}, options={"battery_investment_eur": 5000.0, **(options or {})}
        ),
        soc_kwh=5.0,
        learned_battery=SimpleNamespace(
            capacity_kwh=learned_capacity, confidence={}, round_trip=None
        ),
    )
    if exposure is not None:
        coord.wear_exposure = exposure
    return coord


# (id, exposure, learned capacity): cpy known / unknown, learned in / out of range.
CASES = [
    ("cpy_known_no_learned", _exposure(30), None),
    ("cpy_known_learned_in_range", _exposure(30), 8.5),
    ("cpy_known_learned_out_of_range", _exposure(30), 1.0),
    ("cpy_unknown_no_learned", None, None),
    ("cpy_unknown_learned_in_range", None, 8.5),
    ("cpy_unknown_learned_out_of_range", None, 99.0),
]


def _both(coord):
    snap = b.snapshot_from_coordinator(coord, NOW)
    battery = b._battery(snap)
    assert battery is not None
    return snap, battery, b.wear_for_battery(snap, battery), b.resolved_wear_dc(coord)


@pytest.mark.parametrize("options", [{}, FLOOR], ids=["derived", "floor"])
@pytest.mark.parametrize("override", [None, 80.0])
@pytest.mark.parametrize(
    ("exposure", "learned"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_planner_and_settlement_wear_agree(exposure, learned, override, options):
    coord = _coordinator(
        exposure=exposure,
        learned_capacity=learned,
        override_pct=override,
        options=options,
    )
    _snap, _battery, planner, settle = _both(coord)
    assert planner.eur_per_dc_kwh > 0
    assert planner.eur_per_dc_kwh == pytest.approx(settle.eur_per_dc_kwh, abs=1e-9)
    assert planner.inputs["used_capacity_kwh"] == pytest.approx(
        settle.inputs["used_capacity_kwh"]
    )
    assert planner.inputs["evidence_days"] == settle.inputs["evidence_days"]
    assert planner.inputs["marginal_factor"] == pytest.approx(
        settle.inputs["marginal_factor"]
    )
    assert planner.source == settle.source


def test_the_cases_cover_known_and_unknown_cpy_and_both_capacity_branches():
    seen = set()
    for _id, exposure, learned in CASES:
        coord = _coordinator(exposure=exposure, learned_capacity=learned)
        res = b.resolved_wear_dc(coord)
        seen.add((b.usage_ratio_for(coord) is not None, res.inputs["capacity_kwh"]))
    assert {k for k, _ in seen} == {True, False}
    assert {cap for _, cap in seen} == {CAPACITY, 8.5}


def _planner_wear(snap, battery):
    return b.wear_for_battery(snap, battery).eur_per_dc_kwh


@pytest.mark.parametrize("exposure", [_exposure(30), None], ids=["cpy", "no_cpy"])
def test_parity_detects_a_changed_capacity_input(exposure):
    coord = _coordinator(exposure=exposure, override_pct=80.0)
    snap, battery, planner, settle = _both(coord)
    assert planner.eur_per_dc_kwh == pytest.approx(settle.eur_per_dc_kwh, abs=1e-9)
    drifted = replace(battery, capacity_kwh=battery.capacity_kwh * 1.5)
    assert _planner_wear(snap, drifted) != pytest.approx(
        settle.eur_per_dc_kwh, abs=1e-9
    )
    assert b.wear_for_battery(snap, drifted).inputs[
        "used_capacity_kwh"
    ] != pytest.approx(settle.inputs["used_capacity_kwh"])


@pytest.mark.parametrize("exposure", [_exposure(30), None], ids=["cpy", "no_cpy"])
def test_parity_detects_a_changed_efficiency_input(exposure):
    coord = _coordinator(exposure=exposure, override_pct=80.0, options=FLOOR)
    snap, battery, planner, settle = _both(coord)
    assert planner.eur_per_dc_kwh == pytest.approx(settle.eur_per_dc_kwh, abs=1e-9)
    band = replace(battery.bands[0], eta_charge=0.99, eta_discharge=0.99)
    drifted = replace(battery, bands=(band,))
    assert _planner_wear(snap, drifted) != pytest.approx(
        settle.eur_per_dc_kwh, abs=1e-9
    )
