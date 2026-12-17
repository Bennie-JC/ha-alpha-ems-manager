"""Executed explicit hold quarters in the diagnostics (#2718). Synthetic data."""

from __future__ import annotations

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


def test_coordinator_ignores_hold_that_was_not_written() -> None:
    not_written = _coordinator(power=0.0, claim=False)
    not_written._observe_hold_execution(_rec(_q(0)))
    not_written._observe_hold_execution(None)
    modelled = _coordinator(power=0.0)
    modelled._observe_hold_execution(_rec(_q(0), "model_self_consume"))
    modelled._observe_hold_execution(None)
    assert _hold_execution_block(not_written) == {"quarters": []}
    assert _hold_execution_block(modelled) == {"quarters": []}
