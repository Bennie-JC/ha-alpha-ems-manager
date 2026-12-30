"""Replay of the 28-12 stop transient through the real two-phase stop (D-0498).

Sequence: an own charge row (synthetic plan -1.9 kW) ran until SoC 100 %, the
next quarter is a hold, the stop comes one cycle late and the Dispatch Start
register still reads active. The stop is driven through the real
``_async_stop_dispatch`` with the option set explicitly; only the send site is a
recorder. Synthetic values only; the inverter cutoff is read from the rig.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_QUARTER_DECISION_HOLD,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    POST_STOP_PEAK_WINDOW_S,
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_GRID_POSITIVE_IS_IMPORT,
    STOP_SCOPE_ABORT,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.coordinator import DISPATCH_WRITE_STOP_ONLY
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_stop_wait_dispatch_inactive import (  # noqa: F401
    FULL_CLEANUP,
    PAST,
    REDUCED,
    STOP,
    _flat,
    _ids,
    _register,
    _rig,
    live_surface,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

SOC_ENTITY = "sensor.alphaess_battery_soc"
FULL_SOC = 100.0
PLAN_KW = -1.9  # synthetic charge row that ended at full SoC
BATTERY_ENTITY = "sensor.synthetic_battery_power"
GRID_ENTITY = "sensor.synthetic_grid_power"


async def _late_stop(coordinator, hass):
    """Stop the row one cycle late, at full SoC, in the hold quarter."""
    hass.states.async_set(SOC_ENTITY, str(FULL_SOC))
    _register(hass, "40500")
    coordinator._applied_setpoint_kw = PLAN_KW
    return await coordinator._async_stop_dispatch(
        PAST,
        read_snapshot(hass),
        EXECUTION_STOP_QUARTER_DECISION_HOLD,
        scope=STOP_SCOPE_ROW,
    )


def _cutoffs(sent):
    return [s.value for s in _flat(sent) if s.entity_id == DISPATCH_CUTOFF_SOC]


def _assert_cutoff_floor(coordinator, hass, sent, *, register_active):
    """AC-3 (amended by the manager on the issue): the cutoff floor.

    (a) While Dispatch Start reads active no cutoff write happens at all (only
    the dispatch stop), and every cutoff write in the sequence is at least the
    inverter cutoff. While active the floor checked here is max(SoC, inverter
    cutoff), which a write would have to meet; none is expected.
    (b) After Dispatch Start reads 0 the full cleanup writes exactly the resting
    cutoff ``_resting_cutoff(None)``; that may sit under SoC, which is the
    intended self-consumption state once the dispatch is inactive.
    """
    inverter = coordinator._resting_cutoff(None)
    soc = float(hass.states.get(SOC_ENTITY).state)
    floor = max(soc, inverter) if register_active else inverter
    assert all(value >= floor for value in _cutoffs(sent))


async def test_late_stop_with_lagging_register_waits_then_cleans_up(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-1, AC-2, AC-3 (a)+(b): no power or cutoff write until the register
    reads 0, then one full cleanup with exactly the resting cutoff."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)

    assert await _late_stop(coordinator, hass)

    assert sent == [STOP]
    written = _ids(_flat(sent))
    assert DISPATCH_POWER not in written and DISPATCH_CUTOFF_SOC not in written
    assert coordinator._pending_cleanup is not None

    for second in range(1, 4):  # the register keeps lagging
        await coordinator._async_pending_stop_cleanup(
            PAST + timedelta(seconds=second), read_snapshot(hass)
        )
    assert sent == [STOP]
    _assert_cutoff_floor(coordinator, hass, sent, register_active=True)

    _register(hass, "0")
    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=4), read_snapshot(hass)
    )

    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None
    assert coordinator.last_stop["cleanup_reason"] == "start_register_inactive"
    # AC-3 (b): the cutoff is written once, exactly the resting cutoff.
    assert _cutoffs(sent) == [coordinator._resting_cutoff(None)]
    _assert_cutoff_floor(coordinator, hass, sent, register_active=False)


async def test_register_active_until_deadline_ends_in_reduced_cleanup(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-5, AC-3 (a): the bounded wait ends in the reduced cleanup, no cutoff."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    await _late_stop(coordinator, hass)

    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=10), read_snapshot(hass)
    )

    assert sent == [STOP, REDUCED]
    written = _ids(_flat(sent))
    assert DISPATCH_POWER not in written and DISPATCH_CUTOFF_SOC not in written
    assert coordinator._pending_cleanup is None
    assert coordinator.last_stop["cleanup_reason"] == "start_register_timeout"
    _assert_cutoff_floor(coordinator, hass, sent, register_active=True)


async def test_option_off_writes_cutoff_and_power_at_once_unlike_the_replay(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """Counter-proof of the replay: the option off writes cutoff and power now."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=False)
    await _late_stop(coordinator, hass)

    assert sent == [STOP, FULL_CLEANUP]  # what the replay must never see
    assert _cutoffs(sent) == [coordinator._resting_cutoff()]


