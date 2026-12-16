"""The power-0 floor hold does not depend on the extended dispatch gate (#2517).

Synthetic values only. In active control mode the gate can be closed for a real
reason (here ``not_recognised``); the own floor hold is a power-0 mode-2
dispatch and must still be planned and sent through the real send site.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.alphaess_recognition import (
    CheckResult,
    RecognitionReport,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.own_context import OwnContextRegistry

from .test_dispatch_surface import _gate_snapshot
from .test_floor_enforcement_own_mode import NOW, _coordinator, _fake
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot
from .test_floor_hold_restart_plan_floor import _cutoffs, _recording

READBACK = 10.0

# (policy floor, real floor, emergency reserve decision). The policy floor
# (``effective_min_soc_percent``) always differs from the real floor
# (``write_floor_percent``): the hold must follow the real one.
_STATES = [
    pytest.param(7, 12.0, None, 13, id="reserve-off"),
    pytest.param(
        7,
        12.0,
        SimpleNamespace(enabled=True, raised=False, current_reserve_frac=0.05),
        13,
        id="reserve-on-not-raised",
    ),
    pytest.param(
        7,
        30.0,
        SimpleNamespace(enabled=True, raised=True, current_reserve_frac=0.30),
        31,
        id="reserve-on-raised",
    ),
]


def _reserve(policy: int, floor: float) -> BatteryReserve:
    return BatteryReserve(
        configured_min_soc_percent=float(policy),
        effective_min_soc_percent=float(policy + 1),
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=floor,
    )


@pytest.mark.parametrize(("policy", "floor", "decision", "expected"), _STATES)
async def test_floor_hold_is_sent_while_the_gate_is_closed(
    hass: HomeAssistant, policy, floor, decision, expected
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = READBACK
    fake.publish_inverter_cutoff()
    reserve = _reserve(policy, floor)
    # The select offers the package labels, so the real send site can resolve mode 2.
    current = hass.states.get(DISPATCH_MODE_SELECT)
    hass.states.async_set(
        DISPATCH_MODE_SELECT,
        current.state if current else "",
        {"options": [f"Mode ({n})" for n in (1, 2, 3, 4, 5, 6, 7, 19)]},
    )
    coord = _coordinator(hass, reserve)
    assert coord.control_mode == const.CONTROL_MODE_ACTIVE
    # The real send site (with its gate arguments), not the test double.
    del coord._async_send_locked
    coord.own_contexts = OwnContextRegistry()
    coord._executing_intent = lambda: None
    coord._dry_run_commands = 0
    coord.emergency_reserve = decision
    # At the floor, within the re-arm margin, and no run owns the battery.
    coord._read_soc_percent = lambda: floor

    # The gate is closed for a real reason; active mode does not change that.
    report = RecognitionReport((CheckResult("x", False, "d"),), False)
    with patch.object(coord_mod, "recognise", return_value=report):
        gate = coord._mode1_gate(_gate_snapshot())
    assert (gate.open, gate.reason) == (False, "not_recognised")
    coord._mode1_open = gate.open
    coord._pv_switch_open = False

    written = _recording(coord)
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))

    assert result == const.FLOOR_ENFORCE_WRITTEN
    registers = fake.read_back()
    assert registers[DISPATCH_POWER] == 0.0
    assert registers[DISPATCH_CUTOFF_SOC] == float(expected)
    assert fake.inverter_mode() == "dispatch"
    cutoffs = _cutoffs(written)
    assert cutoffs and min(cutoffs) >= READBACK
    assert min(cutoffs) == float(expected)
    assert coord._floor_hold == (expected, NOW)
