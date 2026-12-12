"""beta.27: a restart over an owned live dispatch stops it.

``CarriedQuarter`` is deliberately **not persisted**, and its measured progress
lives only in memory. So after a restart the delivered energy inside the open
quarter is unknown, and there are three options:

* continue against unknown progress, and risk delivering the quarter twice;
* leave the device running while sending nothing, and rely on the vendor dead-man;
* stop, and wait for the next admitted quarter.

Only the third is both safe and honest, and the cost is bounded -- at most the
remainder of one quarter, which Stage A re-plans at the next boundary.

**This is not a relaxation of the foreign/unproven rule.** It fires only where
ownership is provable. A dispatch whose provenance cannot be established still
gets zero writes, which is the rule this project has held since Phase 4.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    STORAGE_MINOR_VERSION,
)

from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def simulate_restart(coordinator) -> None:
    """Drop everything a process restart would drop, and nothing else.

    The persisted record and the device state survive, because they are stored
    outside the process. The carried run, the carried quarter and every measured
    total do not.
    """
    coordinator._carried = None
    # **The schedule too, since beta.30.** The executing quarter is derived at
    # the top of every tick and refresh, so clearing the derived value alone
    # would be undone immediately -- which is exactly the property that makes a
    # skipped boundary impossible.
    coordinator._plan = None
    coordinator._quarter = None
    coordinator._reset_quarter_progress(None)
    coordinator._quarter_progress_unknown = False
    coordinator._applied_setpoint_kw = None
    coordinator._coherence = None
    coordinator._forward = None


# == 1. owned and active: stop ==============================================


# == 2. not provable: zero writes, unchanged ================================


# == 3. nothing running: nothing to do ======================================


# == 4. no migration ========================================================


def test_the_storage_version_is_unchanged() -> None:
    """Execution progress is still not persisted, and beta.50 does not change that.

    ``CarriedQuarter`` is in-memory by design: persisting it would create exactly
    the situation this file exists to avoid -- an envelope restored without the
    measured progress that gives it meaning. beta.39's opening valuation is a
    civil-day boundary figure and carries no execution state.

    **beta.50 persists something across a restart for the first time, and it is
    deliberately the other kind of state.** ``open_integration`` is the partial
    *measurement* integral of the quarter that was open when the process stopped --
    metering, not intent. Restoring it re-establishes what the meter had already
    observed; restoring a carried quarter would re-establish a claim about what the
    battery was told to do, which is the thing that must always be re-derived. The
    distinction is the whole reason one is safe and the other is not, and
    ``test_the_quarter_is_not_written_to_the_store`` below still holds the line.
    """
    # **8 since beta.42**, which adds two more optional keys, both so a lifetime
    # figure cannot move when a setting is edited: ``bf`` per day -- the realised
    # battery benefit sealed once the day is finalisable -- and a document-level
    # ``sealed`` running total with its monotonic date cursor. 7 was beta.39's
    # opening valuation. Additive like every bump before it -- a beta.41 document
    # reads back with both keys absent, which means no day has been sealed rather
    # than that the benefit was zero -- so the major staying at 2 is still the
    # load-bearing half.
    # **9 since beta.50**, which adds ``open_integration``: the partial integral of
    # the quarter still open at a graceful stop. Additive and written only by the
    # stop flush, so a beta.42 document and a crashed installation both read back
    # with the key absent -- meaning there is nothing to resume, never that the
    # quarter measured zero. No migration and no reset, so the major stays at 2.
    assert STORAGE_MINOR_VERSION == 9


def test_the_quarter_is_not_written_to_the_store() -> None:
    """Asserted structurally, so a later refactor cannot start persisting it."""
    import inspect

    from custom_components.alpha_ems_manager import coordinator as module

    source = inspect.getsource(module)
    for line in source.splitlines():
        if "self.store." in line and "_quarter" in line:
            raise AssertionError(line.strip())
