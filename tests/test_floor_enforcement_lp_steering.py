"""LP-steered hold step: the volatile floor hold is written and renewed (#2126).

Synthetic values only; same fake-inverter harness as the own-mode tests.
"""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    HOLD_EPSILON_KW,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP, _commanded_kw

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
    _reserve,
)


def _lp(hass, reserve=None, *, kw=0.0, soc=11.0):
    coord = _coordinator(hass, reserve or _reserve(10, 30))
    coord.ems_live = SimpleNamespace(
        own_mode_active=False, source=SOURCE_LP, commanded_battery_kw=kw
    )
    coord._read_soc_percent = lambda: soc
    return coord


def test_the_runners_hold_step_is_within_the_epsilon() -> None:
    step = SimpleNamespace(charge_ac_kwh=0.0, discharge_ac_kwh=0.0)
    plan = SimpleNamespace(steps=[step])
    anchor = NOW
    kw = _commanded_kw(plan, anchor, anchor)
    assert kw is not None and abs(kw) <= HOLD_EPSILON_KW
    # A real charge step is not a hold.
    plan.steps = [SimpleNamespace(charge_ac_kwh=0.5, discharge_ac_kwh=0.0)]
    assert abs(_commanded_kw(plan, anchor, anchor)) > HOLD_EPSILON_KW
