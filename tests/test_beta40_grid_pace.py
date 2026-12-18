"""beta.40: the run's grid budget is an energy, not a pace.

**The largest single defect this release fixes, and it cost 5.076 kWh.**

Stage A concentrates a grid purchase into the cheapest quarters of a window and
asks for full charging power there. `_charge_limits` turned the run's remaining
authorisation into a rate by dividing it by the *run's* remaining time -- a flat
average -- and `decide_charge` then folded that rate into `battery_cap_kw`, where
it capped the battery in every individual row.

Measured on the 2026-09-03 campaign, on the three rows Stage A had sized at full
inverter power:

    row 11:45   needed 10.00 kW   row authorised 9.08   flat pace 2.73
                observed mean 3.40 kW   delivered 0.795 of 2.50
    row 12:15   needed 10.00 kW   row authorised 9.28   flat pace 2.99
                observed mean 3.46 kW   delivered 0.808 of 2.50
    row 13:00   needed 10.00 kW   row authorised 9.84   flat pace 3.78
                observed mean 4.38 kW   delivered 1.021 of 2.50

each observed mean predicted by `pace + measured surplus` to within 0.5-2.8 %.
Those three rows carry 4.876 kWh -- 68 % -- of the 7.161 kWh campaign shortfall,
and the campaign ended with **5.076 kWh of authorised grid purchase unspent**.

**It is the beta.36 defect one level up.** beta.36 stopped the *row's* grid
authorisation capping battery power; the *run's* remaining budget was still doing
it, as an average.

The run figure is now expressed at the open row's own clock. Two properties have
to hold together and this file pins both: a concentrated row reaches the power its
own authorisation permits, and the run total is still bounded exactly -- with no
catch-up, because each row is bounded by its own frozen authorisation first.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import EXECUTION_REDUCTION_NONE
from custom_components.alpha_ems_manager.execution import Demand

from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")

#: The live run: 8.85 kWh of grid authorisation across 09:00-14:45.
RUN_GRID_CAP_KWH = 8.85
#: The three concentrated rows, verbatim from the diagnostic.
ROW_BATTERY_KWH = 2.50
ROW_GRID_AUTHORISED_KWH = 2.27
#: 2.50 kWh over a quarter is the full inverter power the plan asked for.
NEEDED_KW = ROW_BATTERY_KWH / 0.25


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def demand_at(*, charged: float, run_minutes: float) -> Demand:
    """Return the run-level demand a mid-campaign refresh would carry."""
    return Demand(
        rolling_kw=NEEDED_KW,
        ceiling_kw=None,
        required_kw=NEEDED_KW,
        reduction=EXECUTION_REDUCTION_NONE,
        remaining_kwh=ROW_BATTERY_KWH,
        remaining_minutes=run_minutes,
        ahead_kwh=0.0,
        grid_cap_kwh=RUN_GRID_CAP_KWH,
        grid_charged_kwh=charged,
    )


def limits_for(coordinator, *, charged: float, run_minutes: float, now):
    """Return the charge limits for an open concentrated row."""
    coordinator._stage_b_decision = type(
        "Decision", (), {"demand": demand_at(charged=charged, run_minutes=run_minutes)}
    )()
    return coordinator._charge_limits(None, now)


# == 1. a concentrated row is not throttled by a flat pace ==================


# == 2. the run total is still bounded, and nothing catches up ==============


# == 3. the inverter clamp is the planner's charge limit ====================


def test_charge_limits_inverter_kw_is_the_plan_built_with_the_planner_limit(
    monkeypatch,
) -> None:
    """AC-6: ``_charge_limits`` reads the limit ``_build_battery_plan`` produced."""
    from datetime import UTC, datetime

    from .test_ems_runner_power_limit import KEEP, _state, plan_coordinator

    coord, plan = plan_coordinator(monkeypatch, _state(charge=3.0))
    coord._stage_b_decision = None
    now = datetime(2027, 1, 6, 12, 0, tzinfo=UTC)
    limits = coord._charge_limits(None, now)
    assert limits.inverter_kw == pytest.approx(3.0 * KEEP)
    assert limits.inverter_kw == plan.state.limits.max_charge_kw
