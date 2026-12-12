"""beta.40 Gate 3: absorbed production is not progress against an objective.

**The correctness gate of the release, and the one whose failure mode is a killed
campaign rather than a lost kilowatt-hour.**

`_completion_scope` ends a campaign when its realised total reaches the target it
froze at first activation. That total is summed from each row's *objective*. If
free production stored above a row's objective were counted into it, a sunny
afternoon would drive the figure past a target the campaign had not finished buying
towards, and Stage B would announce `campaign_complete` on a live campaign.

On the 2026-09-03 capture the frozen target was 13.1 kWh against 12.6144 kWh of
pack headroom, so the pack ceiling happens to sit half a kilowatt-hour below the
trip point -- which is precisely why this is closed by construction rather than
left to a coincidence.

The split is `objective = min(total, allowance)` and `absorbed = total - objective`,
derived rather than integrated: crediting the objective first and capping it hard
gives `obj = min(T, A)` for any sequence of increments, and an opened quarter's
allowance cannot move. So there is no second accumulator to reset, capture, restore
or lose across a stop -- and the capture tuples in the coordinator are positional.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from .beta40_trace import ROW_BATTERY_KWH
from .test_beta24_live_charge import LiveSurface
from .test_beta27_quarter_execution import quarter_at

pytestmark = pytest.mark.usefixtures("control_surface")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


def authorised_row(hour: int, minute: int, *, battery: float = ROW_BATTERY_KWH):
    """Return the capture's row shape, with Stage A's retention verdict on it."""
    from dataclasses import replace

    return replace(
        quarter_at(hour, minute, battery=battery, authorised=0.04),
        retention_authorised=True,
    )


# == 1. the identity =======================================================


# == 2. the campaign is judged on the objective alone =====================


# == 3. the completed row records both, and they still sum ================


# == 4. the derivation is equivalent to integrating =======================
