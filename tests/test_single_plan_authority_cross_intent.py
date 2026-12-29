# ruff: noqa: F811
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
@pytest.mark.parametrize(
    "future_export", [False, True], ids=["export_ended", "export_rows_still_ahead"]
)
async def test_night_charge_of_a_newer_grid_charge_plan_after_a_frozen_net_export_plan(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    option,
    future_export,
):
    """28-12 -> 29-12 02:30Z: A (net_export, admitted 17:45) has export rows 18:00/18:15
    only; the newer grid_charge publication B charges 02:30-04:15 (1.9 kWh/quarter)
    and 05:00. The 02:30 row must be commanded: dispatch on, charge power, kept running.

    Observed (both option values): A's run has ended, nothing is carried, so
    ``carry_forward`` (execution.py, ``carried is None`` branch) admits B as a new run
    and B becomes the governing plan. ``splice_affirmed_plan`` is not involved."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    a_rows = {t(18, 0): 2.0, t(18, 15): 2.0}
    if future_export:
        # As on the installation: the admitted plan still has executable export rows
        # on 29-12 16:15/16:30, so a net_export run is carried through the night.
        a_rows |= {_night(16, 15): 2.0, _night(16, 30): 2.0}
    night = {_night(2, 30) + timedelta(minutes=15 * i): 1.9 for i in range(7)}
    night[_night(5, 0)] = 1.66

    def export(plan_id, issued, start=None, revision=2, campaign="camp-A"):
        return pub(
            start or t(18, 0),
            _night(16, 45),
            a_rows,
            "net_export",
            plan_id,
            campaign_id=campaign,
            issued_at=issued.isoformat(),
            stale_after=(issued + timedelta(minutes=30)).isoformat(),
            revision=revision,
        )

    def charge(start, issued):
        return pub(
            start,
            _night(5, 15),
            night,
            "grid_charge",
            "B",
            campaign_id="camp-B",
            issued_at=issued.isoformat(),
            stale_after=(issued + timedelta(minutes=30)).isoformat(),
        )

    box["targets"] = (export("A", t(17, 40)),)
    await refresh(hass, c, live_surface, t(17, 45, 5))
    await refresh(hass, c, live_surface, t(18, 0, 5))
    await tick(hass, c, live_surface, t(18, 1, 10))
    box["completed"] = True
    if not future_export:
        box["targets"] = (charge(t(18, 30), t(18, 20)),)
        await refresh(hass, c, live_surface, t(18, 30, 5))
        await refresh(hass, c, live_surface, _night(2, 15, 5))
    else:
        # A refresh and a 60 s tick every quarter. Each publishes a newer revision of
        # the export plan (rolling head, revision 46 and up) next to the charge plan B
        # (revision 1), as the installation does; the export run is re-affirmed.
        moment, rev = t(18, 30, 5), 46

        async def quarter(moment, rev):
            head = moment.replace(second=0) + timedelta(minutes=15)
            issued = moment - timedelta(minutes=4)
            box["targets"] = (
                export(f"A-r{rev}", issued, start=head, revision=rev),
                charge(head, issued),
            )
            await refresh(hass, c, live_surface, moment)
            await tick(hass, c, live_surface, moment + timedelta(seconds=65))

        while moment < _night(2, 15, 5):
            await quarter(moment, rev)
            moment += timedelta(minutes=15)
            rev += 1
        # precondition: the export run is carried and governs just before the night
        assert c._carried is not None and c._carried.intent == "net_export"
        assert c._plan.intent == "net_export"
        # 02:15: B's first executable row (02:30) is within the lead
        await quarter(moment, rev)
        head = _night(2, 45)
        box["targets"] = (
            export("A-late", _night(2, 25), start=head, revision=rev + 1),
            charge(head, _night(2, 25)),
        )
    stops = len(_enable_calls(live_surface, "turn_off"))
    blocked = future_export and not option
    expected = "off" if blocked else "on"
    assert await refresh(hass, c, live_surface, _night(2, 30, 5)) == expected
    assert await tick(hass, c, live_surface, _night(2, 31, 10)) == expected
    if blocked:
        # option off: the carried export plan keeps the night rows lp_other_intent
        assert c._plan.plan_id.startswith("A-")
        own = c._plan.row_covering(_night(2, 31))
        assert own is None or not own.executable
        assert len(_enable_calls(live_surface, "turn_on")) == 1
        return

    assert c._plan.plan_id == "B" and c._carried.plan_id == "B"
    assert (
        float(hass.states.get(DISPATCH_POWER).state) < 0
    )  # charge, battery cap 4.7 kW
    row = c._plan.row_covering(_night(2, 31))
    assert row.executable and row.battery_kwh == pytest.approx(1.9)
    assert len(_enable_calls(live_surface, "turn_on")) >= 1
    assert len(_enable_calls(live_surface, "turn_off")) == stops
    if future_export and option:
        # After the night charge the export rows of 29-12 16:15/16:30 are executed
        # when the LP publishes them again. Its own campaign (every LP window start
        # has one): camp-A already ran its course on 28-12, so the old campaign id
        # is never started a second time (``campaign_already_final``).
        for moment in (_night(15, 45, 5), _night(16, 0, 5)):
            head = moment.replace(second=0) + timedelta(minutes=15)
            box["targets"] = (
                export(
                    "A-day",
                    moment - timedelta(minutes=4),
                    start=head,
                    revision=99,
                    campaign="camp-A2",
                ),
            )
            await refresh(hass, c, live_surface, moment)
            await tick(hass, c, live_surface, moment + timedelta(seconds=65))
        assert await refresh(hass, c, live_surface, _night(16, 15, 5)) == "on"
        assert float(hass.states.get(DISPATCH_POWER).state) > 0  # export


# -- the takeover rule itself (execution.cross_intent_takeover_plan_id) ----------


def _takeover(*, idle=True, open_row=False, own_next=False, now=None, intents=None):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.execution import (
        cross_intent_takeover_plan_id,
    )

    now = now or _night(2, 15, 5)

    def row_covering(moment):
        executable = open_row if moment <= now else own_next
        return SimpleNamespace(executable=executable)

    night = {_night(2, 30): 1.9, _night(2, 45): 1.9}
    charge = pub(
        _night(2, 30), _night(3, 0), night, "grid_charge", "B", campaign_id="camp-B"
    )
    return cross_intent_takeover_plan_id(
        SimpleNamespace(row_covering=row_covering),
        SimpleNamespace(intent="net_export", plan_id="A"),
        (charge,),
        now,
        executable_intents=intents or frozenset({"grid_charge", "net_export"}),
        dispatch_idle=idle,
    )


def test_takeover_when_idle_nothing_open_and_row_within_the_lead():
    assert _takeover() == "B"


def test_no_takeover_while_a_dispatch_is_active():
    """No double dispatch: an active dispatch is never handed to another plan."""
    assert _takeover(idle=False) is None


def test_no_takeover_with_an_open_executable_row_of_the_admitted_plan():
    """No direction change inside a quarter the admitted plan is executing."""
    assert _takeover(open_row=True) is None


def test_no_takeover_when_the_admitted_plan_has_an_executable_row_in_that_quarter():
    assert _takeover(own_next=True) is None


def test_no_takeover_outside_the_lead_or_for_a_gated_intent():
    assert _takeover(now=_night(1, 45, 5)) is None
    assert _takeover(intents=frozenset({"net_export"})) is None


# -- reverse direction: grid_charge run first, net_export rows afterwards -------


@pytest.mark.parametrize(
    "export_campaign",
    ["camp-A2", "camp-A"],
    ids=["new_campaign", "same_campaign_as_the_taken_over_run"],
)
@pytest.mark.parametrize(
    "charge_window_end",
    [_night(5, 15), _night(16, 45)],
    ids=["charge_run_ended", "charge_run_still_carried"],
)
async def test_export_rows_of_the_newest_publication_after_a_grid_charge_takeover(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    charge_window_end,
    export_campaign,
):
    """29-12 02:15Z: a grid_charge publication takes over the carried net_export run
    (D-0518). The newest publication then carries net_export rows 16:15/16:30Z.
    With ``execution_single_authority`` ON they must be executable (not
    ``lp_other_intent``) and an export command must be issued at 16:15, also when the
    charge run is still carried (its window lasts until 16:45Z)."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    c.config = replace(c.config, execution_single_authority=True)
    night = {_night(2, 30) + timedelta(minutes=15 * i): 1.9 for i in range(7)}
    night[_night(5, 0)] = 1.66
    export_rows = {_night(16, 15): 2.0, _night(16, 30): 2.0}

    def meta(issued):
        return {
            "issued_at": issued.isoformat(),
            "stale_after": (issued + timedelta(minutes=30)).isoformat(),
        }

    def export(issued, start):
        return pub(
            start,
            _night(16, 45),
            export_rows,
            "net_export",
            "A-newest",
            campaign_id=export_campaign,
            revision=99,
            **meta(issued),
        )

    def charge(issued, start):
        return pub(
            start,
            charge_window_end,
            night,
            "grid_charge",
            "B",
            campaign_id="camp-B",
            **meta(issued),
        )

    # frozen export run A (admitted 17:45, export rows 18:00/18:15 only)
    box["targets"] = (
        pub(
            t(18, 0),
            _night(16, 45),
            {t(18, 0): 2.0, t(18, 15): 2.0},
            "net_export",
            "A",
            campaign_id="camp-A",
            revision=2,
            **meta(t(17, 40)),
        ),
    )
    await refresh(hass, c, live_surface, t(17, 45, 5))
    await refresh(hass, c, live_surface, t(18, 0, 5))
    await tick(hass, c, live_surface, t(18, 1, 10))
    box["completed"] = True
    box["targets"] = (charge(t(18, 20), t(18, 30)),)
    await refresh(hass, c, live_surface, t(18, 30, 5))
    await refresh(hass, c, live_surface, _night(2, 15, 5))
    assert await refresh(hass, c, live_surface, _night(2, 30, 5)) == "on"
    assert c._plan.plan_id == "B" and c._carried.intent == "grid_charge"
    assert float(hass.states.get(DISPATCH_POWER).state) < 0

    # the day: the newest publication only carries the export rows of 16:15/16:30
    for moment in (_night(15, 45, 5), _night(16, 0, 5)):
        head = moment.replace(second=0) + timedelta(minutes=15)
        box["targets"] = (export(moment - timedelta(minutes=4), head),)
        await refresh(hass, c, live_surface, moment)
        await tick(hass, c, live_surface, moment + timedelta(seconds=65))
    assert await refresh(hass, c, live_surface, _night(16, 15, 5)) == "on"
    await tick(hass, c, live_surface, _night(16, 16, 10))
    for moment in (_night(16, 16), _night(16, 31)):
        row = c._plan.row_covering(moment)
        assert row is not None and row.executable, c._plan.rows
        assert row.not_executable != "lp_other_intent"
    assert c._plan.plan_id == "A-newest"
    assert float(hass.states.get(DISPATCH_POWER).state) > 0  # export, not charge