async def test_post_stop_peak_opened_by_the_real_stop_records_the_spike(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-4: incident-shaped samples after a stop through the two-phase path."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    coordinator.config = replace(
        coordinator.config,
        execution_post_stop_peak_shadow=True,
        battery_power_entity=BATTERY_ENTITY,
        battery_power_sign=SIGN_BATTERY_NEGATIVE_IS_CHARGE,
        grid_power_entity=GRID_ENTITY,
        grid_power_sign=SIGN_GRID_POSITIVE_IS_IMPORT,
    )
    coordinator.source_resolution = {}
    assert coordinator.post_stop_peak == []

    await _late_stop(coordinator, hass)

    assert sent == [STOP]
    assert coordinator._post_stop_pending is not None  # opened by the real stop
    assert coordinator._post_stop_pending["reason"] == (
        EXECUTION_STOP_QUARTER_DECISION_HOLD
    )

    for second in range(POST_STOP_PEAK_WINDOW_S + 5):
        if second < 3:  # still charging
            battery, grid = -2000.0, 2400.0
        elif second < 13:  # self-consumption: discharge and export
            battery, grid = 11000.0, -10000.0
        else:
            battery, grid = 0.0, 300.0
        hass.states.async_set(
            BATTERY_ENTITY, str(battery), {"unit_of_measurement": "W"}
        )
        hass.states.async_set(GRID_ENTITY, str(grid), {"unit_of_measurement": "W"})
        coordinator._note_post_stop_peak(PAST + timedelta(seconds=second))

    [record] = coordinator.post_stop_peak
    assert record["max_battery_discharge_w"] == pytest.approx(11000, abs=1)
    assert record["max_grid_export_w"] == pytest.approx(10000, abs=1)
    assert record["applied_kw_before"] == PLAN_KW
    assert record["flag"] == "post_stop_discharge_spike"
    assert coordinator._post_stop_pending is None


def _peak_config(coordinator):
    coordinator.config = replace(
        coordinator.config,
        execution_post_stop_peak_shadow=True,
        battery_power_entity=BATTERY_ENTITY,
        battery_power_sign=SIGN_BATTERY_NEGATIVE_IS_CHARGE,
        grid_power_entity=GRID_ENTITY,
        grid_power_sign=SIGN_GRID_POSITIVE_IS_IMPORT,
    )
    coordinator.source_resolution = {}


def _run_window(coordinator, hass, seconds):
    for second in range(seconds):
        battery, grid = (-2000.0, 2400.0) if second < 3 else (11000.0, -10000.0)
        if second >= 13:
            battery, grid = 0.0, 300.0
        hass.states.async_set(
            BATTERY_ENTITY, str(battery), {"unit_of_measurement": "W"}
        )
        hass.states.async_set(GRID_ENTITY, str(grid), {"unit_of_measurement": "W"})
        coordinator._note_post_stop_peak(PAST + timedelta(seconds=second))


async def test_full_cleanup_after_the_window_stamps_the_closed_record(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-3/AC-4/AC-7: new fields, cleanup stamped after the window closed."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _peak_config(coordinator)
    hass.states.async_set(BATTERY_ENTITY, "-2300", {"unit_of_measurement": "W"})
    hass.states.async_set(GRID_ENTITY, "2400", {"unit_of_measurement": "W"})
    await _late_stop(coordinator, hass)
    pending = coordinator._post_stop_pending
    assert pending["stop_kind"] == "quarter_decision"
    assert pending["battery_w_at_stop"] == -2300.0
    assert pending["grid_w_at_stop"] == 2400.0

    _run_window(coordinator, hass, POST_STOP_PEAK_WINDOW_S + 5)
    [record] = coordinator.post_stop_peak
    assert record["seconds_stop_to_cleanup"] is None
    assert record["seconds_stop_to_peak"] == record["t_max_discharge_s"]
    assert record["flag"] == "post_stop_discharge_spike"

    _register(hass, "0")
    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=POST_STOP_PEAK_WINDOW_S + 30), read_snapshot(hass)
    )
    assert sent == [STOP, FULL_CLEANUP]
    [record] = coordinator.post_stop_peak
    assert record["seconds_stop_to_cleanup"] == POST_STOP_PEAK_WINDOW_S + 30
    assert record["cleanup_kind"] == "full"


async def test_reduced_cleanup_stamps_cleanup_kind_reduced(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-4/AC-7: the deadline timeout stamps ``reduced``, still no extra write."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _peak_config(coordinator)
    await _late_stop(coordinator, hass)
    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=10), read_snapshot(hass)
    )
    assert sent == [STOP, REDUCED]
    pending = coordinator._post_stop_pending  # window still open
    assert pending["seconds_stop_to_cleanup"] == 10.0
    assert pending["cleanup_kind"] == "reduced"


async def test_immediate_full_cleanup_stamps_zero_seconds(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-4: the register already reads inactive, so the cleanup is immediate."""
    coordinator, _sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _peak_config(coordinator)
    coordinator.config = replace(
        coordinator.config, execution_stop_wait_dispatch_inactive=False
    )
    await _late_stop(coordinator, hass)
    pending = coordinator._post_stop_pending
    assert pending["seconds_stop_to_cleanup"] == 0.0
    assert pending["cleanup_kind"] == "full"


async def test_deadman_stop_records_kind_and_no_write(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """AC-6/AC-7: dead-man stop with abort scope writes nothing; reset stamps 0."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    _peak_config(coordinator)
    hass.states.async_set(BATTERY_ENTITY, "-2300", {"unit_of_measurement": "W"})
    hass.states.async_set(GRID_ENTITY, "2400", {"unit_of_measurement": "W"})
    coordinator._note_stop(
        PAST,
        EXECUTION_STOP_TIMER_NOT_REFRESHED,
        STOP_SCOPE_ABORT,
        DISPATCH_WRITE_STOP_ONLY,
    )
    assert sent == []
    _run_window(coordinator, hass, POST_STOP_PEAK_WINDOW_S + 1)
    coordinator._stamp_post_stop_cleanup(PAST, PAST, "full")
    [record] = coordinator.post_stop_peak
    assert record["stop_kind"] == "deadman_expiry"
    assert record["battery_w_at_stop"] == -2300.0
    assert record["grid_w_at_stop"] == 2400.0
    assert record["seconds_stop_to_cleanup"] == 0.0
    assert sent == []
