"""beta.35: the two public entities answer the question they are named for.

**Both were wrong on 2026-08-29 at the same instant, and in opposite directions.**
A 10 kW export was physically running, the meter was 8.7 kW negative, and:

* ``Economic Action`` read ``idle`` -- because it asked Stage A, whose horizon head
  is ``elapsed + 1`` and therefore describes the *next* interval and structurally
  never the one in progress;
* ``Next Planned Action`` read ``charge`` -- because it took the first run *after*
  the head, which skipped the Sell about to start at 19:45 and reported tomorrow's
  refill instead.

beta.35 gives each entity to the layer that can answer it: the present tense is a
Stage-B fact, the future tense is a Stage-A one. Neither entity may report the
other's tense, and neither may let its state and its attributes describe different
runs -- itself a beta.34 fault, with ``idle`` published beside a window, an energy
and a price all describing a sale planned for 21:00.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_NET_EXPORT,
    OWNERSHIP_OWNED,
)

from .beta35_trace import CAMPAIGN_ID
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


class _Surface:
    """A coordinator stand-in carrying one solved outcome and one control report.

    Only the container is a stub. The outcome comes from the production solver and
    the execution block is shaped exactly as ``_build_control_report`` publishes
    it, because the whole point of these entities is what they do with real
    payloads.
    """

    #: Read by ``_economic_blocked_reason``; nothing is blocked in these fixtures.
    economic_blocked_reason = ""

    def lp_plan_view(self):
        """The legacy DP steers in these fixtures: no LP plan view."""
        return None

    def display_plan_view(self):
        return None

    def __init__(self, outcome=None, control: dict | None = None) -> None:
        self.data = {"economic": outcome, "control": control or {}}


def _executing_export(
    *, ownership: str = OWNERSHIP_OWNED, mode: str = "active"
) -> dict:
    """Return a control report describing an admitted, open export quarter."""
    return {
        "mode": mode,
        "execution": {
            "quarter": {"intent": EXECUTION_INTENT_NET_EXPORT},
            "purpose": "export",
            "state": "executing",
            "plan_id": "5a4f54a741429531",
            "ownership": {"state": ownership},
            "target": {"grid_target_kwh": 5.05},
            "progress": {"objective_realized_kwh": 1.92},
            "open_campaign": {
                "campaign_id": CAMPAIGN_ID,
                "frozen_target_kwh": 5.05,
                "started_at": "2026-08-29T19:45:00+02:00",
            },
            "carried": {"run": {"run_id": "b960f9b5e1d9e4cb"}},
            "power": {"applied_kw": 10.0},
        },
    }


# ===========================================================================
# 1. Economic Action -- the present tense, read from the execution surface
# ===========================================================================


# ===========================================================================
# 2. Next Planned Action -- the future tense, read from the plan
# ===========================================================================
