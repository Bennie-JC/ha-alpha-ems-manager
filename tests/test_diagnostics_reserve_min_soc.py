"""The rendered diagnostics ``battery_plan.reserve`` block pins the reserve floor.

Synthetic values only: manual minimum 15 %, inverter cutoff 10 % (read back, never
written), reserve level 30 % (on, not raised) or 40 % (on, raised). The plan is
built through the real coordinator method and the diagnostics through the real
``async_get_config_entry_diagnostics``; every assertion reads the rendered
payload, not the plan object. The ``emergency_reserve`` block deliberately keeps
showing the manual minimum (15) with the reserve on.
"""

from __future__ import annotations

import dataclasses
import math
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager.api import LoadForecast
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveDecision,
    RiskAssessment,
    RiskLevel,
)

DAY = date(2027, 1, 6)
MANUAL = 15.0
CUTOFF = 10.0
CAPACITY = 22.8

# state -> (reserve percent or None, policy floor, real nominal write floor)
STATES = {
    "off": (None, MANUAL, MANUAL),
    "on_not_raised": (30.0, 30.0, 30.0),
    "on_raised": (40.0, 40.0, 40.0),
}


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


def _decision(reserve: float) -> ReserveDecision:
    now = dt_util.utcnow()
    return ReserveDecision(
        enabled=True,
        risk=RiskAssessment(
            level=RiskLevel.NORMAL,
            reason_code="normal",
            reason="normal",
            window_start=None,
            window_end=None,
            expected_duration=None,
            since=now,
        ),
        floor_frac_per_step=(reserve / 100,),
        current_reserve_frac=reserve / 100,
        current_reserve_kwh=reserve / 100 * CAPACITY,
        backup_hours=None,
        next_change_at=None,
        next_change_frac=None,
        horizon_end=now + timedelta(hours=24),
        cost_eur=0.0,
        sources=(),
    )


async def _render(hass, entry, monkeypatch, reserve, split_floor=None):
    """Render the diagnostics for a plan built through the real coordinator.

    ``split_floor`` replaces the plan's discharge floor after the build, so the
    policy floor and the real write floor differ in the rendered block.
    """
    coordinator = entry.runtime_data
    options = {
        const.CONF_EMERGENCY_RESERVE_ENABLED: reserve is not None,
    }
    real_options = coordinator_module.entry_options
    monkeypatch.setattr(
        coordinator_module,
        "entry_options",
        lambda c: {**real_options(c), **options},
    )
    monkeypatch.setattr(
        diagnostics_module,
        "entry_options",
        lambda c: {**real_options(c), **options},
    )
    monkeypatch.setattr(
        coordinator_module,
        "load_forecast_from",
        lambda f, *, tz_key, **k: _forecast(DAY),
    )
    monkeypatch.setattr(
        coordinator_module,
        "resolve_coordinator_efficiency",
        lambda c: SimpleNamespace(value_pct=90),
    )
    monkeypatch.setattr(
        coordinator,
        "config",
        dataclasses.replace(
            coordinator.config,
            battery_capacity_kwh=CAPACITY,
            battery_max_charge_kw=5.0,
            battery_max_discharge_kw=5.0,
            battery_min_soc_percent=MANUAL,
        ),
    )
    coordinator.emergency_reserve = None if reserve is None else _decision(reserve)
    coordinator._outage_confirmed = False
    coordinator._read_soc_percent = lambda: 45.0
    coordinator._canonical_battery_power_w = lambda: 0.0
    hass.states.async_set(
        "number.alphaess_discharge_cutoff_soc",
        str(int(CUTOFF)),
        {"unit_of_measurement": "%"},
    )
    plan = coordinator._build_battery_plan(
        today=DAY,
        elapsed=40,
        baseline_today=None,
        tomorrow=None,
        tz_key="Europe/Amsterdam",
    )
    if split_floor is not None:
        plan = dataclasses.replace(
            plan,
            reserve=dataclasses.replace(
                plan.reserve, discharge_floor_percent=split_floor
            ),
        )
    coordinator.data = {**(coordinator.data or {}), "battery_plan": plan}
    return await async_get_config_entry_diagnostics(hass, entry)


@pytest.mark.parametrize("state", STATES)
async def test_rendered_reserve_block_pins_the_reserve_floor(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch,
    state,
) -> None:
    reserve, policy, write_floor = STATES[state]
    payload = await _render(hass, setup_integration, monkeypatch, reserve)
    block = payload["battery_plan"]["reserve"]

    # AC-1 / AC-2 / AC-3: the rendered policy floor and the resolved floor.
    assert "configured_min_soc_percent" not in block
    assert block["resolved_floor_percent"] == pytest.approx(write_floor)
    assert block["effective_min_soc_percent"] == pytest.approx(policy)
    # AC-4: the real write floor and the level the device stops at.
    assert block["discharge_floor_percent"] == pytest.approx(write_floor)
    assert block["rounded_write_floor_percent"] == math.ceil(write_floor) + 1
    # The emergency_reserve block keeps the manual minimum (AC-5).
    if reserve is None:
        assert payload["emergency_reserve"]["enabled"] is False
    else:
        assert payload["emergency_reserve"]["manual_min_soc_stored_percent"] == MANUAL
    # The inverter cutoff is read back only, never changed.
    assert hass.states.get("number.alphaess_discharge_cutoff_soc").state == "10"


@pytest.mark.parametrize("state", STATES)
async def test_rendered_write_floor_is_told_apart_from_the_policy_floor(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch,
    state,
) -> None:
    """AC-4: a write floor above the policy floor is rendered as its own value."""
    reserve, policy, _ = STATES[state]
    split = policy + 3.4
    payload = await _render(
        hass, setup_integration, monkeypatch, reserve, split_floor=split
    )
    block = payload["battery_plan"]["reserve"]
    assert "configured_min_soc_percent" not in block
    assert block["resolved_floor_percent"] == pytest.approx(split)
    assert block["effective_min_soc_percent"] == pytest.approx(policy)
    assert block["discharge_floor_percent"] == pytest.approx(split)
    assert block["rounded_write_floor_percent"] == math.ceil(split) + 1
    assert block["discharge_floor_percent"] != block["effective_min_soc_percent"]


@pytest.mark.parametrize("state", STATES)
async def test_three_distinct_floor_values_land_under_distinct_names(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch,
    state,
) -> None:
    """Option 15, write floor 40, effective 25: each name reads its own field."""
    reserve, _, _ = STATES[state]
    payload = await _render(hass, setup_integration, monkeypatch, reserve)
    coordinator = setup_integration.runtime_data
    plan = coordinator.data["battery_plan"]
    plan = dataclasses.replace(
        plan,
        reserve=dataclasses.replace(
            plan.reserve,
            effective_min_soc_percent=25.0,
            discharge_floor_percent=40.0,
        ),
    )
    coordinator.data = {**coordinator.data, "battery_plan": plan}
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["battery_plan"]["reserve"]
    assert block["resolved_floor_percent"] == pytest.approx(40.0)
    assert block["effective_min_soc_percent"] == pytest.approx(25.0)
    assert "configured_min_soc_percent" not in block
    emergency = payload["emergency_reserve"]
    if reserve is not None:
        # Reserve on (raised or not): the option value stays the stored 15.
        assert emergency["manual_min_soc_stored_percent"] == MANUAL
    assert emergency["manual_min_soc_stored_percent"] == MANUAL
    assert "configured_min_soc_percent" not in emergency
