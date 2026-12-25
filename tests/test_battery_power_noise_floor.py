"""Battery power noise floor at the coordinator call site (#3483). Synthetic."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import BATTERY_POWER, set_sensor
from .start_cooldown_helpers import _coordinator
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: The sensor reads negative while charging in this fixture (see
#: test_ended_run_delivery), so the raw register values are fed negated.
NOISE_W = (0, 59, 118)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def _start(hass, config_data, frank, monkeypatch):
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    meter = coordinator.battery_flow_meter
    assert meter is not None
    cursor = meter._charge._cursor
    assert cursor is not None
    start = cursor.replace(minute=cursor.minute // 15 * 15, second=0, microsecond=0)
    start += timedelta(minutes=15)
    coordinator._execution_progress("run-noise", None)
    coordinator._execution_closed_kwh = 0.0
    return coordinator, meter, start


def _feed(hass, coordinator, start, readings, step_min=5):
    """Feed one sensor reading per step; return the sample count."""
    for i, watts in enumerate(readings):
        set_sensor(hass, BATTERY_POWER, watts, "W", "power")
        coordinator._sample(start + timedelta(minutes=step_min * i))
    return len(readings)


def _totals(meter, start, quarters):
    charge = discharge = 0.0
    for q in range(quarters):
        closed = meter.closed_quarter(start + timedelta(minutes=15 * q))
        if closed is not None:
            charge += closed.charge_kwh
            discharge += closed.discharge_kwh
    return charge, discharge


async def test_six_hours_of_noise_integrate_to_nothing(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1 and AC-2: noise adds 0 kWh to the meter and the run accumulator."""
    coordinator, meter, start = await _start(hass, config_data, frank, monkeypatch)
    readings = [-NOISE_W[i % 3] for i in range(6 * 12)]
    # Final 0 sample closes the last quarter.
    readings.append(0)
    _feed(hass, coordinator, start, readings)
    charge, discharge = _totals(meter, start, 6 * 4)
    assert charge == 0.0
    assert discharge == 0.0
    assert coordinator._execution_closed_kwh == 0.0
    # Sign-flipped noise (the other direction) is floored too.
    _feed(hass, coordinator, start + timedelta(hours=7), [NOISE_W[1], NOISE_W[2], 0])
    assert coordinator._execution_closed_kwh == 0.0


async def test_real_charge_still_counts_in_both_paths(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-3: 500 W for an hour is 0.5 kWh charge; -500 W is 0.5 kWh discharge."""
    coordinator, meter, start = await _start(hass, config_data, frank, monkeypatch)
    _feed(hass, coordinator, start, [-500] * 12 + [0])
    charge, discharge = _totals(meter, start, 4)
    assert charge == pytest.approx(0.5, abs=1e-6)
    assert discharge == 0.0
    assert coordinator._execution_closed_kwh == pytest.approx(0.5, abs=1e-6)

    later = start + timedelta(hours=2)
    _feed(hass, coordinator, later, [500] * 12 + [0])
    charge, discharge = _totals(meter, later, 4)
    assert charge == 0.0
    assert discharge == pytest.approx(0.5, abs=1e-6)


async def test_sensor_and_canonical_power_keep_the_raw_value(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-5: the floor never touches the sensor or the canonical reading."""
    coordinator, _meter, start = await _start(hass, config_data, frank, monkeypatch)
    set_sensor(hass, BATTERY_POWER, -118, "W", "power")
    coordinator._sample(start)
    assert hass.states.get(BATTERY_POWER).state == "-118"
    assert coordinator._canonical_battery_power_w() == pytest.approx(118.0)


async def test_raw_meter_counts_below_floor_power_filtered_stays_zero(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1/AC-2/AC-4: 50 W charge and a 1 kW discharge minute, through _sample."""
    coordinator, meter, start = await _start(hass, config_data, frank, monkeypatch)
    raw = coordinator.raw_battery_flow_meter
    assert raw is not None
    _feed(hass, coordinator, start, [-50] * 3 + [0], step_min=5)
    charge, _ = _totals(raw, start, 1)
    assert charge == pytest.approx(0.0125, abs=1e-6)
    assert _totals(meter, start, 1) == (0.0, 0.0)

    later = start + timedelta(hours=1)
    readings = [(0, 0), (1, 1000), (2, 0), (15, 0)]
    for minute, watts in readings:
        set_sensor(hass, BATTERY_POWER, watts, "W", "power")
        coordinator._sample(later + timedelta(minutes=minute))
    _, raw_dis = _totals(raw, later, 1)
    _, dis = _totals(meter, later, 1)
    assert raw_dis == pytest.approx(1.0 / 60, abs=1e-6)
    assert dis == pytest.approx(raw_dis)


async def test_both_meters_name_the_configured_power_sensor_and_last_sample(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """The real coordinator hands the power entity to both flow meters."""
    coordinator, meter, start = await _start(hass, config_data, frank, monkeypatch)
    raw = coordinator.raw_battery_flow_meter
    assert raw is not None
    assert meter.source()[0] == BATTERY_POWER
    assert raw.source()[0] == BATTERY_POWER
    set_sensor(hass, BATTERY_POWER, -1234, "W", "power")
    at = start + timedelta(minutes=1)
    coordinator._sample(at)
    # Both meters report the canonical (sign-resolved) sample fed through _sample.
    assert meter.source() == (BATTERY_POWER, 1234.0, at)
    assert raw.source() == (BATTERY_POWER, 1234.0, at)
