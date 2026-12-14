"""Outage layer of the reserve snapshot: energy and hours above the floor."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.reserve_model import (
    EmergencyState,
    build_reserve_snapshot,
)

KW = {
    "physical_floor_percent": 10.0,
    "soc_percent": 60.0,
    "capacity_kwh": 10.0,
    "discharge_efficiency": 0.9,
    "critical_load_kw": 1.0,
}


@pytest.mark.parametrize("state", list(EmergencyState))
@pytest.mark.parametrize("confirmed", [False, True])
def test_economic_reserve_never_reduces_outage_energy(state, confirmed):
    snap = build_reserve_snapshot(
        **KW,
        emergency_state=state,
        economic_target_percent=50.0,
        outage_confirmed=confirmed,
    )
    assert snap.outage.available_kwh == pytest.approx(4.5)
    assert snap.outage.hours == 4.5
    assert snap.outage.floor_percent == (10.0 if confirmed else None)


def test_backup_limit_caps_the_load():
    snap = build_reserve_snapshot(**{**KW, "critical_load_kw": 3.0}, backup_max_kw=1.5)
    assert snap.outage.hours == 3.0


@pytest.mark.parametrize("missing", ["critical_load_kw", "soc_percent", "capacity_kwh"])
def test_unknown_inputs_are_unconfirmed(missing):
    snap = build_reserve_snapshot(**{**KW, missing: None})
    assert snap.outage.available_kwh is None
    assert snap.outage.hours is None
    assert snap.outage.reason
