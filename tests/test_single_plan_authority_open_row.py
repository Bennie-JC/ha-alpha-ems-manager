# ruff: noqa: F811, E501
"""Night fixture and unit tests for ``execution_open_row_refresh`` (#4870).

The open quarter's schedule row of the frozen admitted schedule follows the
current LP plan view while no power is written. Default off; it also needs
``execution_single_authority``. Mode: off by default (option
execution_open_row_refresh). The night fixture reproduces the shape of a
05:00-06:15 charge night with synthetic figures only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView
from custom_components.alpha_ems_manager.execution import (
    QuarterRow,
    _quarter_rows,
    refresh_open_row,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, t, tick

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: LP charge energy per quarter from 05:00 (synthetic, generic row shapes).
LP_CHARGE = [1.5, 1.451, 1.0, 0.5, 1.548, 0.0]


def _lp_view(anchor, charges=LP_CHARGE):
    steps = tuple(
        StepPlan(
            step=i,
            import_kwh=c,
            export_kwh=0.0,
            charge_ac_kwh=c,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=2.0 + i,
            stored_energy_value_eur_kwh=0.0,
        )
        for i, c in enumerate(charges)
    )
    plan = PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=None,
        steps=steps,
        end_soc_kwh=1.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    n = len(steps)
    return LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=plan,
        import_price=[0.3] * n,
        export_price=[0.05] * n,
        load_kwh=[0.5] * n,
        pv_kwh=[0.0] * n,
        soc0_kwh=1.0,
    )


def _row(start, kwh, reason=None):
    return QuarterRow(
        start=start,
        end=start + timedelta(minutes=15),
        battery_kwh=kwh,
        grid_authorised_kwh=kwh,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=kwh * 4,
        not_executable=reason,
    )


def _plan_of(c):
    return c._plan


# --- AC-1: the source of the LP row ------------------------------------------


def test_lp_row_source_matches_the_night_figures():
    """AC-1: lp_plan_view() + plan_to_quarter_rows gives 1.451 (05:15) and 1.548 (06:00)."""
    view = _lp_view(t(5, 0))
    coord = SimpleNamespace(lp_plan_view=lambda: view)
    rows = plan_to_quarter_rows(coord.lp_plan_view().plan, view.anchor, True)
    by_start = {r.start: r for r in rows}
    assert by_start[t(5, 15)].battery_kwh == pytest.approx(1.451)
    assert by_start[t(6, 0)].battery_kwh == pytest.approx(1.548)
    assert by_start[t(6, 0)].not_executable is None
    parsed = _quarter_rows([by_start[t(5, 15)].as_dict()])
    assert parsed[0].battery_kwh == pytest.approx(1.451)


# --- AC-3, AC-4: the pure function -------------------------------------------


def _admitted(hass_free=None):
    from .test_execution_single_plan_authority import pub  # noqa: F401

    return None


async def _frozen(hass, config_data, frank, surface, *, refresh_opt, single=True):
    """A frozen grid-charge schedule A whose 06:00 quarter holds; LP view wants more."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(
        c.config,
        execution_single_authority=single,
        execution_open_row_refresh=refresh_opt,
    )
    a = pub(
        t(5, 0),
        t(6, 30),
        {t(5, 0): 1.629, t(5, 15): 0.729, t(5, 30): 1.547, t(5, 45): 0.097},
        "grid_charge",
        "A",
        campaign_id="camp-A",
    )
    box["targets"] = (a,)
    box["completed"] = True
    c.lp_plan_view = lambda: _lp_view(t(5, 0))
    return c, box, a


def _identity(c):
    return (c._carried.run_id, c._carried.admission_key, c._plan.plan_id)


async def test_probe(hass, config_data, source_entities, frank, live_surface):
    c, box, a = await _frozen(
        hass, config_data, frank, live_surface, refresh_opt=True
    )
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    print("PLAN", c._plan and [(r.start.time(), r.battery_kwh, r.not_executable) for r in c._plan.rows])
    print("SPLICE", c._splice_state, c._applied_setpoint_kw, c._last_setpoint_write)
    await refresh(hass, c, live_surface, t(6, 0, 5))
    print("PLAN", c._plan and [(r.start.time(), r.battery_kwh, r.not_executable) for r in c._plan.rows])
    print("SPLICE", c._splice_state, c._applied_setpoint_kw, c._last_setpoint_write)
    assert 0
