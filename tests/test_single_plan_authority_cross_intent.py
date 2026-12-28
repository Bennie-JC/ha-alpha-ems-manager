# ruff: noqa: F811, E501
"""Frozen ``net_export`` plan, then a newer ``grid_charge`` publication (28-12).

On the installation (28-12, 20:22 UTC) the admitted net_export plan f5abe298
(rev 2, ends 29-12 16:45Z) has only export rows; its night rows 02:30-05:00Z are
``not_executable lp_other_intent``. The newer LP publication charges those quarters
(about 7 kW). Real coordinator, refresh and 60 s tick on a fixed clock; synthetic data.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import (
    _enable_calls,
    pub,
    refresh,
    setup,
    t,
    tick,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

DISPATCH_POWER = "input_number.alphaess_helper_dispatch_power"
DAY = timedelta(days=1)


def _night(h, m, s=0):
    return t(h, m, s) + DAY


@pytest.mark.parametrize("option", [True, False], ids=["single_authority", "frozen"])
async def test_night_charge_of_a_newer_grid_charge_plan_after_a_frozen_net_export_plan(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    option,
):
    """28-12 -> 29-12 02:30Z: A (net_export, admitted 17:45) has export rows 18:00/18:15
    only; the newer grid_charge publication B charges 02:30-04:15 (1.9 kWh/quarter)
    and 05:00. The 02:30 row must be commanded: dispatch on, charge power, kept running.

    Observed (both option values): A's run has ended, nothing is carried, so
    ``carry_forward`` (execution.py, ``carried is None`` branch) admits B as a new run
    and B becomes the governing plan. ``splice_affirmed_plan`` is not involved."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    a = pub(
        t(18, 0),
        _night(16, 45),
        {t(18, 0): 2.0, t(18, 15): 2.0},
        "net_export",
        "A",
        campaign_id="camp-A",
    )
    night = {_night(2, 30) + timedelta(minutes=15 * i): 1.9 for i in range(7)}
    night[_night(5, 0)] = 1.66
    b = pub(
        t(18, 30),
        _night(5, 15),
        night,
        "grid_charge",
        "B",
        campaign_id="camp-B",
        issued_at=t(18, 20).isoformat(),
    )
    box["targets"] = (a,)
    await refresh(hass, c, live_surface, t(17, 45, 5))
    await refresh(hass, c, live_surface, t(18, 0, 5))
    await tick(hass, c, live_surface, t(18, 1, 10))
    box["targets"] = (b,)
    box["completed"] = True
    await refresh(hass, c, live_surface, t(18, 30, 5))
    await refresh(hass, c, live_surface, _night(2, 15, 5))
    stops = len(_enable_calls(live_surface, "turn_off"))
    assert await refresh(hass, c, live_surface, _night(2, 30, 5)) == "on"
    assert await tick(hass, c, live_surface, _night(2, 31, 10)) == "on"

    assert c._plan.plan_id == "B" and c._carried.plan_id == "B"
    assert (
        float(hass.states.get(DISPATCH_POWER).state) < 0
    )  # charge, battery cap 4.7 kW
    row = c._plan.row_covering(_night(2, 31))
    assert row.executable and row.battery_kwh == pytest.approx(1.9)
    assert len(_enable_calls(live_surface, "turn_on")) >= 1
    assert len(_enable_calls(live_surface, "turn_off")) == stops
