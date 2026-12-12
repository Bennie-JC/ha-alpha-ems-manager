"""PV-only charge (dispatch mode 1) through the adapter, behind the extended gate."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    GATED_DISPATCH_MODE_LABELS,
    dispatch_refusal,
    plan_dispatch_arm,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_EXECUTABLE_DISPATCH_MODES,
    CONTROL_GATED_DISPATCH_MODES,
    CONTROL_REFUSE_DISPATCH_MODE,
    CONTROL_REFUSE_DISPATCH_SIGN,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ALLOWED_DIRECT_TRANSITIONS,
    BATTERY_STATE_DISCHARGE,
    BATTERY_STATE_HOLD,
    BATTERY_STATE_PV_ONLY_CHARGE,
    battery_transition_issues,
)

PV = EXECUTION_INTENT_PV_ONLY_CHARGE


def arm1(power_kw: float = -2.0, mode: int = 1):
    return plan_dispatch_arm(
        mode=mode, power_kw=power_kw, cutoff_soc_percent=95, duration_minutes=20
    )


def fake_hass() -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    return hass


def test_static_executable_set_is_unchanged() -> None:
    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES
    assert frozenset({1}) == CONTROL_GATED_DISPATCH_MODES


def test_gate_closed_refuses_with_a_reason() -> None:
    assert dispatch_refusal(PV, arm1()) == CONTROL_REFUSE_DISPATCH_MODE
    # A mode-2 arm under the gated intent is refused too while closed.
    assert dispatch_refusal(PV, arm1(mode=2)) == CONTROL_REFUSE_DISPATCH_MODE
    # Other intents cannot use mode 1 even with the gate open.
    for intent in (EXECUTION_INTENT_GRID_CHARGE, None):
        assert (
            dispatch_refusal(intent, arm1(), extended_open=True)
            == CONTROL_REFUSE_DISPATCH_MODE
        )


def test_gate_open_accepts_mode_one_negative_only() -> None:
    assert dispatch_refusal(PV, arm1(), extended_open=True) is None
    assert (
        dispatch_refusal(PV, arm1(power_kw=1.0), extended_open=True)
        == CONTROL_REFUSE_DISPATCH_SIGN
    )
    # Mode 2 is not the PV-only mode.
    assert (
        dispatch_refusal(PV, arm1(mode=2), extended_open=True)
        == CONTROL_REFUSE_DISPATCH_MODE
    )


async def test_closed_gate_sends_nothing() -> None:
    hass = fake_hass()
    with pytest.raises(ControlActionNotPermitted):
        await async_execute(hass, arm1(), intent=PV)
    hass.services.async_call.assert_not_called()


async def test_open_gate_sends_mode_one_with_enable_last() -> None:
    hass = fake_hass()
    sent = await async_execute(hass, arm1(), intent=PV, extended_open=True)
    calls = hass.services.async_call.await_args_list
    assert sent == len(calls) == len(arm1())
    entities = [c.args[2]["entity_id"] for c in calls]
    assert entities[0] == DISPATCH_MODE_SELECT
    assert calls[0].args[2]["option"] == GATED_DISPATCH_MODE_LABELS[1]
    assert entities[-1] == DISPATCH_ENABLE
    assert entities.count(DISPATCH_ENABLE) == 1


def test_transition_table_goes_via_hold_from_discharge() -> None:
    assert BATTERY_STATE_PV_ONLY_CHARGE in ALLOWED_DIRECT_TRANSITIONS
    direct = [BATTERY_STATE_DISCHARGE, BATTERY_STATE_PV_ONLY_CHARGE]
    assert battery_transition_issues(direct, min_dwell_steps=1)
    via_hold = [
        BATTERY_STATE_DISCHARGE,
        BATTERY_STATE_HOLD,
        BATTERY_STATE_PV_ONLY_CHARGE,
    ]
    assert battery_transition_issues(via_hold, min_dwell_steps=1) == []
