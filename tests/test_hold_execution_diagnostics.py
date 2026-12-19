"""Executed explicit hold quarters in the diagnostics (#2718). Synthetic data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import _hold_execution_block
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_WRITE_HOLD,
    HOLD_EXECUTION_KEEP,
    HOLD_HELD_MAX_ABS_W,
    HoldExecutionRecord,
    HoldQuarterLog,
    hold_is_held,
)
from custom_components.alpha_ems_manager.ems.execution.translate import ACTION_HOLD
from custom_components.alpha_ems_manager.ems_plan_view import iso_utc
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

FIELDS = {
    "quarter_start",
    "written_mode",
    "written_power_w",
    "written_cutoff_pct",
    "readback_battery_power_w",
    "soc_start_pct",
    "soc_end_pct",
    "held",
}


def _q(i: int) -> str:
    return f"2030-01-01T{i // 4 % 24:02d}:{i % 4 * 15:02d}:00+00:00"


def test_entry_has_all_fields_and_means_the_readbacks() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=100, soc_pct=50)
    log.observe(_q(0), written_cutoff_pct=12, power_w=-50, soc_pct=49)
    log.observe(None)
    (entry,) = log.as_list()
    assert set(entry) == FIELDS
    assert entry["written_mode"] == 2
    assert entry["written_power_w"] == 0
    assert entry["written_cutoff_pct"] == 12
    assert entry["readback_battery_power_w"] == 25
    assert (entry["soc_start_pct"], entry["soc_end_pct"]) == (50, 49)
    assert entry["held"] is True


def test_entry_records_the_mode_actually_written() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=1500, soc_pct=50, mode=1)
    log.observe(None)
    (entry,) = log.as_list()
    assert set(entry) == FIELDS
    assert entry["written_mode"] == 1
    assert entry["written_power_w"] == 0
    assert entry["held"] is True  # charging from PV under mode 1 is held


def test_quarter_change_closes_the_entry() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=50)
    log.observe(_q(1), written_cutoff_pct=12, power_w=0, soc_pct=50)
    assert [e["quarter_start"] for e in log.as_list()] == [_q(0)]


def test_buffer_keeps_96_and_drops_the_oldest() -> None:
    log = HoldQuarterLog()
    for i in range(HOLD_EXECUTION_KEEP + 5):
        log.observe(_q(i), written_cutoff_pct=12, power_w=0, soc_pct=50)
    log.observe(None)
    rows = log.as_list()
    assert len(rows) == 96
    assert rows[0]["quarter_start"] == _q(5)
    assert rows[-1]["quarter_start"] == _q(100)


@pytest.mark.parametrize(
    ("watts", "held"),
    [(300, True), (-300, True), (301, False), (-301, False), (0, True), (None, None)],
)
def test_held_boundary(watts, held) -> None:
    assert HOLD_HELD_MAX_ABS_W == 300
    assert hold_is_held(watts) is held


def test_missing_readback_is_null_never_derived() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=None, soc_pct=None)
    log.observe(None)
    (entry,) = log.as_list()
    assert entry["readback_battery_power_w"] is None
    assert entry["held"] is None
    assert entry["soc_start_pct"] is None


def _coordinator(*, power: float | None, claim: bool = True) -> SimpleNamespace:
    coord = object.__new__(AlphaEmsCoordinator)
    coord.hold_quarter_log = HoldQuarterLog()
    coord._floor_hold = (15, None) if claim else None
    coord.config = SimpleNamespace(
        battery_power_entity="sensor.x", battery_power_sign="negative_is_charge"
    )
    coord._read_power = MagicMock(return_value=power)
    coord._read_soc_percent = MagicMock(return_value=40.0)
    coord.async_update_listeners = MagicMock()
    return coord


def _rec(q: str, decision: str = DECISION_WRITE_HOLD) -> HoldExecutionRecord:
    return HoldExecutionRecord(quarter_start=q, decision=decision, reason="r")


def test_coordinator_feeds_log_and_diagnostics_block() -> None:
    coord = _coordinator(power=-200.0)  # negative is charge: charging 200 W
    coord._observe_hold_execution(_rec(_q(0)))
    coord._observe_hold_execution(None)
    block = _hold_execution_block(coord)
    (entry,) = block["quarters"]
    assert entry["readback_battery_power_w"] == 200.0
    assert entry["written_cutoff_pct"] == 15
    assert entry["soc_end_pct"] == 40.0
    assert entry["held"] is True


_NOW = datetime(2026, 12, 19, 10, 20, tzinfo=UTC)
_RUNNING = "2026-12-19T10:15:00+00:00"


def _pin_clock(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.diagnostics.dt_util.utcnow",
        lambda: _NOW,
    )


def test_current_shows_the_record_of_the_running_quarter(monkeypatch) -> None:
    _pin_clock(monkeypatch)
    rec = HoldExecutionRecord(_RUNNING, "model_self_consume", "no_readback")
    coord = SimpleNamespace(
        hold_quarter_log=HoldQuarterLog(), hold_execution_record=rec
    )
    block = _hold_execution_block(coord)
    assert block["current"] == {
        "quarter_start": _RUNNING,
        "decision": "model_self_consume",
        "reason": "no_readback",
    }
    assert block["quarters"] == []


def test_current_is_none_without_a_record(monkeypatch) -> None:
    _pin_clock(monkeypatch)
    coord = SimpleNamespace(
        hold_quarter_log=HoldQuarterLog(), hold_execution_record=None
    )
    assert _hold_execution_block(coord)["current"] is None
    assert _hold_execution_block(SimpleNamespace())["current"] is None


def test_current_is_none_for_a_stale_record(monkeypatch) -> None:
    _pin_clock(monkeypatch)
    rec = HoldExecutionRecord("2026-12-19T10:00:00+00:00", "model_self_consume", "r")
    coord = SimpleNamespace(
        hold_quarter_log=HoldQuarterLog(), hold_execution_record=rec
    )
    assert _hold_execution_block(coord)["current"] is None


def test_coordinator_ignores_hold_that_was_not_written() -> None:
    not_written = _coordinator(power=0.0, claim=False)
    not_written._observe_hold_execution(_rec(_q(0)))
    not_written._observe_hold_execution(None)
    modelled = _coordinator(power=0.0)
    modelled._observe_hold_execution(_rec(_q(0), "model_self_consume"))
    modelled._observe_hold_execution(None)
    assert _hold_execution_block(not_written) == {"quarters": [], "current": None}
    assert _hold_execution_block(modelled) == {"quarters": [], "current": None}


def _tick_coordinator(*, row_is_hold: bool, start: datetime, power: float | None):
    """A coordinator whose real ``_refresh_explicit_hold_row`` runs (synthetic)."""
    coord = _coordinator(power=power)
    coord.ems_live = SimpleNamespace(
        source=SOURCE_LP,
        current_row_action=ACTION_HOLD if row_is_hold else "self_consume",
        current_row_start=start,
    )
    coord._hold_preconditions = MagicMock(
        return_value={
            "control_mode_active": True,
            "readback_fresh": True,
            "inverter_cutoff_known": True,
            "run_in_progress": False,
            "dispatch_foreign": False,
            "floor_percent": 15,
        }
    )
    return coord


def test_refresh_explicit_hold_row_logs_no_executed_quarter_and_names_the_reason() -> (
    None
):
    # D-0387: an explicit hold row is never executed, so the executed-hold log
    # stays empty and the record carries the disabled reason.
    q0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    coord = _tick_coordinator(row_is_hold=True, start=q0, power=-100.0)
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=1), None)
    assert coord.hold_execution_record.reason == (
        "financial_hold_disabled_eps_unproven"
    )
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=2), None)
    coord.ems_live.current_row_action = "self_consume"
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=16), None)
    assert _hold_execution_block(coord) == {"quarters": [], "current": None}


def test_refresh_explicit_hold_row_closes_on_quarter_change() -> None:
    q0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    q1 = q0 + timedelta(minutes=15)
    coord = _tick_coordinator(row_is_hold=True, start=q0, power=500.0)
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=1), None)
    coord.ems_live.current_row_start = q1
    coord._refresh_explicit_hold_row(q1 + timedelta(minutes=1), None)
    assert coord.hold_quarter_log.as_list() == []
    assert coord.hold_execution_record.quarter_start == iso_utc(q1)
    # Never a hold row: nothing is recorded.
    idle = _tick_coordinator(row_is_hold=False, start=q0, power=0.0)
    idle._refresh_explicit_hold_row(q0 + timedelta(minutes=1), None)
    idle._refresh_explicit_hold_row(q0 + timedelta(minutes=20), None)
    assert idle.hold_quarter_log.as_list() == []


def test_quarter_change_closes_with_the_opening_soc_of_the_next_quarter() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=50)
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=49)
    log.observe(_q(1), written_cutoff_pct=12, power_w=0, soc_pct=47)
    log.observe(None)
    first, second = log.as_list()
    assert (first["soc_start_pct"], first["soc_end_pct"]) == (50, 47)
    assert (second["soc_start_pct"], second["soc_end_pct"]) == (47, 47)


def test_hold_end_keeps_the_last_soc_in_the_quarter() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=50)
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=48)
    log.observe(None, soc_pct=30)
    (entry,) = log.as_list()
    assert entry["soc_end_pct"] == 48


def test_opening_tick_without_soc_keeps_the_last_soc_in_the_quarter() -> None:
    log = HoldQuarterLog()
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=50)
    log.observe(_q(0), written_cutoff_pct=12, power_w=0, soc_pct=48)
    log.observe(_q(1), written_cutoff_pct=12, power_w=0, soc_pct=None)
    (entry,) = log.as_list()
    assert entry["soc_end_pct"] == 48


def test_unchanged_identity_and_early_return_do_not_notify() -> None:
    q0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    coord = _tick_coordinator(row_is_hold=True, start=q0, power=0.0)
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=1), None)
    assert coord.async_update_listeners.call_count == 1  # None -> record
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=2), None)
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=3), None)
    assert coord.async_update_listeners.call_count == 1
    # Early return: the row just ended, the flag is kept, the record untouched.
    coord._outage_confirmed = False
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=15, seconds=10), None)
    assert coord.async_update_listeners.call_count == 1
    assert coord.hold_execution_record is not None
    # Not a hold and no record: None -> None does not notify either.
    idle = _tick_coordinator(row_is_hold=False, start=q0, power=0.0)
    idle._hold_execution_record = None
    idle._refresh_explicit_hold_row(q0 + timedelta(minutes=1), None)
    idle.async_update_listeners.assert_not_called()


def test_one_change_notifies_exactly_once() -> None:
    q0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    coord = _tick_coordinator(row_is_hold=True, start=q0, power=0.0)
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=1), None)
    assert coord.async_update_listeners.call_count == 1
    # The decision never changes inside a quarter any more: no call.
    coord._hold_preconditions.return_value["readback_fresh"] = False
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=2), None)
    assert coord.async_update_listeners.call_count == 1
    # A new quarter replaces the record: one more call.
    coord.ems_live.current_row_start = q0 + timedelta(minutes=15)
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=16), None)
    assert coord.async_update_listeners.call_count == 2
    # Record cleared to None: one more call.
    coord.ems_live.current_row_action = "self_consume"
    coord._refresh_explicit_hold_row(q0 + timedelta(minutes=3), None)
    assert coord.async_update_listeners.call_count == 3
