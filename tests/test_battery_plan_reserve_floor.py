"""The battery_plan clamps on the resolved reserve floor (all state synthetic).

Physical floor 15 %, a synthetic 22.8 kWh battery and the three emergency
reserve states: off, on-not-raised (reserve at its base level 30 %) and
on-raised (40 %). The plan is built through the real coordinator method and the
real ``build_plan``; the trajectory must never go below the resolved floor.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.api import LoadForecast
from custom_components.alpha_ems_manager.const import (
    RESERVE_CONFIGURED,
    RESERVE_EMERGENCY,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.plan import plan_as_dict

DAY = date(2027, 1, 6)
PHYSICAL = 15.0


def _forecast(day: date) -> LoadForecast:
    return LoadForecast(
        day=day,
        tz_key="Europe/Amsterdam",
        interval_count=96,
        intervals=(0.3,) * 96,
        filled=(False,) * 96,
        available=True,
        unavailable_reason=None,
        model_days=14,
        confidence_percent=80.0,
    )


def _plan(monkeypatch, reserve_percent, outage=False):
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator.entry = SimpleNamespace(data={}, options={})
    coordinator.hass = SimpleNamespace()
    coordinator.config = SimpleNamespace(
        battery_capacity_kwh=22.8,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_min_soc_percent=PHYSICAL,
    )
    coordinator.emergency_reserve = (
        None
        if reserve_percent is None
        else SimpleNamespace(enabled=True, current_reserve_frac=reserve_percent / 100)
    )
    coordinator._outage_confirmed = outage
    coordinator._read_soc_percent = lambda: 45.0
    coordinator._canonical_battery_power_w = lambda: 0.0
    monkeypatch.setattr(
        mod, "resolve_coordinator_efficiency", lambda c: SimpleNamespace(value_pct=90)
    )
    monkeypatch.setattr(mod, "physical_floor_percent", lambda v, o, d=None: v)
    monkeypatch.setattr(mod, "read_discharge_cutoff_percent", lambda h: None)
    plan = coordinator._build_battery_plan(
        today=DAY,
        elapsed=40,
        baseline_today=None,
        tomorrow=None,
        tz_key="Europe/Amsterdam",
    )
    return plan


@pytest.fixture(autouse=True)
def _forecasts(monkeypatch):
    monkeypatch.setattr(
        mod, "load_forecast_from", lambda f, *, tz_key, **k: _forecast(DAY)
    )


# state -> (reserve percent now, resolved floor, source)
STATES = {
    "off": (None, PHYSICAL, RESERVE_CONFIGURED),
    "on_not_raised": (30.0, 30.0, RESERVE_EMERGENCY),
    "on_raised": (40.0, 40.0, RESERVE_EMERGENCY),
}


@pytest.mark.parametrize("state", STATES)
def test_plan_clamps_on_the_resolved_floor(monkeypatch, state) -> None:
    reserve_now, floor, source = STATES[state]
    plan = _plan(monkeypatch, reserve_now)
    payload = plan_as_dict(plan)
    reserve = payload["reserve"]

    # AC-1 / AC-4: policy target and configured floor are the resolved floor.
    assert reserve["effective_min_soc_percent"] == floor
    assert reserve["configured_min_soc_percent"] == floor
    # AC-2: a load-heavy plan reaches the floor and never crosses it.
    assert payload["trajectory"]["minimum_soc_percent"] == pytest.approx(floor, abs=0.1)
    assert payload["projected_soc_percent"] >= floor - 0.1
    # AC-3
    assert reserve["source"] == source
    # AC-6: the write floor is the same nominal value, rounding is ceil + 1.
    assert plan.reserve.write_floor_percent == floor
    assert reserve["discharge_floor_percent"] == floor
    assert reserve["rounded_write_floor_percent"] == int(floor) + 1
    # The real floor differs from the bare physical floor when the reserve binds.
    assert (floor != PHYSICAL) is (reserve_now is not None)


def test_confirmed_outage_releases_the_reserve(monkeypatch) -> None:
    """AC-5: the floor falls back to the protection (physical) floor."""
    plan = _plan(monkeypatch, 40.0, outage=True)
    payload = plan_as_dict(plan)
    assert payload["reserve"]["effective_min_soc_percent"] == PHYSICAL
    assert payload["reserve"]["source"] == RESERVE_CONFIGURED
    assert payload["trajectory"]["minimum_soc_percent"] == pytest.approx(
        PHYSICAL, abs=0.1
    )
    assert plan.reserve.write_floor_percent >= PHYSICAL
