"""Two published fields that stated something other than the truth.

Both are reporting defects rather than behavioural ones -- nothing armed that
should not have, and nothing was refused that should have run. Both are the same
shape: **a field whose value was decided once, in the source, instead of read off
the runtime.** That shape is worth a suite of its own, because it is invisible to
every behavioural test: the plan is right, the control is right, and the surface
describing them is wrong.

* ``not_executable: null`` on a ``serve_load`` quarter row. In this contract that
  is a positive claim -- *Stage B may arm this row* -- and Stage B never could.
* ``execution_blocked_reason: "execution_unavailable"`` in diagnostics and in every
  stored evidence snapshot, a release-level claim that no command reaches the
  battery. Untrue since beta.24, and read by a user downloading diagnostics while a
  Live charge was running.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_ACTIVE,
    CONTROL_MODE_OFF,
    CONTROL_MODE_SHADOW,
    ECONOMIC_BLOCKED_MODE_NOT_ACTIVE,
    ECONOMIC_BLOCKED_NOT_ENABLED,
)

from .test_beta33_campaign_wiring import planning_coordinator
from .test_control_modes import set_mode

pytestmark = pytest.mark.usefixtures("control_surface")


def enable(coordinator, allowed: bool) -> None:
    """Set the user's "allow sending commands" switch on a live coordinator."""
    fields = {
        name: getattr(coordinator.config, name)
        for name in coordinator.config.__dataclass_fields__
    }
    coordinator.config = coordinator.config.__class__(
        **{**fields, "control_execution_enabled": allowed}
    )


# ===========================================================================
# 1. a row Stage B cannot arm must not report that it can
# ===========================================================================


# ===========================================================================
# 2. the blocked reason is read, not asserted
# ===========================================================================


async def test_the_barrier_moves_with_the_mode_and_the_switch(
    hass: HomeAssistant, setup_integration, source_entities: None, frank
) -> None:
    """Each layer of the gate is named by the reason, deepest first.

    A user turning Active on and still seeing nothing sent needs to be told which
    of their own switches is the one holding it -- not a release-level statement
    that is the same in every configuration.
    """
    coordinator = await planning_coordinator(hass, setup_integration, frank)
    enable(coordinator, True)

    await set_mode(hass, CONTROL_MODE_OFF)
    assert coordinator.economic_blocked_reason == ECONOMIC_BLOCKED_MODE_NOT_ACTIVE
    await set_mode(hass, CONTROL_MODE_SHADOW)
    assert coordinator.economic_blocked_reason == ECONOMIC_BLOCKED_MODE_NOT_ACTIVE
    await set_mode(hass, CONTROL_MODE_ACTIVE)
    assert coordinator.economic_blocked_reason != ECONOMIC_BLOCKED_MODE_NOT_ACTIVE

    # The switch is deeper than the mode: turning it off must be what is reported,
    # whatever the mode currently reads.
    enable(coordinator, False)
    assert coordinator.economic_blocked_reason == ECONOMIC_BLOCKED_NOT_ENABLED
