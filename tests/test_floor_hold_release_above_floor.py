"""The own power-0 floor hold is released while SoC is well above the floor (#2417).

Synthetic values only. A hold that nothing executes behind (own mode, a mode-1
row at its floor, a refused or inhibited action) blocks the battery while the
house imports, so above ``floor + release margin`` the hold is released (stop and
resting cleanup, no discharge-capable dispatch) and written again at or below
``floor + re-arm margin``. In between the current state is kept (hysteresis).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    FLOOR_HOLD_REARM_MARGIN_PERCENT,
    FLOOR_HOLD_RELEASE_MARGIN_PERCENT,
    floor_hold_needed,
)

from .test_floor_enforcement_lp_steering import _lp
from .test_floor_enforcement_own_mode import (
    _coordinator,
)

READBACK = 10  # the synthetic read-back inverter cutoff of the fake
FAR_ABOVE = 72.0


def _branch(hass, reserve, soc, branch):
    """Return a coordinator in the given execution branch at ``soc``."""
    if branch == "own_mode":
        coord = _coordinator(hass, reserve)
        coord._read_soc_percent = lambda: soc
        return coord
    coord = _lp(hass, reserve, kw=-3.0, soc=soc)
    if branch == "mode1_at_floor":
        coord._quarter = SimpleNamespace(intent="discharge")
        coord._mode1_send_refusal = lambda intent: "refused"
    return coord


def _cutoff_writes(written) -> list[float]:
    return [
        step.value
        for steps in written
        for step in steps
        if step.entity_id == DISPATCH_CUTOFF_SOC
    ]


def _touches_inverter_cutoff(written) -> bool:
    return any(
        step.entity_id == NUMBER_DISCHARGE_CUTOFF_SOC
        for steps in written
        for step in steps
    )


@pytest.mark.parametrize(
    ("soc", "holding", "expected"),
    [
        (None, False, True),
        (None, True, True),
        (31.0, False, True),
        (33.0, False, True),
        (33.5, False, False),
        (33.5, True, True),
        (36.0, True, True),
        (36.1, True, False),
        (72.0, True, False),
    ],
)
def test_floor_hold_needed_hysteresis(soc, holding, expected) -> None:
    assert (
        floor_hold_needed(soc_percent=soc, floor_percent=31, holding=holding)
        is expected
    )


def test_the_margins_form_a_hysteresis_band() -> None:
    assert 0 < FLOOR_HOLD_REARM_MARGIN_PERCENT < FLOOR_HOLD_RELEASE_MARGIN_PERCENT


_BAND_FLOORS = [
    pytest.param(11, id="off"),
    pytest.param(11, id="on-not-raised"),
    pytest.param(31, id="on-raised"),
]


@pytest.mark.parametrize(
    ("soc_offset", "kw", "holding", "expected"),
    [
        (1.0, -0.4, True, False),  # discharge (1 pt), end SoC above the floor
        (1.0, -2.0, False, True),  # not holding: rearm band unchanged
        (4.0, -0.4, True, False),  # inside the release band, still released
        (1.0, -0.01, True, True),  # a hold step keeps the hysteresis
        (1.0, None, True, True),  # unknown command keeps the hold
        (1.0, 2.0, True, True),  # a known charge keeps the hold
        (1.0, -3.0, True, True),  # +1 pt, 3 kW over 10 kWh = -7.5 pt: below floor
    ],
)
@pytest.mark.parametrize("floor", [11, 31])
def test_floor_hold_needed_known_discharge_step(
    floor, soc_offset, kw, holding, expected
) -> None:
    """AC-1, AC-2, AC-3: the commanded step decides inside the hysteresis band."""
    assert (
        floor_hold_needed(
            soc_percent=floor + soc_offset,
            floor_percent=floor,
            holding=holding,
            commanded_battery_kw=kw,
            capacity_kwh=10.0,
        )
        is expected
    )


def test_floor_hold_needed_end_soc_boundary_and_unknown_capacity() -> None:
    kw = {"commanded_battery_kw": -0.4, "horizon_hours": 0.25}
    # 0.4 kW * 0.25 h / 10 kWh = 1 pt: end SoC exactly at the floor releases.
    base = {"floor_percent": 31, "holding": True, "capacity_kwh": 10.0, **kw}
    assert floor_hold_needed(soc_percent=32.0, **base) is False
    assert floor_hold_needed(soc_percent=31.9, **base) is True
    for cap in (None, 0.0):
        assert (
            floor_hold_needed(soc_percent=32.0, **{**base, "capacity_kwh": cap}) is True
        )
