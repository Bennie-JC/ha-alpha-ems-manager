"""Truth table for decide_lp_floor_hold (synthetic numbers only)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.execution import lp_floor_hold as m
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    LpHoldDecision,
    decide_lp_floor_hold,
)

BASE = {
    "lp_steering": True,
    "commanded_battery_kw": 0.0,
    "soc_percent": 20.0,
    "wanted_floor_percent": 20,
    "run_in_progress": False,
    "dispatch_foreign": False,
}


def _d(**kw):
    return decide_lp_floor_hold(**{**BASE, **kw})


def test_epsilon_value():
    assert m.HOLD_EPSILON_KW == 0.01


def test_write_at_floor():
    assert _d() == LpHoldDecision(True, "write_hold")


def test_write_below_floor():
    assert _d(soc_percent=15.0).write is True


@pytest.mark.parametrize("kw", [0.0, 0.01, -0.01])
def test_hold_boundaries(kw):
    assert _d(commanded_battery_kw=kw).write is True


@pytest.mark.parametrize("kw", [0.02, -0.02, 3.0, -3.0])
def test_not_hold(kw):
    assert _d(commanded_battery_kw=kw) == LpHoldDecision(False, "step_not_hold")


def test_above_floor():
    assert _d(soc_percent=20.5) == LpHoldDecision(False, "above_floor")


def test_no_floor():
    assert _d(wanted_floor_percent=None) == LpHoldDecision(
        False, "no_floor_or_readback"
    )


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"lp_steering": False}, "lp_not_steering"),
        ({"run_in_progress": True}, "run_in_progress"),
        ({"dispatch_foreign": True}, "dispatch_foreign"),
        ({"soc_percent": None}, "no_soc"),
    ],
)
def test_other_blockers(kw, reason):
    assert _d(**kw) == LpHoldDecision(False, reason)


def test_decision_frozen():
    with pytest.raises(AttributeError):
        _d().write = False  # type: ignore[misc]


# --- #2113: a step the quarter decision does not execute is a hold -----------


def test_a_tiny_step_the_decision_does_not_execute_writes_the_hold():
    # A 0.064 kW LP charge step below the minimum delivery executes 0.0.
    decision = _d(
        commanded_battery_kw=0.064,
        executed_battery_kw=0.0,
        soc_percent=21.0,
        wanted_floor_percent=23,
    )
    assert decision == LpHoldDecision(True, "write_hold")


@pytest.mark.parametrize("executed", [None, 0.064, 3.0])
def test_an_executed_or_unknown_step_still_blocks_the_hold(executed):
    decision = _d(
        commanded_battery_kw=0.064,
        executed_battery_kw=executed,
        soc_percent=21.0,
        wanted_floor_percent=23,
    )
    assert decision == LpHoldDecision(False, "step_not_hold")


def test_a_non_executed_step_above_the_floor_writes_nothing():
    decision = _d(
        commanded_battery_kw=0.064,
        executed_battery_kw=0.0,
        soc_percent=24.0,
        wanted_floor_percent=23,
    )
    assert decision == LpHoldDecision(False, "above_floor")


# --- #2113: only a running own dispatch (read back) blocks the hold ----------


@pytest.mark.parametrize("commanded", [0.0, 3.0, -3.0])
@pytest.mark.parametrize("running", [3.0, -3.0])
def test_a_running_own_charge_or_discharge_blocks_the_hold(commanded, running):
    decision = _d(
        commanded_battery_kw=commanded,
        executed_battery_kw=running,
        soc_percent=21.0,
        wanted_floor_percent=23,
    )
    assert decision == LpHoldDecision(False, "step_not_hold")


@pytest.mark.parametrize("commanded", [3.0, -3.0])
def test_a_planned_step_with_nothing_running_writes_the_hold(commanded):
    # The decision charges, but its start was refused: nothing runs.
    decision = _d(
        commanded_battery_kw=commanded,
        executed_battery_kw=0.0,
        soc_percent=21.0,
        wanted_floor_percent=23,
    )
    assert decision == LpHoldDecision(True, "write_hold")


@pytest.mark.parametrize(
    ("soc", "write", "reason"),
    [
        (19.0, True, "write_hold_unknown_command"),
        (20.0, True, "write_hold_unknown_command"),
        (22.0, True, "write_hold_unknown_command"),
        (22.1, False, "above_floor"),
    ],
)
def test_unknown_command_uses_the_rearm_margin(soc, write, reason):
    d = _d(commanded_battery_kw=None, soc_percent=soc, rearm_margin_percent=2.0)
    assert d == LpHoldDecision(write, reason)


def test_unknown_command_without_margin_uses_the_floor():
    assert _d(commanded_battery_kw=None, soc_percent=20.5).reason == "above_floor"
    assert _d(commanded_battery_kw=None, soc_percent=20.0).write is True


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"wanted_floor_percent": None}, "no_floor_or_readback"),
        ({"soc_percent": None}, "no_soc"),
        ({"lp_steering": False}, "lp_not_steering"),
        ({"run_in_progress": True}, "run_in_progress"),
        ({"dispatch_foreign": True}, "dispatch_foreign"),
        ({"executed_battery_kw": 3.0}, "step_not_hold"),
    ],
)
def test_unknown_command_keeps_the_other_refusals(kw, reason):
    d = _d(commanded_battery_kw=None, rearm_margin_percent=2.0, **kw)
    assert d == LpHoldDecision(False, reason)


@pytest.mark.parametrize("cmd", [3.0, -3.0])
def test_known_charge_or_discharge_inside_the_margin_writes_no_hold(cmd):
    # A planned charge/discharge keeps the plain floor: the margin never lets
    # the hold suppress it above the bare floor.
    d = _d(
        commanded_battery_kw=cmd,
        soc_percent=22.0,
        rearm_margin_percent=4.0,
        executed_battery_kw=0.0,
    )
    assert d == LpHoldDecision(False, "above_floor")
    d = _d(
        commanded_battery_kw=cmd,
        soc_percent=20.5,
        rearm_margin_percent=4.0,
        executed_battery_kw=0.0,
    )
    assert d == LpHoldDecision(False, "above_floor")
    # At or below the bare floor the hold is still written (#2113).
    for soc in (20.0, 18.0):
        d = _d(
            commanded_battery_kw=cmd,
            soc_percent=soc,
            rearm_margin_percent=4.0,
            executed_battery_kw=0.0,
        )
        assert d == LpHoldDecision(True, "write_hold")


@pytest.mark.parametrize("cmd", [0.0, 0.01, -0.01])
def test_known_hold_command_inside_the_margin_writes_the_hold(cmd):
    inside = _d(commanded_battery_kw=cmd, soc_percent=24.0, rearm_margin_percent=4.0)
    assert inside == LpHoldDecision(True, "write_hold")
    above = _d(commanded_battery_kw=cmd, soc_percent=24.1, rearm_margin_percent=4.0)
    assert above == LpHoldDecision(False, "above_floor")


# --- #2950: the hold floor is the rounded write floor plus the rearm margin ---------


@pytest.mark.parametrize("discharge_floor", [None, 30.0, 35.0])
def test_hold_is_written_up_to_rounded_write_floor_plus_margin(discharge_floor):
    from custom_components.alpha_ems_manager.battery import BatteryReserve

    reserve = BatteryReserve(
        configured_min_soc_percent=15.0,
        effective_min_soc_percent=15.0,
        source="reserve",
        discharge_floor_percent=discharge_floor,
    )
    floor = reserve.rounded_write_floor_percent
    margin = m.FLOOR_HOLD_REARM_MARGIN_PERCENT
    at_edge = _d(
        wanted_floor_percent=floor,
        soc_percent=floor + margin,
        commanded_battery_kw=0.0,
        rearm_margin_percent=margin,
    )
    above = _d(
        wanted_floor_percent=floor,
        soc_percent=floor + margin + 0.1,
        commanded_battery_kw=0.0,
        rearm_margin_percent=margin,
    )
    assert at_edge.write is True
    assert above.write is False
