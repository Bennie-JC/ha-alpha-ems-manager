"""Truth table for decide_hold_execution (synthetic values only)."""

from __future__ import annotations

import dataclasses
import pathlib

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.execution import hold_execution as m
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    HoldExecutionRecord,
    decide_hold_execution,
)

BASE = {
    "row_is_hold": True,
    "control_mode_active": True,
    "readback_fresh": True,
    "inverter_cutoff_known": True,
    "run_in_progress": False,
    "dispatch_foreign": False,
    "floor_percent": 20,
}


def _d(**kw):
    return decide_hold_execution(**{**BASE, **kw})


def test_not_a_hold():
    d = _d(row_is_hold=False)
    assert (d.write, d.decision, d.reason) == (False, "not_applicable", "not_a_hold")


def test_all_preconditions_still_never_write():
    # D-0387: emergency power unproven, no plain hold row is ever written.
    d = _d()
    assert (d.write, d.decision, d.reason) == (
        False,
        "model_self_consume",
        const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN,
    )
    assert d.reason == "financial_hold_disabled_eps_unproven"


@pytest.mark.parametrize(
    "override",
    [
        {},
        {"control_mode_active": False},
        {"readback_fresh": False},
        {"inverter_cutoff_known": False},
        {"dispatch_foreign": True},
        {"run_in_progress": True},
        {"floor_percent": None},
        {"floor_percent": 0},
        {"inverter_guards": True},
        {"dispatch_foreign": True, "run_in_progress": True, "inverter_guards": True},
    ],
)
def test_every_hold_row_models_self_consume_with_the_one_reason(override):
    d = _d(**override)
    assert (d.write, d.decision, d.reason) == (
        False,
        "model_self_consume",
        const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN,
    )


def test_an_active_outage_keeps_its_own_reason():
    d = _d(outage_active=True)
    assert (d.write, d.decision, d.reason) == (
        False,
        "model_self_consume",
        const.FLOOR_ENFORCE_OUTAGE,
    )


def test_a_non_hold_row_is_not_affected():
    d = _d(row_is_hold=False, control_mode_active=False, outage_active=True)
    assert (d.decision, d.reason) == ("not_applicable", m.REASON_NOT_A_HOLD)


def test_record_is_frozen():
    r = HoldExecutionRecord("2026-01-01T00:00:00+00:00", "write_hold", "written")
    assert (r.quarter_start, r.decision, r.reason) == (
        "2026-01-01T00:00:00+00:00",
        "write_hold",
        "written",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.decision = "x"  # type: ignore[misc]


def test_module_is_pure():
    src = pathlib.Path(m.__file__).read_text()
    for banned in ("homeassistant", "import time", "datetime", "open(", "asyncio"):
        assert banned not in src
