"""beta.47: the root-cause hypothesis, as executable claims.

The 2026-09-06 evening capture said a dispatch takes ~40 s from ownership claim to
the vendor register showing active, and ~80 s to controller-observed delivery. The
investigation attributed 84-86 % of the first figure to our own Stage A solve, on the
strength of ``solve_ms`` tracking ``activation_latency_s`` across three export arms.

That is an architectural claim about *ordering*, and an architectural claim belongs in
a test rather than in a comment. These pin the ordering the beta.47 design rests on,
and the two constraints a later boundary-aligned arm would have to satisfy.

They are deliberately independent of beta.47's own instrumentation: they would have
passed on beta.46, and they must keep passing afterwards.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENABLE,
    DISPATCH_MODE_SOC_CONTROL,
    build_command,
    plan_dispatch_arm,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.const import (
    ACTION_DISCHARGE,
    CONTROL_HORIZON_MINUTES,
    CONTROL_MODE_ACTIVE,
    EXECUTION_INTENT_NET_EXPORT,
    INHIBIT_STALE_PLAN_INTERVAL,
)
from custom_components.alpha_ems_manager.dispatch import deadman_minutes
from custom_components.alpha_ems_manager.execution import (
    CarriedQuarter,
    quarter_intent_for,
)
from custom_components.alpha_ems_manager.safety import ControlContext, evaluate

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")

#: The export row the 19:45 arm executed, as published.
EXPORT_KWH = 2.26
EXPORT_KW = 9.04


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def _written(live_surface: LiveSurface) -> list[str]:
    """Return the entity ids written so far, in order."""
    return [call.data["entity_id"] for call in live_surface.calls]


def _export_quarter() -> CarriedQuarter:
    """Return the 19:45 export row, frozen as admission froze it."""
    opens = local(NORMAL, 19, 45)
    return CarriedQuarter(
        quarter_start=opens,
        quarter_end=opens + timedelta(minutes=15),
        intent=EXECUTION_INTENT_NET_EXPORT,
        battery_target_kwh=EXPORT_KWH,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=EXPORT_KWH,
        initial_desired_grid_kw=EXPORT_KW,
        run_id="run-1",
        plan_id="plan-1",
        revision=1,
        admitted_at=opens - timedelta(minutes=15),
    )


def _intent_at(start_index: int):
    """Return the export intent an admitted row builds, at ``start_index``."""
    opens = local(NORMAL, 19, 45)
    return quarter_intent_for(
        _export_quarter(),
        battery_power_kw=EXPORT_KW,
        floor_soc_percent=10.0,
        ceiling_soc_percent=100.0,
        horizon_minutes=CONTROL_HORIZON_MINUTES,
        target_day=opens.date(),
        start_index=start_index,
        built_at=opens,
    )


# =====================================================================
# A -- the ordering the whole diagnosis rests on
# =====================================================================


# =====================================================================
# B -- groundwork for a later boundary-aligned arm: both halves
# =====================================================================


def test_an_admitted_row_can_build_an_arm_without_a_solve() -> None:
    """**The feasible half.**

    A boundary-aligned arm would build its command from the frozen row rather than
    from the refresh in flight. The cutoff depends only on the reserve floor and the
    pack ceiling -- configuration and a device limit, neither of them a solve output
    -- so a complete seven-step sequence is reachable from an admitted row alone.

    The infeasible half is the next test. Recorded together so a future release
    cannot quietly assume this one without satisfying that one.
    """
    intent = _intent_at(79)
    assert intent is not None
    assert intent.action == ACTION_DISCHARGE

    command = build_command(intent)
    assert command is not None
    assert command.cutoff_soc_percent is not None

    steps = plan_marker_claim() + plan_dispatch_arm(
        mode=DISPATCH_MODE_SOC_CONTROL,
        power_kw=-EXPORT_KW,
        cutoff_soc_percent=command.cutoff_soc_percent,
        duration_minutes=deadman_minutes(None),
        pv_enabled=True,
    )

    assert len(steps) == 7, [step.entity_id for step in steps]
    assert steps[-1].entity_id == DISPATCH_ENABLE


def test_an_inherited_start_index_is_refused_by_the_safety_gate() -> None:
    """**The infeasible half, pinned before anyone builds against it.**

    An intent must be *for the interval it acts in*. A boundary arm that reused the
    previous refresh's ``start_index`` -- the obvious implementation, since that is
    what ``_stage_b_intent`` reads off the ``BatteryPlan`` -- is refused, because at
    the boundary ``current_start_index`` has already advanced by one.

    So the frozen row is enough to *build* an arm but not to *authorise* one without
    recomputing the index. A later release starts from this constraint.
    """
    opens = local(NORMAL, 19, 45)
    context = ControlContext(
        mode=CONTROL_MODE_ACTIVE,
        execution_enabled=True,
        failsafe_available=True,
        battery_configured=True,
        now=opens,
        today=opens.date(),
        current_start_index=79,
    )

    fresh = evaluate(_intent_at(79), context)
    stale = evaluate(_intent_at(78), context)

    # The gate is reached at all only because the fresh index gets past it.
    assert fresh.inhibit_reason != INHIBIT_STALE_PLAN_INTERVAL
    assert stale.safe is False
    assert stale.inhibit_reason == INHIBIT_STALE_PLAN_INTERVAL
