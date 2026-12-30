"""The decision view shows ``hold_by_reserve`` only from the read-back and SoC."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
from custom_components.alpha_ems_manager.ems.execution.decision import (
    CHARGE_TAIL_MIN_KW,
    QuarterDecision,
    as_view,
    charge_tail_label,
    effective_hold_label,
)

T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


def _decision(hold_reason=HOLD_NOT_EXECUTABLE) -> QuarterDecision:
    return QuarterDecision(
        T0, "hold", 0.0, "plan_hold", None, 0.0, None, hold_reason=hold_reason
    )


@pytest.mark.parametrize(
    ("readback", "soc"),
    [
        (50.0, 50.0),
        (60.0, 50.0),
        (46.0, 46.0),
        (46.0, 46.4),
        (46.0, 46.99),
        (47.0, 46.4),
    ],
)
def test_reserve_at_or_above_soc_is_labelled(readback, soc):
    label = effective_hold_label(HOLD_NOT_EXECUTABLE, readback, soc)
    assert label == "hold_by_reserve"
    assert as_view(_decision(), label)["effective_hold"] == "hold_by_reserve"


@pytest.mark.parametrize(
    ("hold_reason", "readback", "soc"),
    [
        (HOLD_NOT_EXECUTABLE, 40.0, 50.0),
        (HOLD_NOT_EXECUTABLE, 45.0, 46.4),
        (HOLD_NOT_EXECUTABLE, None, 50.0),
        (HOLD_NOT_EXECUTABLE, 50.0, None),
        (None, 50.0, 50.0),
        ("other_hold", 50.0, 50.0),
    ],
)
def test_other_states_have_no_label(hold_reason, readback, soc):
    assert effective_hold_label(hold_reason, readback, soc) is None


def test_view_defaults_to_none_and_leaves_action_alone():
    view = as_view(_decision())
    assert view["effective_hold"] is None
    labelled = as_view(_decision(), "hold_by_reserve")
    for key in ("action", "hold_reason", "reason", "power_kw"):
        assert labelled[key] == view[key]
    assert labelled["action"] == "hold"
    assert replace(_decision(), hold_reason=None).hold_reason is None


@pytest.mark.parametrize(
    ("readback", "soc"), [(50.0, 50.0), (40.0, 50.0), (None, None)]
)
def test_charge_tail_beats_reserve_label(readback, soc):
    label = effective_hold_label(
        HOLD_NOT_EXECUTABLE, readback, soc, battery_charge_kw=2.27
    )
    assert label == "charge_tail_running"
    assert as_view(_decision(), label)["effective_hold"] == "charge_tail_running"


@pytest.mark.parametrize(
    ("charge_kw", "expected"),
    [
        (None, "hold_by_reserve"),
        (0.0, "hold_by_reserve"),
        (CHARGE_TAIL_MIN_KW - 0.01, "hold_by_reserve"),
        (CHARGE_TAIL_MIN_KW, "charge_tail_running"),
    ],
)
def test_charge_tail_threshold(charge_kw, expected):
    assert (
        effective_hold_label(
            HOLD_NOT_EXECUTABLE, 50.0, 50.0, battery_charge_kw=charge_kw
        )
        == expected
    )
    assert (
        effective_hold_label(HOLD_NOT_EXECUTABLE, 40.0, 50.0, battery_charge_kw=None)
        is None
    )


@pytest.mark.parametrize("hold_reason", [None, "other_hold"])
def test_charge_tail_needs_hold_not_executable(hold_reason):
    assert effective_hold_label(hold_reason, 50.0, 50.0, battery_charge_kw=2.27) is None
    assert charge_tail_label(hold_reason, 2.27) is None
