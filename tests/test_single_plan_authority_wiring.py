# ruff: noqa: F811, E501
"""``splice_plan`` wired into the affirm path (#4513), behind execution_single_authority.

Real coordinator, refresh and 60 s tick against a simulated inverter on a fixed
clock (``refresh_at`` / ``frozen``); all data is synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, t, tick

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


def _rows(c) -> list[tuple]:
    return [
        (r.start, r.battery_kwh, r.grid_export_target_kwh, r.not_executable)
        for r in c._plan.rows
    ]


async def _scenario(hass, config_data, frank, surface, *, option, first, second):
    """A runs; B (newer, same intent, other id) arrives in the open quarter."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    box["targets"] = (first,)
    await refresh(hass, c, surface, t(17, 45, 5))
    await refresh(hass, c, surface, t(18, 0, 5))
    await tick(hass, c, surface, t(18, 1, 10))
    identity = (c._carried.run_id, c._carried.admission_key, c._plan.plan_id)
    box["targets"] = (second,)
    return c, box, identity


def _a():
    return pub(
        t(18, 0),
        t(20, 0),
        {t(18, 0): 2.0, t(19, 0): 2.0},
        "net_export",
        "A",
        campaign_id="camp-A",
    )


def _b(rows=None):
    return pub(
        t(18, 15),
        t(20, 0),
        rows or {t(18, 30): 1.27, t(19, 0): 2.0},
        "net_export",
        "B",
        campaign_id="camp-B",
    )


async def test_option_on_executes_the_export_row_of_the_newer_plan(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-2, AC-3 (18:30 case), AC-4, AC-5, AC-7: the gap quarter takes B's export row."""
    c, _box, identity = await _scenario(
        hass, config_data, frank, live_surface, option=True, first=_a(), second=_b()
    )
    # mid-quarter publication: the open quarter is untouched (AC-6)
    open_before = (_rows(c)[0], c._quarter.quarter_start, c._quarter.battery_target_kwh)
    await refresh(hass, c, live_surface, t(18, 7, 5))
    assert (_rows(c)[0], c._quarter.quarter_start, c._quarter.battery_target_kwh) == (
        open_before
    )
    await refresh(hass, c, live_surface, t(18, 15, 5))
    row = {r.start: r for r in c._plan.rows}[t(18, 30)]
    assert row.executable and row.grid_export_target_kwh == pytest.approx(1.27)
    assert (c._carried.run_id, c._carried.admission_key, c._plan.plan_id) == identity
    assert c._splice_state["ran"] is True
    assert c._splice_state["from_plan_id"] == "B"
    await refresh(hass, c, live_surface, t(18, 30, 5))
    assert c._quarter is not None and c._quarter.quarter_start == t(18, 30)
    assert c._quarter.grid_export_target_kwh == pytest.approx(1.27)
    # the tick reads the same plan the refresh derived the quarter from
    await tick(hass, c, live_surface, t(18, 31, 10))
    assert c._plan.row_covering(t(18, 31)).grid_export_target_kwh == pytest.approx(1.27)
    assert not c._admission_abandoned(c._plan)
    assert identity[1] not in c._abandoned_admissions


async def test_option_on_17_45_case_gives_an_executable_row(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-3: a hold gap at 17:45 is filled by the newer plan's export row."""
    first = pub(
        t(17, 0),
        t(19, 0),
        {t(17, 0): 2.0, t(18, 30): 2.0},
        "net_export",
        "A",
        campaign_id="camp-A",
    )
    second = pub(
        t(17, 30),
        t(19, 0),
        {t(17, 45): 1.0, t(18, 30): 2.0},
        "net_export",
        "B",
        campaign_id="camp-B",
    )
    c, box = await setup(hass, config_data, frank, live_surface, None)
    c.config = replace(c.config, execution_single_authority=True)
    box["targets"] = (first,)
    await refresh(hass, c, live_surface, t(16, 45, 5))
    await refresh(hass, c, live_surface, t(17, 0, 5))
    box["targets"] = (second,)
    await refresh(hass, c, live_surface, t(17, 15, 5))
    await refresh(hass, c, live_surface, t(17, 30, 5))
    row = {r.start: r for r in c._plan.rows}[t(17, 45)]
    assert row.executable and row.grid_export_target_kwh == pytest.approx(1.0)


async def test_option_off_leaves_the_schedule_as_it_was(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-1: default OFF, the same scenario never splices and no diagnostics run."""
    c, _box, _ = await _scenario(
        hass, config_data, frank, live_surface, option=False, first=_a(), second=_b()
    )
    await refresh(hass, c, live_surface, t(18, 15, 5))
    await refresh(hass, c, live_surface, t(18, 30, 5))
    assert c._splice_state is None
    assert c._plan.plan_id == "A"
    row = {r.start: r for r in c._plan.rows}[t(18, 30)]
    assert not row.executable and row.not_executable == "lp_other_intent"
    assert c._quarter is None
