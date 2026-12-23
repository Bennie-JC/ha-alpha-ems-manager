"""Issue #3277: an unreachable EV charger must not flood the log.

The read path (``_read_ev_power_w``) was already throttled. The emitters that
repeated once per refresh cycle were the charger *write* failures in
``ev_adapter`` and ``easee_write``, which logged a bare ``_LOGGER.warning`` on
every attempt while the charger entity was ``unavailable``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import easee_write, ev_adapter
from custom_components.alpha_ems_manager.const import (
    CONF_EV_POWER_ENTITY,
    LOG_THROTTLE_SECONDS,
)
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.ev_adapter import (
    EvAdapterState,
    async_write_ev,
    ev_capabilities,
)
from custom_components.alpha_ems_manager.log_throttle import ThrottledLogger
from custom_components.alpha_ems_manager.normalization import (
    PROBLEM_STATE_UNAVAILABLE,
)

from .conftest import EV_POWER, TEST_TIMEZONE, TZ, set_sensor

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=dt_util.UTC)
SWITCH = "switch.synthetic_charge"
NUMBER_A = "number.synthetic_current"
OPTIONS = {
    "ev_control_enabled": True,
    "ev_control_stage": "live",
    "ev_charge_switch_entity": SWITCH,
    "ev_current_number_entity": NUMBER_A,
}
CYCLES = 200


@pytest.fixture(autouse=True)
def _fresh_throttle(monkeypatch):
    """Isolate the module-level throttles and the retry sleep."""
    monkeypatch.setattr(ev_adapter, "_WRITE_LOG", ThrottledLogger(ev_adapter._LOGGER))
    monkeypatch.setattr(easee_write, "_WRITE_LOG", ThrottledLogger(easee_write._LOGGER))
    monkeypatch.setattr(ev_adapter, "RETRY_INTERVAL_S", 0.0)


def _hass(fail: bool) -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock(
        side_effect=ValueError("entity unavailable") if fail else None
    )
    hass.states.get = lambda eid: None
    return hass


def _cycle(hass, now):
    state = EvAdapterState()
    return asyncio.run(
        async_write_ev(
            hass,
            ev_capabilities(OPTIONS),
            EvIntent(True, 6900.0, 10.0, now),
            state,
            options=OPTIONS,
            now=now,
            control_mode="active",
        )
    )


def _ev_records(caplog, level=logging.WARNING):
    return [
        r
        for r in caplog.records
        if r.levelno >= level and "EV charger" in r.getMessage()
    ]


def test_unavailable_charger_write_failures_are_throttled(caplog):
    """AC-1/AC-2/AC-5: 200 failing cycles give one first line, no flood."""
    hass = _hass(fail=True)
    with (
        caplog.at_level(logging.WARNING),
        patch.object(dt_util, "utcnow", return_value=NOW),
    ):
        for _ in range(CYCLES):
            _cycle(hass, NOW)
    records = _ev_records(caplog)
    # Emitter: ev_adapter.py call() (not the throttled coordinator read path).
    assert 1 <= len(records) <= 2
    assert all(r.name.endswith("ev_adapter") for r in records)
    assert "failed" in records[0].getMessage()  # the first occurrence is logged


def test_summary_with_suppressed_count_after_the_window(caplog):
    hass = _hass(fail=True)
    later = NOW + timedelta(seconds=LOG_THROTTLE_SECONDS + 1)
    with caplog.at_level(logging.WARNING):
        with patch.object(dt_util, "utcnow", return_value=NOW):
            for _ in range(CYCLES):
                _cycle(hass, NOW)
        with patch.object(dt_util, "utcnow", return_value=later):
            for _ in range(CYCLES):
                _cycle(hass, later)
    records = _ev_records(caplog)
    assert len(records) == 2
    assert f"({CYCLES - 1} further occurrences suppressed)" in records[1].getMessage()


def test_flapping_charger_cannot_defeat_the_throttle(caplog):
    """AC-3: each recovery is one INFO line; warnings stay throttled."""
    bad, good = _hass(fail=True), _hass(fail=False)
    with (
        caplog.at_level(logging.INFO),
        patch.object(dt_util, "utcnow", return_value=NOW),
    ):
        for _ in range(50):
            _cycle(bad, NOW)
            _cycle(good, NOW)
    warnings = _ev_records(caplog, logging.WARNING)
    warnings = [r for r in warnings if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    infos = [r for r in _ev_records(caplog, logging.INFO) if r.levelno == logging.INFO]
    assert len(infos) == 50  # one line per state change back to working


def test_easee_limit_write_failures_are_throttled(caplog):
    """The second emitter: the Easee limit write, through its real entry point."""
    hass = MagicMock()
    hass.services.async_call = AsyncMock(side_effect=ValueError("unavailable"))
    easee_options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_charger_device": "synthetic-device-id",
    }

    async def read_limit():
        return None

    with (
        caplog.at_level(logging.WARNING),
        patch.object(dt_util, "utcnow", return_value=NOW),
    ):
        for _ in range(CYCLES):
            asyncio.run(
                easee_write.async_write_ev_limit(
                    hass,
                    EvIntent(True, 5520.0, 8.0, NOW),
                    easee_options,
                    control_mode="active",
                    state=easee_write.EvWriteState(),
                    read_limit=read_limit,
                    now=NOW,
                )
            )
    records = _ev_records(caplog)
    assert len(records) == 1
    assert hass.services.async_call.await_count == CYCLES


# -- the read path keeps its safety rule --------------------------------------


async def _setup(hass, mock_config_entry, source_entities, state):
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    set_sensor(hass, EV_POWER, state, "W", "power")
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data={**mock_config_entry.data, CONF_EV_POWER_ENTITY: EV_POWER},
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry.runtime_data


async def test_read_path_warns_once_and_never_learns_zero(
    hass, mock_config_entry, source_entities, caplog
):
    """AC-4: 200 unavailable reads, one warning, quarter flagged, no 0 W."""
    coordinator = await _setup(hass, mock_config_entry, source_entities, "unavailable")
    start = datetime(2026, 8, 17, 12, 0, tzinfo=TZ)
    with caplog.at_level(logging.WARNING):
        for _ in range(CYCLES):
            assert coordinator._read_ev_power_w() is None
        coordinator._accumulator.reset()
        coordinator._ev_accumulator.reset()
        for minute in range(17):
            coordinator._sample(start + timedelta(minutes=minute))
    warnings = [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and "EV charger entity" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert coordinator.invalid_ev_quarters >= 1
    assert coordinator.invalid_ev_quarters_by_reason.get(PROBLEM_STATE_UNAVAILABLE)
    record = coordinator.store.days.get(start.date())
    assert record is not None
    assert record.baseline_valid_count == 0


async def test_read_path_recovery_is_one_info_line(
    hass, mock_config_entry, source_entities, caplog
):
    coordinator = await _setup(hass, mock_config_entry, source_entities, "unavailable")
    coordinator._read_ev_power_w()
    set_sensor(hass, EV_POWER, 0, "W", "power")
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            coordinator._read_ev_power_w()
    lines = [r for r in caplog.records if "readable again" in r.getMessage()]
    assert len(lines) == 1
