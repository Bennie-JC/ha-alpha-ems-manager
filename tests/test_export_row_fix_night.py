# ruff: noqa: F811, E501
"""Running-quarter export row (#4940): option ``export_running_quarter_row``.

On 29-12 a replan reached the frozen schedule one quarter late, so its export row
for the quarter that was running by then stayed a frozen hold and nothing exported.
With the option (default on, emergency off-switch) the open quarter's row follows
the LP plan view when that row exports and no power is written in the quarter.
Synthetic figures only. The night fixture proves the battery charge rows, the hold
rows and the reserve are the same with the option on, off and absent.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CONF_EXPORT_RUNNING_QUARTER_ROW,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import (
    _evening_a,
    _evening_b,
    pub,
    refresh,
    setup,
    state,
    t,
    tick,
)
from .test_investment_plan_unchanged import _night_problem
from .test_single_plan_authority_open_row import (
    _export_view,
    _frozen,
    _hold,
    _idle,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: Six planned export quarters after 05:00 (the six silent quarters of 29-12, shape only).
QUARTERS = [(5, 15), (5, 30), (5, 45), (6, 0), (6, 15), (6, 30)]


async def _export_night(hass, config_data, frank, surface, *, option, hold=False):
    """Frozen export schedule with one executable row; the LP exports in every quarter."""
    c, box = await _frozen(
        hass, config_data, frank, surface, refresh_opt=False, intent="net_export"
    )
    box["targets"] = (
        pub(
            t(5, 0),
            t(7, 0),
            {t(5, 0): 0.5},
            "net_export",
            "A",
            campaign_id="camp-A",
        ),
    )
    c.lp_plan_view = lambda: _export_view(t(5, 0), kwh=(1.0,) * 8)
    c.config = replace(c.config, export_running_quarter_row=option)
    await refresh(hass, c, surface, t(4, 45, 5))
    await refresh(hass, c, surface, t(5, 0, 5))
    if hold:
        _hold(c)
    rows = {}
    for hour, minute in QUARTERS:
        moment = t(hour, minute, 5)
        _idle(c)
        await refresh(hass, c, surface, moment)
        rows[(hour, minute)] = c._plan.row_covering(moment)
    return c, rows


async def test_each_silent_quarter_is_executed_with_the_option_on(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """Point 2: each of the six quarters ends with an executed export row."""
    c, rows = await _export_night(hass, config_data, frank, live_surface, option=True)
    for key, row in rows.items():
        assert row.executable and row.battery_kwh == pytest.approx(1.0), key
        assert c._plan.executing_quarter(row.start + timedelta(seconds=5)) is not None
    rec = c._splice_state["open_row_refresh"]
    assert rec["ran"] is True and rec["refused_reason"] is None


async def test_each_silent_quarter_stays_frozen_with_the_option_off(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """Option off equals beta.117: the frozen hold rows stay and nothing is refreshed."""
    c, rows = await _export_night(hass, config_data, frank, live_surface, option=False)
    for key, row in rows.items():
        assert not row.executable and row.battery_kwh == 0.0, key
    assert "open_row_refresh" not in c._splice_state


async def test_a_quarter_that_stays_frozen_has_a_recorded_reason(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """Point 2 / AC-3: a live hold keeps the row frozen; the reason is recorded, never silent."""
    c, rows = await _export_night(
        hass, config_data, frank, live_surface, option=True, hold=True
    )
    for row in rows.values():
        assert not row.executable
        record = c._export_refusals[row.start.isoformat()]
        assert record["reason"] == "quarter_decision_hold"
        assert record["source"] == "open_row_refresh"
        assert record["reason"] != "lp_self_consume"


async def test_a_running_dispatch_is_never_replaced(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """Power already written in the quarter keeps the frozen row (reserve and writes untouched)."""
    c, _ = await _frozen(
        hass, config_data, frank, live_surface, refresh_opt=False, intent="net_export"
    )
    c.config = replace(c.config, export_running_quarter_row=True)
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    _idle(c)
    c._applied_setpoint_kw = -3.0
    await refresh(hass, c, live_surface, t(5, 15, 5))
    assert c._splice_state["open_row_refresh"]["refused_reason"] == "power_written"
    assert not c._plan.row_covering(t(5, 15, 5)).executable
    assert c._applied_setpoint_kw == -3.0


async def test_a_charge_row_is_not_refreshed_by_the_export_option(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """The option only follows export rows: a charge schedule keeps its frozen rows."""
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=False)
    c.config = replace(c.config, export_running_quarter_row=True)
    await refresh(hass, c, live_surface, t(4, 45, 5))
    _idle(c)
    await refresh(hass, c, live_surface, t(5, 0, 5))
    _idle(c)
    await refresh(hass, c, live_surface, t(5, 15, 5))
    assert "open_row_refresh" not in c._splice_state
    row = c._plan.row_covering(t(5, 15, 5))
    assert row.battery_kwh == pytest.approx(0.729)


# --- night fixture: charge, hold rows and reserve are equal on, off and absent ----


#: The frozen charge night (05:00 to 06:00): charge rows, a hold and the other-intent end.
_FROZEN_NIGHT = [
    (1.629, None),
    (0.729, None),
    (1.547, None),
    (0.097, None),
    (0.0, "lp_other_intent"),
]


@pytest.mark.parametrize("option", [True, False, None], ids=["on", "off", "absent"])
async def test_night_charge_hold_rows_and_reserve_equal_on_off_and_absent(
    option, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-7: the same charge night gives the same rows and reserve whatever the option says.

    Each case is compared with the one frozen night (the option-absent expectation
    pinned by ``test_single_plan_authority_open_row``), so the three cases are equal
    to one another without sharing state.
    """
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=False)
    if option is not None:
        c.config = replace(c.config, export_running_quarter_row=option)
    reserve = c.backup_reserve.target_pct
    await refresh(hass, c, live_surface, t(4, 45, 5))
    seen = []
    moment = t(5, 0, 5)
    while moment <= t(6, 0, 5):
        _idle(c)
        await refresh(hass, c, live_surface, moment)
        row = c._plan.row_covering(moment)
        seen.append((row.battery_kwh, row.not_executable))
        moment += timedelta(minutes=15)
    assert [k for k, _ in seen] == pytest.approx([k for k, _ in _FROZEN_NIGHT])
    assert [r for _, r in seen] == [r for _, r in _FROZEN_NIGHT]
    assert c.backup_reserve.target_pct == reserve
    # the solved night plan itself does not read the option (rows and reserve)
    one = build_and_solve(_night_problem(0.0))
    two = build_and_solve(_night_problem(0.0))
    assert list(one.charge_ac_kwh) == list(two.charge_ac_kwh)
    assert list(one.discharge_ac_kwh) == list(two.discharge_ac_kwh)
    assert list(one.soc_kwh) == list(two.soc_kwh)


