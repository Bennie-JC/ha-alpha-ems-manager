"""The charger limit read-back source and the gate it closes (synthetic ids only)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import ev_write_evidence
from custom_components.alpha_ems_manager.easee_write import EvWriteState
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.ev_adapter import (
    READBACK_OK,
    READBACK_UNAVAILABLE,
    ev_readback_status,
    ev_write_allowed,
)

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
CHARGER = "sensor.synthetic_charger"
READBACK = "sensor.synthetic_limit"
KEYS = ("current_p1", "current_p2", "current_p3")


def _coord(options, states):
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.hass = MagicMock()
    coord.hass.services.async_call = AsyncMock()
    coord.hass.states.get = lambda eid: states.get(eid)
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.control_mode = "active"
    return coord


def _attrs(value):
    return SimpleNamespace(state="on", attributes={"current": value})


def _legacy(a, b, c):
    return SimpleNamespace(
        state="on", attributes=dict(zip(KEYS, (a, b, c), strict=True))
    )


def _live(**extra):
    return {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "ev_charger_device": "synthetic-device-id",
        "ev_charger_entity": CHARGER,
        **extra,
    }


def _read(coord):
    return asyncio.run(ems_runner._read_ev_limit(coord))


def test_readback_entity_attributes_are_returned():  # AC-1
    states = {READBACK: _attrs(6), CHARGER: _attrs(1)}
    coord = _coord(_live(ev_limit_readback_entity=READBACK), states)
    assert _read(coord) == 6.0


def test_readback_entity_numeric_state_is_the_single_value():  # AC-1
    states = {READBACK: SimpleNamespace(state="10", attributes={})}
    coord = _coord(_live(ev_limit_readback_entity=READBACK), states)
    assert _read(coord) == 10.0


def test_legacy_three_phase_readback_counts_as_its_maximum():
    coord = _coord(
        _live(ev_limit_readback_entity=READBACK), {READBACK: _legacy(6, 7, 8)}
    )
    assert _read(coord) == 8.0


def test_unusable_readback_entity_falls_back_to_the_charger():
    states = {
        READBACK: SimpleNamespace(state="unavailable", attributes={}),
        CHARGER: _attrs(1),
    }
    coord = _coord(_live(ev_limit_readback_entity=READBACK), states)
    assert _read(coord) == 1.0


def test_option_unset_reads_the_charger_attributes_unchanged():  # AC-2
    coord = _coord(_live(), {CHARGER: _attrs(4)})
    assert _read(coord) == 4.0


def test_charger_numeric_state_is_not_taken_as_a_limit():
    coord = _coord(_live(), {CHARGER: SimpleNamespace(state="12", attributes={})})
    assert _read(coord) is None


def test_status_helper():
    assert ev_readback_status(1.0) == READBACK_OK
    assert ev_readback_status(None) == READBACK_UNAVAILABLE


def _runner():
    runner = ems_runner.ShadowRunner()
    runner.ev_plan = ems_runner.EvDevicePlan(
        EvIntent(True, 6900.0, 10.0, NOW), 2.0, 2000.0, None, 1
    )
    return runner


def test_diagnostics_show_readback_unavailable():  # AC-3
    coord = _coord(_live(), {})
    block = _runner().ev_shadow_diagnostics(coord)
    assert block["limit_readback"] == READBACK_UNAVAILABLE


def test_diagnostics_show_readback_ok_with_a_source():
    coord = _coord(_live(ev_limit_readback_entity=READBACK), {READBACK: _attrs(6)})
    assert _runner().ev_shadow_diagnostics(coord)["limit_readback"] == READBACK_OK


def test_diagnostics_readback_not_evaluated_in_shadow():
    coord = _coord(_live(ev_control_stage="shadow"), {})
    assert _runner().ev_shadow_diagnostics(coord)["limit_readback"] is None


def test_gate_closed_without_readback_even_when_live_and_permitted():  # AC-4
    options = _live()
    assert ev_write_allowed(options) is True
    assert ev_write_allowed(options, READBACK_UNAVAILABLE) is False
    assert ev_write_allowed(options, READBACK_OK) is True


def test_runner_does_not_write_without_readback_and_counts_the_block():  # AC-4
    coord = _coord(_live(), {})
    runner = _runner()
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_not_called()
    assert runner.write_attempts_blocked == 1
    assert runner.ev_write.last_result.detail == "ev_shadow"


def test_runner_writes_with_a_readback_source():
    coord = _coord(_live(ev_limit_readback_entity=READBACK), {READBACK: _attrs(10)})
    runner = _runner()
    asyncio.run(runner._write_ev(coord))
    coord.hass.services.async_call.assert_called()


def test_default_stage_stays_shadow():  # AC-6
    assert ev_write_allowed({}) is False


def test_evidence_counters_survive_snapshot_restore():
    state = EvWriteState()
    state.last_written, state.written_at = 10.0, NOW
    state.record_write(10.0, NOW)
    state.record_write(18.0, NOW)
    fresh = EvWriteState()
    # The limit entry is expired after a long stop; the counters still restore.
    assert fresh.restore(state.snapshot(), NOW + timedelta(hours=5)) is False
    assert (fresh.max_written, fresh.writes_over_limit) == (18.0, 1)
    assert EvWriteState().snapshot() == {}
    bad = EvWriteState()
    bad.restore({"max_written": "x", "writes_over_limit": 2}, NOW)
    assert (bad.max_written, bad.writes_over_limit) == (None, 0)


def test_diagnostics_show_the_evidence_counters():
    state = EvWriteState()
    state.last_written, state.written_at = 10.0, NOW
    state.record_write(10.0, NOW)
    state.last_readback, state.readback_at = 10.0, NOW
    block = ev_write_evidence(state, NOW + timedelta(minutes=12))
    assert block["max_written_a"] == 10.0
    assert block["writes_over_16a"] == 0
    assert block["last_written_a"] == 10.0
    assert block["last_readback_a"] == 10.0
    assert block["readback_matches_write"] is True
    assert block["ttl_age_min"] == 12.0
    state.last_readback = 7.0
    assert ev_write_evidence(state, NOW)["readback_matches_write"] is False
    empty = ev_write_evidence(EvWriteState(), NOW)
    assert empty["ttl_age_min"] is None and empty["readback_matches_write"] is None


def test_a_real_write_records_the_readback_and_the_counters():
    runner = _runner()
    coord = _coord(_live(ev_limit_readback_entity=READBACK), {READBACK: _attrs(10)})
    asyncio.run(runner._write_ev(coord))
    state = runner.ev_write
    assert state.max_written == 10.0 and state.writes_over_limit == 0
    assert state.last_readback == 10.0 and state.readback_at is not None


def test_gate_stays_closed_blind_without_the_option_and_opens_with_it():  # #5735
    coord = _coord(_live(), {})
    assert _runner().ev_shadow_diagnostics(coord)["limit_readback"] == (
        READBACK_UNAVAILABLE
    )
    assert ems_runner._ev_readback_none(coord) is True
    # A configured source that cannot be read is not "no source".
    configured = _coord(_live(ev_limit_readback_entity=READBACK), {})
    assert ems_runner._ev_readback_none(configured) is False
