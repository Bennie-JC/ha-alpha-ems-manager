"""No HOLD write uses dispatch mode 1 (D-0387, #3076). Synthetic values only."""

from __future__ import annotations

import inspect
import itertools
import re

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import dispatch as d
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_PV_ONLY_CHARGE,
    DISPATCH_MODE_SOC_CONTROL,
)

from .test_floor_hold_renewal_mode1 import STATES, _coord, _floor_of


@pytest.mark.parametrize("reserve", STATES)
def test_floor_hold_mode_is_mode_two_for_every_gate_row_soc_and_outage(reserve):
    floor = _floor_of(reserve)
    for gate, outage, row, soc in itertools.product(
        (True, False), (True, False), ("hold", "self_consume"), (20.0, 60.0, None)
    ):
        coord = _coord(reserve, gate=gate, row=row, soc=soc)
        coord._outage_active = outage
        assert coord._floor_hold_mode(floor) == DISPATCH_MODE_SOC_CONTROL
    assert coord._floor_hold_mode(None) == DISPATCH_MODE_SOC_CONTROL


def test_no_hold_situation_selects_mode_one():
    for situation in (
        d.SITUATION_HOLD,
        d.SITUATION_HOLD_STORE_PV,
        d.SITUATION_DISCHARGE_TO_FLOOR,
    ):
        choice = d.mode_for_situation(situation, floor_percent=30)
        assert choice.mode != DISPATCH_MODE_PV_ONLY_CHARGE


def test_every_hold_writer_takes_its_mode_from_floor_hold_mode():
    """Each ``plan_dispatch_floor_hold`` call site passes ``self._floor_hold_mode``."""
    src = inspect.getsource(coord_mod)
    calls = [m.start() for m in re.finditer(r"plan_dispatch_floor_hold\(", src)]
    assert calls
    for start in calls:
        window = src[start : src.index("\n        )", start)]
        # Either the helper's answer or the default of the planner (mode 2).
        assert "mode=" not in window or "mode=mode" in window, window
        assert "PV_ONLY" not in window and "mode=1" not in window
    # ... and the mode variable of every such site is the helper's answer.
    assert src.count("mode = self._floor_hold_mode(") >= 2
    assert "DISPATCH_MODE_PV_ONLY_CHARGE" not in inspect.getsource(
        coord_mod.AlphaEmsCoordinator._floor_hold_mode
    )
