"""beta.35: upgrading onto it, and the two invariants A9 is worth nothing without.

**Upgrading.** A beta.34 installation has an execution record on disk whose
``stale_after`` is the row's own end -- the defect this release exists to remove.
The first refresh after the upgrade reads it, finds it expired, and stops the
dispatch once. That is the safe direction and it is correct; what it must not do is
look like a *beta.35* fault, and it must not leave anything behind that a later row
could arm from. No schema version moves for any of this: the value written into
``stale_after`` changed, its shape did not.

**The invariants.** A9 says there are two states and no third one. The third state
is what actually happened on 2026-08-29: for fifteen minutes the controller
described a ``net_export`` quarter, under a live ``plan_id`` and ``run_id``, with
its own ticks reporting ``dispatch_not_active`` -- and 0.001 kWh crossed the meter
against 2.28 planned. Nothing raised, nothing logged a stop reason, and nothing in
the payload said anything was wrong. So it is asserted directly, on the published
report rather than on an internal flag.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CLAIM_SCHEMA_VERSION,
    CONFIG_ENTRY_VERSION,
    STORAGE_VERSION,
)

from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


# ===========================================================================
# 1. upgrading from beta.34
# ===========================================================================


def test_no_persisted_schema_version_moves_for_this_release() -> None:
    """**The cheapest possible upgrade, and it is checked rather than assumed.**

    ``async_migrate_entry`` is a refusal rather than a converter, so bumping
    ``CONFIG_ENTRY_VERSION`` would make every existing entry fail to load. The
    claim record's *value* changed and its shape did not, so its schema is
    untouched too -- a beta.34 record still parses, it simply expires earlier,
    which is the safe direction.
    """
    assert CONFIG_ENTRY_VERSION == 2
    assert STORAGE_VERSION == 2
    assert CLAIM_SCHEMA_VERSION == 2


# ===========================================================================
# 2. A9 -- no third state
# ===========================================================================
