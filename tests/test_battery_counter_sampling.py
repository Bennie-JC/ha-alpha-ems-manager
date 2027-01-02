"""Coordinator samples the inverter energy counters (#5701)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    SENSOR_BATTERY_TOTAL_CHARGE as CHARGE,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    SENSOR_BATTERY_TOTAL_DISCHARGE as DISCHARGE,
)
from custom_components.alpha_ems_manager.ems.insight.counter_samples import (
    CounterSamples,
)
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner


async def _coord(hass, mock_config_entry):
    entry = MockConfigEntry(
        domain=mock_config_entry.domain,
        title=mock_config_entry.title,
        data=mock_config_entry.data,
        options={},
        version=mock_config_entry.version,
        entry_id="counter-sample-entry",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def test_refresh_samples_both_counters_and_persists(
    hass, mock_config_entry
) -> None:  # AC-1, AC-3
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_set(CHARGE, "10.5")
    hass.states.async_set(DISCHARGE, "7.25")
    await coord._async_update_data()
    assert [v for _, v in coord.counter_samples.samples(CHARGE)] == [10.5]
    assert [v for _, v in coord.counter_samples.samples(DISCHARGE)] == [7.25]
    stored = coord.runtime_store.get("battery_counter_samples")
    restored = CounterSamples.from_dict(stored)
    assert restored.samples(CHARGE) == coord.counter_samples.samples(CHARGE)
    assert restored.samples(DISCHARGE) == coord.counter_samples.samples(DISCHARGE)


@pytest.mark.parametrize("bad", ["unavailable", "unknown", "abc", "-4"])
async def test_refresh_skips_unusable_states(hass, mock_config_entry, bad) -> None:
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_set(CHARGE, bad)
    await coord._async_update_data()
    assert coord.counter_samples.samples(CHARGE) == []


async def test_refresh_without_entities_is_quiet(
    hass, mock_config_entry, caplog
) -> None:  # AC-5
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_remove(CHARGE)
    hass.states.async_remove(DISCHARGE)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        coord._sample_battery_counters(coord.last_refresh_at + timedelta(minutes=1))
    assert coord.counter_samples.samples(CHARGE) == []
    assert not [r for r in caplog.records if "counter" in r.getMessage().lower()]


def _persist(coord, rows) -> None:
    buf = CounterSamples()
    for ts, value in rows:
        buf.add(CHARGE, ts, value)
        buf.add(DISCHARGE, ts, value / 2)
    coord.counter_samples = CounterSamples.from_dict(buf.to_dict())


async def test_first_sample_after_restart_anchors_new_quarter(
    hass, mock_config_entry
) -> None:  # AC-2
    coord = await _coord(hass, mock_config_entry)
    prev = datetime(2027, 1, 2, 11, 50, tzinfo=UTC)
    _persist(coord, [(prev, 10.0)])
    hass.states.async_set(CHARGE, "10.0")
    hass.states.async_set(DISCHARGE, "5.0")
    coord._sample_battery_counters(prev + timedelta(minutes=12))  # 12:02
    assert len(coord.counter_samples.samples(CHARGE)) == 2
    assert len(coord.counter_samples.samples(DISCHARGE)) == 2


async def test_shutdown_adds_sample_marks_dirty_and_flushes(
    hass, mock_config_entry
) -> None:  # AC-3
    coord = await _coord(hass, mock_config_entry)
    hass.states.async_set(CHARGE, "12.0")
    hass.states.async_set(DISCHARGE, "6.0")
    coord.counter_samples = CounterSamples()
    await coord.runtime_store.async_flush()
    with patch.object(
        coord.runtime_store, "async_flush", wraps=coord.runtime_store.async_flush
    ) as flush:
        await coord.async_shutdown_store()
    assert flush.await_count == 1
    assert [v for _, v in coord.counter_samples.samples(CHARGE)] == [12.0]
    stored = coord.runtime_store.get("battery_counter_samples")
    assert CounterSamples.from_dict(stored).samples(DISCHARGE)[0][1] == 6.0


async def test_shutdown_still_flushes_when_sampling_raises(
    hass, mock_config_entry
) -> None:  # AC-3
    coord = await _coord(hass, mock_config_entry)
    with (
        patch.object(coord, "_sample_battery_counters", side_effect=RuntimeError("x")),
        patch.object(coord.runtime_store, "async_flush", AsyncMock()) as flush,
    ):
        await coord.async_shutdown_store()
    flush.assert_awaited_once()


Q = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


async def _restart_quarter_fill(hass, coord, with_shutdown: bool):
    # Synthetic persisted buffer: one sample per counter 30 min before the quarter.
    _persist(coord, [(Q - timedelta(minutes=30), 100.0)])
    if with_shutdown:
        hass.states.async_set(CHARGE, "100.4")
        hass.states.async_set(DISCHARGE, "50.2")
        with patch(
            "custom_components.alpha_ems_manager.coordinator.dt_util.now",
            return_value=Q + timedelta(minutes=12),
        ):
            await coord.async_shutdown_store()
    hass.states.async_set(CHARGE, "100.8")
    hass.states.async_set(DISCHARGE, "50.4")
    coord._sample_battery_counters(Q + timedelta(minutes=16))
    return ShadowRunner._counter_fill(coord, Q, None)


async def test_restart_quarter_filled_with_shutdown_sample(
    hass, mock_config_entry
) -> None:  # AC-7
    """AC-4 (amended): persisted sample at quarter start minus 30 min.

    With the shutdown sample at plus 12 min the start bracket is 42 min (within
    the 45 min limit) and the end bracket is 4 min, so both directions are filled.
    """
    coord = await _coord(hass, mock_config_entry)
    fill = await _restart_quarter_fill(hass, coord, True)
    assert fill.charge_kwh is not None and fill.discharge_kwh is not None
    assert fill.charge_reason is None and fill.discharge_reason is None
    assert fill.charge_kwh > 0


async def test_restart_quarter_unavailable_without_shutdown_sample(
    hass, mock_config_entry
) -> None:
    """AC-5 (amended): same fixture without the shutdown sample.

    The start bracket runs from minus 30 min to the first post-restart sample at
    plus 16 min: 46 min, over the 45 min limit, so both directions are unavailable.
    """
    coord = await _coord(hass, mock_config_entry)
    fill = await _restart_quarter_fill(hass, coord, False)
    assert fill.charge_kwh is None and fill.discharge_kwh is None
    assert fill.charge_reason == "counter_unavailable"
    assert fill.discharge_reason == "counter_unavailable"
