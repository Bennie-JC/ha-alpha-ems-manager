# ruff: noqa: F811
"""The #4400 AC-5 gate leaves legitimate continuations alone.

AC-5 refuses a run-built order while the governing schedule has no executable
row for the open quarter. It applies only to a schedule that governs that
quarter: one whose first row has begun, or one admitted no later than the
quarter's admission lookback. A schedule admitted later in the quarter (re-
anchored to the next boundary) does not govern the quarter in progress, so the
run keeps commanding it as before #4400. Real coordinator, refresh and 60 s tick
against a simulated inverter; all data is synthetic.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import PLAN_ADMISSION_LOOKBACK_SECONDS
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface, live_surface  # noqa: F401
from .test_execution_single_plan_authority import (
    _charging,
    _enable_calls,
    _first_refresh_targets,
    _self_consume_then_charge,
    _soc,
    pub,
    refresh,
    setup,
    state,
    t,
    tick,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

RECOVERY = {"purchase_class": "reserve_recovery_buy"}


def _schedule(start, admitted_at, end=None):
    return SimpleNamespace(
        ends_at=end or start + timedelta(hours=2),
        admitted_at=admitted_at,
        has_opened=lambda moment: moment >= start,
    )


@pytest.mark.parametrize(
    ("label", "schedule", "now", "expected"),
    [
        ("no schedule", None, t(10, 5), False),
        ("ended", _schedule(t(9, 0), t(9, 0, 5), end=t(10, 0)), t(10, 5), False),
        ("opened", _schedule(t(10, 0), t(10, 3)), t(10, 5), True),
        ("admitted before the quarter", _schedule(t(10, 30), t(9, 59)), t(10, 5), True),
        ("admitted at the boundary", _schedule(t(10, 15), t(10, 0, 5)), t(10, 5), True),
        (
            "admitted at the end of the lookback",
            _schedule(
                t(10, 15), t(10, 0) + timedelta(seconds=PLAN_ADMISSION_LOOKBACK_SECONDS)
            ),
            t(10, 5),
            True,
        ),
        (
            "admitted just after the lookback",
            _schedule(
                t(10, 15),
                t(10, 0) + timedelta(seconds=PLAN_ADMISSION_LOOKBACK_SECONDS + 1),
            ),
            t(10, 5),
            False,
        ),
        ("admitted mid-quarter", _schedule(t(10, 15), t(10, 5)), t(10, 6), False),
        (
            "next quarter after a mid-quarter admission",
            _schedule(t(10, 15), t(10, 5)),
            t(10, 15),
            True,
        ),
    ],
)
def test_which_schedule_governs_the_open_quarter(label, schedule, now, expected):
    """Every edge of ``_governs_open_quarter``, the scope of the AC-5 gate."""
    assert AlphaEmsCoordinator._governs_open_quarter(schedule, now) is expected, label


async def test_recovery_charge_below_the_reserve_starts_under_the_narrowed_gate(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """(a) Below the reserve, a recovery publication taken in mid-quarter (10:05,
    outside the lookback) is re-anchored to 10:15. The run charges the rest of
    10:00 and runs on into the schedule's own rows: one start, no stop."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    _soc(hass, 2)
    box["targets"] = (
        pub(
            t(10, 0),
            t(14, 0),
            {t(10, 0): 2.0, t(10, 15): 2.0, t(10, 30): 2.0},
            pid="R",
            **RECOVERY,
        ),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 5))
    assert c._plan is not None and not c._plan.has_opened(t(10, 5))
    assert state(hass, c) == "on", "the gate refused the recovery charge"
    assert await tick(hass, c, live_surface, t(10, 6, 10)) == "on"
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert c._quarter is not None and c._quarter.quarter_start == t(10, 15)
    await refresh(hass, c, live_surface, t(10, 30, 5))
    assert await tick(hass, c, live_surface, t(10, 31, 10)) == "on"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []


