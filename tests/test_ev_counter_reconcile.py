"""EV energy counter is a cross-check only (#3514).

Driven through the coordinator's real ``_sample`` hook with synthetic quarters.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.ems.energy.load_flow import quarter_base_kwh
from custom_components.alpha_ems_manager.quarter import (
    EvCounterTracker,
    QuarterAccumulator,
    sanitize_ev_w,
)

from .conftest import EV_POWER, HOUSE_LOAD, set_sensor

COUNTER = "sensor.ev_charger_energy_added"


def _start(coordinator, *, counter: bool):
    config = dataclasses.replace(
        coordinator.config,
        ev_power_entity=EV_POWER,
        ev_energy_added_entity=COUNTER if counter else None,
    )
    coordinator.config = config
    tz = dt_util.get_default_time_zone()
    coordinator._ev_accumulator = QuarterAccumulator(tz, sanitizer=sanitize_ev_w)
    coordinator._accumulator = QuarterAccumulator(tz)
    coordinator._ev_counter = EvCounterTracker()
    coordinator._ev_registered_kwh = {}
    return tz


def _drive(hass, coordinator, start, minutes, counter_values):
    """One sample per minute; house 5 kW, EV 3 kW, counter per ``counter_values``."""
    set_sensor(hass, HOUSE_LOAD, "5000", "W")
    set_sensor(hass, EV_POWER, "3000", "W")
    for minute in range(minutes + 1):
        value = counter_values(minute)
        if value is None:
            hass.states.async_remove(COUNTER)
        else:
            set_sensor(hass, COUNTER, value, "kWh", state_class="total_increasing")
        coordinator._sample(start + timedelta(minutes=minute))


def _today(coordinator, start):
    with patch.object(dt_util, "now", return_value=start + timedelta(hours=2)):
        return coordinator.ev_counter_reconciliation()


async def _setup(hass, setup_integration: MockConfigEntry, counter=True):
    await hass.async_block_till_done()
    coordinator = setup_integration.runtime_data
    tz = _start(coordinator, counter=counter)
    start = datetime(2026, 6, 2, 10, 0, tzinfo=tz)
    return coordinator, start


async def test_base_is_house_minus_integrated_ev_not_counter(
    hass, setup_integration
) -> None:
    """AC-1/AC-2: 5 kWh house, 3 kWh EV -> base 2 kWh, counter ignored."""
    coordinator, start = await _setup(hass, setup_integration)
    # Counter grows 10 kWh in the hour: must not alter the stored EV energy.
    _drive(hass, coordinator, start, 61, lambda m: str(100 + m * 10 / 60))
    record = coordinator.store.get_or_create(start.date(), start.tzinfo)
    index = coordinator_module.index_for_start_utc(
        start.date(), start.astimezone(dt_util.UTC), record.tz
    )
    assert record.ev[index] == pytest.approx(0.75, abs=0.02)  # 3 kW * 0.25 h
    assert record.measured[index] == pytest.approx(1.25, abs=0.02)
    assert record.baseline_at(index) == pytest.approx(0.5, abs=0.04)  # 5-3 per hour
    assert quarter_base_kwh(5.0, 3.0, True, None, ()) == pytest.approx(2.0)
    recon = _today(coordinator, start)
    assert recon["registered_kwh_today"] == pytest.approx(3.0, abs=0.1)
    assert recon["counter_delta_kwh_today"] == pytest.approx(61 * 10 / 60, abs=0.01)
    assert recon["counter_delta_reason"] is None


async def test_counter_reset_never_goes_negative(hass, setup_integration) -> None:
    """AC-3: a drop re-anchors, adds nothing; EV energy is not negative."""
    coordinator, start = await _setup(hass, setup_integration)
    values = dict.fromkeys(range(0, 30), "50")
    values.update(dict.fromkeys(range(30, 61), "0"))  # reset to zero
    _drive(hass, coordinator, start, 60, lambda m: values[m])
    recon = _today(coordinator, start)
    assert recon["counter_delta_kwh_today"] == 0.0
    assert recon["registered_kwh_today"] >= 0.0
    record = coordinator.store.get_or_create(start.date(), start.tzinfo)
    assert all(v is None or v >= 0 for v in record.ev)


async def test_missing_counter_leaves_registered_correct(
    hass, setup_integration
) -> None:
    """AC-4: no/unavailable counter: registered fine, delta unknown."""
    coordinator, start = await _setup(hass, setup_integration)
    _drive(hass, coordinator, start, 61, lambda m: None)
    recon = _today(coordinator, start)
    assert recon["registered_kwh_today"] == pytest.approx(3.0, abs=0.1)
    assert recon["counter_delta_kwh_today"] is None
    assert recon["counter_delta_reason"] == "no_reading_today"

    coordinator, start = await _setup(hass, setup_integration, counter=False)
    _drive(hass, coordinator, start, 61, lambda m: "7")
    recon = _today(coordinator, start)
    assert recon["counter_delta_kwh_today"] is None
    assert recon["counter_delta_reason"] == "energy_entity_unset"
    assert recon["registered_kwh_today"] == pytest.approx(3.0, abs=0.1)


async def test_counter_proof_delta_as_ev_would_break_ac2(
    hass, setup_integration
) -> None:
    """AC-5: feeding the counter delta into ev_kwh changes the base (goes red)."""
    coordinator, start = await _setup(hass, setup_integration)
    _drive(hass, coordinator, start, 61, lambda m: str(100 + m * 10 / 60))
    recon = _today(coordinator, start)
    integrated = recon["registered_kwh_today"]
    delta = recon["counter_delta_kwh_today"]
    assert quarter_base_kwh(5.0, integrated, True, None, ()) != pytest.approx(
        quarter_base_kwh(5.0, delta, True, None, ())
    )
    assert quarter_base_kwh(5.0, 3.0, True, None, ()) == pytest.approx(2.0)
    assert quarter_base_kwh(5.0, 3.0 + 3.0, True, None, ()) != pytest.approx(2.0)


def test_tracker_ignores_invalid_and_resets_per_day() -> None:
    from datetime import date

    tracker = EvCounterTracker()
    day = date(2026, 6, 2)
    assert tracker.delta_kwh(day) is None
    for value in (None, float("nan"), -1.0, True):
        tracker.add_reading(day, value)  # type: ignore[arg-type]
    assert tracker.delta_kwh(day) is None
    for value in (10.0, 12.0, 1.0, 3.0):
        tracker.add_reading(day, value)
    assert tracker.delta_kwh(day) == pytest.approx(4.0)
    assert tracker.delta_kwh(date(2026, 6, 3)) is None


async def test_reason_reconcile_calls_no_service(hass, setup_integration) -> None:
    """AC-4: reporting the reason never notifies or calls a service."""
    coordinator, start = await _setup(hass, setup_integration, counter=False)
    calls = async_mock_service(hass, "persistent_notification", "create")
    _drive(hass, coordinator, start, 5, lambda m: None)
    recon = _today(coordinator, start)
    assert recon["counter_delta_reason"] == "energy_entity_unset"
    assert calls == []


@pytest.mark.parametrize(
    ("entity", "delta", "reason"),
    [
        ("sensor.alphaess_today_s_energy_charge_battery", None, "energy_entity_unset"),
        (COUNTER, 1.0, None),
    ],
)
async def test_battery_counter_entity_is_not_read(
    hass, setup_integration, entity, delta, reason
) -> None:
    """#4270 site coordinator._sample: a rejected entity feeds no counter."""
    coordinator, start = await _setup(hass, setup_integration)
    coordinator.config = dataclasses.replace(
        coordinator.config, ev_energy_added_entity=entity
    )
    set_sensor(hass, EV_POWER, "3000", "W")
    set_sensor(hass, HOUSE_LOAD, "5000", "W")
    for minute in range(61):
        set_sensor(
            hass, entity, str(minute / 60), "kWh", state_class="total_increasing"
        )
        coordinator._sample(start + timedelta(minutes=minute))
    recon = _today(coordinator, start)
    assert recon["counter_delta_reason"] == reason
    if delta is None:
        assert recon["counter_delta_kwh_today"] is None
    else:
        assert recon["counter_delta_kwh_today"] == pytest.approx(delta, abs=0.05)
