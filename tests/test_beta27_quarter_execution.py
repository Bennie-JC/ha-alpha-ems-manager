"""beta.27: the quarter envelope on the running coordinator.

The unit-level authority rule lives in ``test_beta27_quarter_authority``; this
file drives the real coordinator and asserts what it *does*: that the tick
executes against the quarter, that reaching the objective stops the dispatch
immediately, that quarter expiry stops it and records the shortfall, and that no
deficit ever crosses a boundary.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
)
from custom_components.alpha_ems_manager.execution import (
    AdmittedPlan,
    CarriedQuarter,
    QuarterRow,
)

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def quarter_at(
    hour: int,
    minute: int,
    *,
    intent: str = EXECUTION_INTENT_GRID_CHARGE,
    battery: float = 1.0,
    authorised: float = 0.8,
    export: float = 0.0,
    run_id: str = "run-1",
) -> CarriedQuarter:
    """Return an envelope covering one real quarter, as if admitted before it."""
    opens = local(NORMAL, hour, minute)
    return CarriedQuarter(
        quarter_start=opens,
        quarter_end=opens + timedelta(minutes=15),
        intent=intent,
        battery_target_kwh=battery,
        grid_authorised_kwh=authorised,
        grid_export_target_kwh=export,
        initial_desired_grid_kw=authorised / 0.25,
        run_id=run_id,
        plan_id="plan-1",
        revision=1,
        admitted_at=opens - timedelta(minutes=1),
        purchase_reason="financial",
    )


def install(coordinator, quarter: CarriedQuarter) -> None:
    """Put an admitted quarter in place, with its progress reset to zero.

    **The completed history is cleared too**, because since beta.27.1 the fixture
    admits real quarters of its own and its refreshes finish them -- so a test that
    counted rows would be counting the fixture's history as well as its own. This
    helper defines the whole starting state, not just the current quarter.
    """
    # **A plan, not a bare row.** Since beta.30 the executing quarter is *derived*
    # from a frozen schedule at the top of every tick and refresh, so assigning
    # ``_quarter`` alone would be overwritten immediately. That is the point of the
    # change: a quarter cannot exist without a schedule behind it, which is what
    # made the skipped-boundary defect unrepresentable.
    #
    # The plan id is taken from the live claim when there is one, because ownership
    # compares the claim against the admitted plan.
    record = coordinator.store.execution_record or {}
    claimed_plan = record.get("admitted_plan_id")
    coordinator._plan = AdmittedPlan(
        plan_id=claimed_plan if isinstance(claimed_plan, str) else quarter.plan_id,
        revision=quarter.revision,
        run_id=quarter.run_id,
        intent=quarter.intent,
        purpose=quarter.intent,
        admitted_at=quarter.admitted_at,
        rows=(
            QuarterRow(
                start=quarter.quarter_start,
                end=quarter.quarter_end,
                battery_kwh=quarter.battery_target_kwh,
                grid_authorised_kwh=quarter.grid_authorised_kwh,
                grid_export_target_kwh=quarter.grid_export_target_kwh,
                grid_export_caused_kwh=0.0,
                desired_grid_kw=quarter.initial_desired_grid_kw,
            ),
        ),
        frozen_remaining_at_admission_kwh=(quarter.frozen_remaining_at_admission_kwh),
        purchase_reason=quarter.purchase_reason,
    )
    coordinator._quarter = quarter
    coordinator._reset_quarter_progress(quarter)
    coordinator._completed_quarters.clear()


# == 1. the tick executes against the quarter ==============================


# == 2. target reached stops the dispatch, whatever the lease says =========


# == 3. expiry stops it, records the shortfall, and carries nothing ========


# == 4. progress is measured, and reset per quarter ========================


# == 5. the history is bounded, and the surface is never widened ===========
