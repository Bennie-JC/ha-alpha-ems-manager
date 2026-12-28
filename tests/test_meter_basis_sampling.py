"""Meter-basis difference at the coordinator sample hook (#3712). Synthetic."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import CONF_GRID_POWER_ALT_ENTITY
from custom_components.alpha_ems_manager.coordinator import _OPEN_INTEGRATION_SLOTS
from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    history_entry,
)
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    QuarterTrace,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import GRID_POWER, set_sensor
from .start_cooldown_helpers import _coordinator
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

ALT = "sensor.inverter_grid_power"


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def _start(hass, config_data, frank, monkeypatch, alt: bool):
    data = dict(config_data)
    if alt:
        data[CONF_GRID_POWER_ALT_ENTITY] = ALT
    coordinator = await _coordinator(hass, data, frank, monkeypatch)
    cursor = coordinator.battery_flow_meter._charge._cursor
    start = cursor.replace(minute=cursor.minute // 15 * 15, second=0, microsecond=0)
    return coordinator, start + timedelta(minutes=15)


def _feed(hass, coordinator, start, p1_w, alt_w, count, step_min=5):
    for i in range(count):
        set_sensor(hass, GRID_POWER, p1_w, "W", "power")
        set_sensor(hass, ALT, alt_w, "W", "power")
        coordinator._sample(start + timedelta(minutes=step_min * i))


def _trace(start, price=0.25):
    return QuarterTrace(
        slot_start=start,
        planned_battery_kwh=0.0,
        measured_battery_kwh=None,
        samples=0,
        price=price,
    )


async def test_constant_offset_is_a_named_diff_with_price(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1, AC-2: 25 W offset gives 0.00625 kWh per quarter."""
    coordinator, start = await _start(hass, config_data, frank, monkeypatch, True)
    assert coordinator._alt_import_accumulator is not None
    _feed(hass, coordinator, start, 525, 500, 7)
    kwh, reason = coordinator.meter_basis_for(start)
    assert kwh == pytest.approx(0.00625, abs=1e-6)
    assert reason is None
    row = history_entry(_trace(start), None, (kwh, reason))
    assert row["meter_basis_diff_eur"] == pytest.approx(0.00625 * 0.25, abs=1e-6)


async def test_export_quarter_gives_the_signed_diff(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-4: net export on both meters keeps the sign."""
    coordinator, start = await _start(hass, config_data, frank, monkeypatch, True)
    _feed(hass, coordinator, start, -475, -500, 7)
    kwh, _ = coordinator.meter_basis_for(start)
    assert kwh == pytest.approx(0.00625, abs=1e-6)
    later = start + timedelta(hours=1)
    _feed(hass, coordinator, later, -525, -500, 7)
    kwh, _ = coordinator.meter_basis_for(later)
    assert kwh == pytest.approx(-0.00625, abs=1e-6)


async def test_without_alt_source_it_is_none_with_reason(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-3 and AC-6: no accumulators without the alt entity; never 0."""
    coordinator, start = await _start(hass, config_data, frank, monkeypatch, False)
    assert coordinator._alt_import_accumulator is None
    assert coordinator._alt_export_accumulator is None
    _feed(hass, coordinator, start, 525, 500, 7)
    assert coordinator.meter_basis_for(start) == (None, "no_alt_source")
    row = history_entry(_trace(start), None, coordinator.meter_basis_for(start))
    assert row["meter_basis_diff_kwh"] is None
    assert row["meter_basis_reason"] == "no_alt_source"


async def test_partial_coverage_and_restart_are_low_coverage(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-3, AC-6: a quarter the alt source only partly saw gives None."""
    coordinator, start = await _start(hass, config_data, frank, monkeypatch, True)
    # Quarter with only the last sample on the alt side (a restart mid-quarter
    # leaves a fresh accumulator in the same state).
    for i in range(4):
        set_sensor(hass, GRID_POWER, 525, "W", "power")
        set_sensor(hass, ALT, 500 if i == 3 else "unavailable", "W", "power")
        coordinator._sample(start + timedelta(minutes=5 * i))
    set_sensor(hass, ALT, 500, "W", "power")
    coordinator._sample(start + timedelta(minutes=20))
    assert coordinator.meter_basis_for(start) == (None, "low_coverage")


def test_alt_slots_are_not_carried_across_a_restart() -> None:
    """AC-6: the alt accumulators stay out of the open-integration list."""
    attrs = {attribute for _key, attribute in _OPEN_INTEGRATION_SLOTS}
    assert "_alt_import_accumulator" not in attrs
    assert "_alt_export_accumulator" not in attrs


async def test_grid_p1_net_is_kept_without_alt_source(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-4: the P1 net exists while meter_basis_for stays no_alt_source."""
    coordinator, start = await _start(hass, config_data, frank, monkeypatch, False)
    _feed(hass, coordinator, start, 525, 500, 7)
    assert coordinator.meter_basis_for(start) == (None, "no_alt_source")
    net = coordinator.grid_p1_net_for(start)
    assert net == pytest.approx(0.13125, abs=1e-4)
    row = history_entry(_trace(start), None, (None, "no_alt_source"), None, None, net)
    assert row["grid_net_kwh"] == pytest.approx(0.13125, abs=1e-4)
    assert row["grid_net_source"] == "p1_integral"
    assert row["meter_basis_reason"] == "no_alt_source"


async def test_grid_p1_net_is_none_for_low_coverage_or_unknown_quarter(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-2: a partly seen quarter gives None, never 0."""
    coordinator, start = await _start(hass, config_data, frank, monkeypatch, False)
    for i in range(4):
        set_sensor(hass, GRID_POWER, 525 if i == 3 else "unavailable", "W", "power")
        coordinator._sample(start + timedelta(minutes=5 * i))
    set_sensor(hass, GRID_POWER, 525, "W", "power")
    coordinator._sample(start + timedelta(minutes=20))
    assert coordinator.grid_p1_net_for(start) is None
    assert coordinator.grid_p1_net_for(start + timedelta(days=1)) is None
