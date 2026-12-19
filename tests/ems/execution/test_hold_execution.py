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


def test_all_preconditions_write():
    d = _d()
    assert (d.write, d.decision, d.reason) == (
        True,
        "write_hold",
        const.FLOOR_ENFORCE_WRITTEN,
    )


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"control_mode_active": False}, const.FLOOR_ENFORCE_NOT_LIVE),
        ({"readback_fresh": False}, const.FLOOR_ENFORCE_NO_READBACK),
        ({"inverter_cutoff_known": False}, const.FLOOR_ENFORCE_NO_READBACK),
        ({"dispatch_foreign": True}, const.FLOOR_ENFORCE_NOT_OWNED),
        ({"run_in_progress": True}, const.FLOOR_ENFORCE_BUSY),
        ({"floor_percent": None}, const.FLOOR_ENFORCE_NO_FLOOR),
        ({"floor_percent": 0}, const.FLOOR_ENFORCE_NO_FLOOR),
    ],
)
def test_failing_precondition_models_self_consume(override, reason):
    d = _d(**override)
    assert (d.write, d.decision, d.reason) == (False, "model_self_consume", reason)


def test_reasons_are_distinct_per_precondition():
    reasons = {
        _d(control_mode_active=False).reason,
        _d(readback_fresh=False).reason,
        _d(dispatch_foreign=True).reason,
        _d(run_in_progress=True).reason,
        _d(floor_percent=None).reason,
    }
    assert len(reasons) == 5


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        (
            {"control_mode_active": False, "readback_fresh": False},
            const.FLOOR_ENFORCE_NOT_LIVE,
        ),
        (
            {"readback_fresh": False, "dispatch_foreign": True},
            const.FLOOR_ENFORCE_NO_READBACK,
        ),
        (
            {"inverter_cutoff_known": False, "dispatch_foreign": True},
            const.FLOOR_ENFORCE_NO_READBACK,
        ),
        (
            {"dispatch_foreign": True, "run_in_progress": True},
            const.FLOOR_ENFORCE_NOT_OWNED,
        ),
        (
            {"run_in_progress": True, "floor_percent": None},
            const.FLOOR_ENFORCE_BUSY,
        ),
        (
            {"row_is_hold": False, "control_mode_active": False},
            m.REASON_NOT_A_HOLD,
        ),
    ],
)
def test_evaluation_order(override, reason):
    assert _d(**override).reason == reason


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


def test_inverter_guard_models_self_consume_before_not_owned() -> None:
    """#3071 AC-5: under a guard inverter an own hold never gives not_owned."""
    from custom_components.alpha_ems_manager.const import (
        FLOOR_ENFORCE_INVERTER_GUARDS,
        FLOOR_ENFORCE_NOT_OWNED,
    )

    kwargs = {
        "row_is_hold": True,
        "control_mode_active": True,
        "readback_fresh": True,
        "inverter_cutoff_known": True,
        "run_in_progress": False,
        "dispatch_foreign": False,
        "floor_percent": 30.0,
    }
    got = m.decide_hold_execution(**kwargs, inverter_guards=True)
    assert got.decision == "model_self_consume"
    assert got.reason == FLOOR_ENFORCE_INVERTER_GUARDS
    assert got.reason != FLOOR_ENFORCE_NOT_OWNED
    # Outage and not-live still win; the default keeps the old behaviour.
    assert (
        m.decide_hold_execution(
            **{**kwargs, "outage_active": True}, inverter_guards=True
        ).reason
        == "outage_active"
    )
    assert m.decide_hold_execution(**kwargs).write is True
