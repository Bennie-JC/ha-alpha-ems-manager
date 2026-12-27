"""#4436 / rule 73043559: the EV hold option never reaches the battery plan.

The option ``ev_hold_when_idle_enabled`` is read only by the EV limit write site.
With the default configuration (option absent, i.e. off) and with the option on,
the same refresh gives the same joint Problem, the same reserve and the same
battery charge/discharge/SoC rows on a synthetic cheap-night fixture.
"""

from __future__ import annotations

from dataclasses import fields

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_EV_HOLD_WHEN_IDLE_ENABLED,
    DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

#: Synthetic prices: cheap night (first 6 h of each day), expensive day.
NIGHT = tuple(0.10 if (i % 96) < 24 else 0.30 for i in range(192))
LIVE_EV = {
    "ev_control_enabled": True,
    "ev_control_stage": "live",
    "ev_charger_device": "synthetic-device-id",
}


def _plan(options):
    coord = _coordinator(_lp_solver)
    coord.entry.options = options
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    n = len(snap.import_prices)
    snap = type(snap)(
        **{
            **{f.name: getattr(snap, f.name) for f in fields(snap)},
            "import_prices": NIGHT[:n] + (0.30,) * max(0, n - len(NIGHT)),
        }
    )
    res = ems_runner.build_problem_inputs(snap)
    assert res.reason == "ok"
    problem = res.inputs.problem
    plan = solve_plan(problem)
    rows = [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps]
    reserve = {
        f.name: getattr(snap, f.name) for f in fields(snap) if "reserve" in f.name
    }
    return problem, rows, reserve


def test_default_config_battery_plan_and_reserve_unchanged_by_ev_hold_option():
    assert DEFAULT_EV_HOLD_WHEN_IDLE_ENABLED is False
    default = _plan({})
    explicit_off = _plan({CONF_EV_HOLD_WHEN_IDLE_ENABLED: False})
    on = _plan({**LIVE_EV, CONF_EV_HOLD_WHEN_IDLE_ENABLED: True})
    base_live = _plan(dict(LIVE_EV))
    _problem, rows, reserve = default
    assert rows, "the fixture must produce a plan"
    assert any(c > 0 for c, _, _ in rows)  # the cheap night does charge
    assert explicit_off == default
    # The option changes nothing in the plan, also with live EV control on.
    assert on[0] == base_live[0]
    assert on[1] == base_live[1]
    assert on[2] == base_live[2]
    assert reserve == explicit_off[2]
