"""beta.40: a campaign terminal may not claim an objective it did not reach.

**The live evidence.** The 2026-09-03 charge campaign closed like this:

    objective_target_kwh     13.100
    objective_realized_kwh    5.939      45 % delivered
    rows_completed               23      of 23
    outcome                 partial      correct, and computed from the energy
    reason   campaign_objective_reached  a claim about the objective, and false

`outcome` was never wrong -- `_close_campaign` computes it here, from the
measurement -- but a reader trusting `reason` would have filed a 45 %-delivered
campaign as a success, and the two fields sat side by side.

**The cause was a scope standing in for a reason.** `_completion_scope` returns
`STOP_SCOPE_CAMPAIGN` for two entirely different endings: the objective was
delivered, or the last planned row closed without it. Both are legitimate, both
stop the same dispatch, so one *scope* is right -- but both call sites then
published `campaign_objective_reached`, which is a statement about the objective
and only one of the two endings supports it.

`window_ended` already exists, already means exactly "the last planned quarter
closed", and is already in `EXECUTION_COMPLETION_STOP_REASONS` -- so the outcome
mapping is untouched and a short campaign still files `partial`, never
`canceled`. No new vocabulary; a synonym would be a sixth alias to disambiguate.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface

pytestmark = pytest.mark.usefixtures("control_surface")

#: The live campaign, so the numbers in the tests are the numbers that happened.
LIVE_TARGET_KWH = 13.100
LIVE_REALISED_KWH = 5.939
LIVE_ROWS = 23


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def open_campaign(
    coordinator, *, target: float, realised: float, rows: int = LIVE_ROWS
):
    """Put an open campaign in place with a frozen target and a realised total."""
    quarter = coordinator._quarter
    assert quarter is not None
    # An explicit id: ``quarter_at`` builds a row with no campaign, and an open
    # campaign is exactly what these tests are about.
    coordinator._campaign_id = "f45d513a019342c9"
    coordinator._campaign_instance_id = "instance-1"
    coordinator._campaign_frozen_target_kwh = target
    coordinator._campaign_quarters_admitted = rows
    coordinator._campaign_objective_rows = rows
    coordinator._campaign_realized_kwh = realised
    coordinator._campaign_started_at = local(NORMAL, 9, 0)
    coordinator._campaign_opened_at = local(NORMAL, 9, 0)
    coordinator._campaign_measurable = True
    coordinator._quarter_battery_kwh = 0.0


# == 1. the reason is decided by the energy, not by the scope ================


# == 2. the terminal record, end to end =====================================