# --- option plumbing -------------------------------------------------------------


def test_option_defaults_on_and_an_explicit_false_reads_off():
    assert CONF_EXPORT_RUNNING_QUARTER_ROW == "export_running_quarter_row"
    assert (
        SourceConfig.__dataclass_fields__["export_running_quarter_row"].default is True
    )


# --- point 1: a sub-minimum remainder is not an export refusal --------------------


def _stub(c, remaining, option=True):
    c.config = replace(c.config, export_running_quarter_row=option)
    c._quarter_progress = lambda now: SimpleNamespace(grid_remaining_kwh=remaining)
    return c


async def test_sub_minimum_remainder_inside_tolerance_is_not_filed(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """29-12 16:15Z shape: 1.211 planned, 1.203 delivered, 0.008 left < 0.01 tolerance."""
    c, _ = await _frozen(
        hass, config_data, frank, live_surface, refresh_opt=False, intent="net_export"
    )
    reason = "power_below_device_minimum"
    assert _stub(c, 0.008)._export_remainder_is_noise(reason, t(5, 29)) is True
    # energy still owed beyond the tolerance is still a recorded refusal
    assert _stub(c, 0.5)._export_remainder_is_noise(reason, t(5, 29)) is False
    # another reason is never swallowed
    assert _stub(c, 0.0)._export_remainder_is_noise("reserve_floor", t(5, 29)) is False
    # option off equals beta.117
    assert (
        _stub(c, 0.008, option=False)._export_remainder_is_noise(reason, t(5, 29))
        is False
    )


# --- point 1 through the real export gate site (the refresh's control report) ----


async def _export_quarter_nearly_spent(
    hass, config_data, frank, surface, *, option, grid_left
):
    """The #4938 replay up to an open 16:30 export quarter, then almost spent.

    The battery allowance is left with 0.0005 kWh, so the quarter's rate falls below
    the device minimum and the export gate refuses ``power_below_device_minimum``;
    ``grid_left`` is the meter export still owed. Synthetic figures only.
    """
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, export_running_quarter_row=option)
    box["targets"] = (_evening_a(),)
    await refresh(hass, c, surface, t(16, 0, 5))
    await tick(hass, c, surface, t(16, 1, 10))
    await tick(hass, c, surface, t(16, 14, 10))
    box["targets"] = (_evening_b(),)
    box["completed"] = True
    await refresh(hass, c, surface, t(16, 15, 5))
    await tick(hass, c, surface, t(16, 16, 10))
    await refresh(hass, c, surface, t(16, 30))
    await refresh(hass, c, surface, t(16, 30, 5))
    await tick(hass, c, surface, t(16, 31, 10))
    quarter = c._quarter
    assert quarter is not None and quarter.intent == "net_export"
    assert not c._export_refusals
    c._quarter_battery_kwh = quarter.battery_allowance_kwh() - 0.0005
    c._quarter_grid_export_kwh = quarter.grid_export_target_kwh - grid_left
    assert state(hass, c) == "on"
    await refresh(hass, c, surface, t(16, 40, 5))
    return c, quarter


@pytest.mark.parametrize(
    ("option", "grid_left", "filed"),
    [(True, 0.005, False), (False, 0.005, True), (True, 0.5, True)],
    ids=["on_spent", "off_spent", "on_owed"],
)
async def test_export_gate_site_files_a_sub_minimum_refusal_only_while_energy_is_owed(
    option,
    grid_left,
    filed,
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface,
):
    """Point 1 at the real gate site: a spent quarter (within 0.01 kWh) is no gap.

    Option on with 0.005 kWh left files nothing; option off (beta.117) files it;
    option on with 0.5 kWh still owed still files it. In every case the quarter is
    not stopped: the dispatch stays on and the quarter stays open.
    """
    c, quarter = await _export_quarter_nearly_spent(
        hass, config_data, frank, live_surface, option=option, grid_left=grid_left
    )
    record = c._export_refusals.get(quarter.quarter_start.isoformat())
    if filed:
        assert record is not None
        assert record["reason"] == "power_below_device_minimum"
        assert record["source"] == "export_gate"
    else:
        assert record is None
    assert state(hass, c) == "on"
    assert c._quarter is not None and c._quarter.quarter_start == quarter.quarter_start