async def test_recovery_charge_below_the_reserve_continues_over_its_boundaries(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """(a) A recovery schedule admitted at the boundary runs on over three
    boundaries below the reserve, each refresh republishing it: one start."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    _soc(hass, 2)
    box["targets"] = (
        pub(
            t(10, 0),
            t(14, 0),
            {t(10, 0): 2.0, t(10, 15): 2.0, t(10, 30): 2.0, t(10, 45): 2.0},
            pid="R",
            **RECOVERY,
        ),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(9, 45, 5))
    for boundary in (t(10, 0), t(10, 15), t(10, 30), t(10, 45)):
        await refresh(hass, c, live_surface, boundary + timedelta(seconds=5))
        assert (
            await tick(hass, c, live_surface, boundary + timedelta(seconds=70)) == "on"
        ), boundary
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []


async def test_evening_peak_discharge_continues_into_the_next_window(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """(b) An export run in the evening peak continues into the next window of a
    newer publication (taken at the 18:30 boundary), and a publication in the
    middle of a quarter does not stop or refuse it: one start, no stop."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("export", 6.0)
    )
    box["targets"] = (
        pub(
            t(18, 0),
            t(22, 0),
            {t(18, 0): 1.5, t(18, 15): 1.5},
            intent="net_export",
            pid="E1",
        ),
    )
    await refresh(hass, c, live_surface, t(17, 45, 5))
    await refresh(hass, c, live_surface, t(18, 0, 5))
    assert await tick(hass, c, live_surface, t(18, 1, 10)) == "on"
    await refresh(hass, c, live_surface, t(18, 15, 5))
    assert await tick(hass, c, live_surface, t(18, 16, 10)) == "on"
    # The next window, from a newer publication taken in mid-quarter: it changes
    # nothing in the quarter in progress.
    box["targets"] = (
        pub(
            t(18, 30),
            t(22, 0),
            {t(18, 30): 1.5, t(18, 45): 1.5},
            intent="net_export",
            pid="E2",
        ),
    )
    await refresh(hass, c, live_surface, t(18, 22))
    assert await tick(hass, c, live_surface, t(18, 23, 10)) == "on"
    for boundary in (t(18, 30), t(18, 45)):
        await refresh(hass, c, live_surface, boundary + timedelta(seconds=5))
        assert (
            await tick(hass, c, live_surface, boundary + timedelta(seconds=70)) == "on"
        ), boundary
        assert c._plan.plan_id == "E2"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []


@pytest.mark.parametrize("first", ["republished", "completed_empty", "incomplete"])
async def test_hold_then_charge_within_seconds_gives_one_start_over_quarters(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    first,
):
    """The 05:15/06:00 UTC shape: the first refresh of the quarter decides a
    0 kW hold, the charge publication follows seconds later inside the lookback.
    It starts once and runs its rows over several quarters, with no extra
    start/stop pair in any quarter."""
    c, box = await setup(
        hass, config_data, frank, live_surface, _self_consume_then_charge
    )
    earlier = pub(t(10, 0), t(10, 15), {t(10, 0): 2.0}, pid="A")
    box["targets"] = (earlier,)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    starts_before = len(_enable_calls(live_surface, "turn_on"))
    stops_before = len(_enable_calls(live_surface, "turn_off"))
    _first_refresh_targets(box, first, earlier)
    await refresh(hass, c, live_surface, t(10, 15, 5))
    await tick(hass, c, live_surface, t(10, 15, 9))
    box["targets"] = (
        pub(
            t(10, 15),
            t(14, 0),
            {t(10, 15): 2.0, t(10, 30): 2.0, t(10, 45): 2.0},
            pid="B",
        ),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 11))
    starts = []
    stops = []
    for boundary in (t(10, 15), t(10, 30), t(10, 45)):
        if boundary != t(10, 15):
            await refresh(hass, c, live_surface, boundary + timedelta(seconds=5))
        await tick(hass, c, live_surface, boundary + timedelta(seconds=70))
        assert _charging(hass), boundary
        await tick(hass, c, live_surface, boundary + timedelta(minutes=14, seconds=10))
        starts.append(len(_enable_calls(live_surface, "turn_on")))
        stops.append(len(_enable_calls(live_surface, "turn_off")))
    # At most one start from 10:15 on (none when A's run carried straight on),
    # never a stop, and nothing more in the later quarters.
    assert starts[0] - starts_before <= 1, starts
    assert starts == [starts[0]] * 3, starts
    assert stops == [stops_before] * 3, (stops_before, stops)
    assert c._plan.plan_id == "B"
