# ruff: noqa: F811, E501, C408, PT006
"""One plan authority between quarters (#4400).

A frozen schedule A and a newer publication B that disagree: B acts where A has
no row, and A must not act where B holds. Real coordinator, refresh and 60 s
tick against a simulated inverter; all data is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.execution import QuarterRow
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, frozen, history_before, local, refresh_at, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    charge_now_price,
    live_coordinator,
    live_surface,
)
from .test_economic_published import allow_trading
from .test_stage_b_carry_forward import published

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


def t(h, m, s=0):
    return local(NORMAL, h, m) + timedelta(seconds=s)


def pub(start, end, exec_rows, intent="grid_charge", pid="A", **overrides):
    """A publication with one row per quarter; exec_rows = {start: kWh}."""
    rows, q = [], start
    while q < end:
        kwh = exec_rows.get(q, 0.0)
        exp = kwh if intent == "net_export" else 0.0
        d = QuarterRow(
            start=q,
            end=q + timedelta(minutes=15),
            battery_kwh=kwh,
            grid_authorised_kwh=0.0 if exp else kwh,
            grid_export_target_kwh=exp,
            grid_export_caused_kwh=0.0,
            desired_grid_kw=(-1 if exp else 1) * kwh * 4,
        ).as_dict()
        if not kwh:
            d["executable"] = False
            d["not_executable"] = "lp_other_intent"
        rows.append(d)
        q += timedelta(minutes=15)
    total = sum(exec_rows.values())
    extra = {}
    if intent == "net_export":
        extra = dict(intent=intent, purpose="net_export", grid_target_kwh=total)
    return published(
        start,
        end,
        plan_id=pid,
        quarter_schedule=rows,
        battery_target_kwh=total,
        reserve_floor_kwh=1.0,
        max_end_energy_kwh=None,
        headroom_until=None,
        **extra,
        **overrides,
    )


async def setup(hass, config_data, frank, surface, decide):
    c = await live_coordinator(hass, config_data)
    # These tests pin the frozen-plan path; the option defaults on (D-0513).
    c.config = replace(c.config, execution_single_authority=False)
    seed(c, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(c, allow_grid_charging=True, allow_battery_export=True)
    box = {"targets": ()}

    async def targets(now, view, published_before=()):
        # The marker the real ``live_targets`` sets when an LP cycle completed.
        c._lp_cycle_completed = box.get("completed", False)
        return box["targets"]

    c._async_live_targets = targets

    def decision(now=None):
        from custom_components.alpha_ems_manager import coordinator as m

        moment = now or m.dt_util.now()
        got = decide(moment) if decide else None
        if got is None:
            return None
        action, power, *rest = got
        return QuarterDecision(
            start=moment,
            action=action,
            power_kw=power,
            reason=rest[0] if rest else None,
            purchase_class=None,
            floor_kwh=1.0,
            plan_id="x",
        )

    c.current_quarter_decision = decision
    return c, box


def state(hass, c):
    return hass.states.get(DISPATCH_ENABLE).state


async def refresh(hass, c, surface, moment):
    surface.at(moment)
    await refresh_at(c, moment)
    await hass.async_block_till_done()
    return state(hass, c)


async def tick(hass, c, surface, moment):
    surface.at(moment)
    with frozen(moment):
        await c._async_physical_tick(moment)
    await hass.async_block_till_done()
    return state(hass, c)


@pytest.mark.parametrize(
    "case", ["earlier_higher_power", "no_earlier_run", "control_no_frozen_plan"]
)
async def test_planned_charge_survives_tick(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    case,
):
    """AC-1: A has no executable row at 10:15, newer B has one; the charge survives the tick."""
    earlier_run = case == "earlier_higher_power"
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: (
            ("charge", 6.965)
            if now >= t(10, 15)
            else ("charge", 9.0)
            if earlier_run
            else ("hold", 0.0)
        ),
    )
    first = t(9, 0) if earlier_run else t(9, 30)
    a = pub(t(9, 0), t(14, 0), {first: 2.25, t(12, 0): 2.0}, pid="A")
    b = pub(t(10, 15), t(14, 0), {t(10, 15): 1.74, t(12, 0): 2.0}, pid="B")
    box["targets"] = () if case == "control_no_frozen_plan" else (a,)
    await refresh(hass, c, live_surface, t(9, 0, 5))
    if earlier_run:
        await tick(hass, c, live_surface, t(9, 1, 10))
    box["targets"] = (b,)
    if earlier_run:
        await tick(hass, c, live_surface, t(9, 15, 9))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    started = await refresh(hass, c, live_surface, t(10, 15, 5))
    after = await tick(hass, c, live_surface, t(10, 16, 10))
    assert started == "on", "precondition: refresh did not start the planned charge"
    assert after == "on", "tick stopped the freshly started planned charge"
    # still running until the row ends
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"


@pytest.mark.parametrize(
    "intent,move", [("grid_charge", "charge"), ("net_export", "export")]
)
@pytest.mark.parametrize(
    "with_decision", [True, False], ids=["decision_hold", "no_decision"]
)
@pytest.mark.parametrize("continuing", [False, True], ids=["fresh", "continuing"])
async def test_old_plan_against_new_hold(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
    with_decision,
    continuing,
):
    """AC-2: A has an executable row at 10:15; the newer publication B holds there."""

    def decide(now):
        if not with_decision:
            return None
        return (move, 9.0) if continuing and now < t(10, 15) else ("hold", 0.0)

    c, box = await setup(hass, config_data, frank, live_surface, decide)
    rows = {t(10, 15): 2.0, t(12, 0): 2.0}
    if continuing:
        rows[t(10, 0)] = 2.0
    box["targets"] = (pub(t(10, 0), t(14, 0), rows, intent=intent, pid="A"),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    if continuing:
        await tick(hass, c, live_surface, t(10, 1, 10))
        assert await tick(hass, c, live_surface, t(10, 14, 10)) == "on"
    box["targets"] = (
        pub(t(10, 30), t(14, 0), {t(12, 0): 2.0}, intent=intent, pid="B"),
    )
    await refresh(hass, c, live_surface, t(10, 15, 5))
    await tick(hass, c, live_surface, t(10, 15, 9))
    a2 = await tick(hass, c, live_surface, t(10, 16, 10))
    assert a2 == "off", f"old plan still {move}s while new plan holds"


async def _continuing_charge(hass, c, box, surface, a_overrides):
    """Run A charging in 10:00-10:15 and 10:15-10:30, B (newer) with no row at 10:15."""
    rows = {t(10, 0): 2.0, t(10, 15): 2.0, t(12, 0): 2.0}
    box["targets"] = (pub(t(10, 0), t(14, 0), rows, pid="A", **a_overrides),)
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    await tick(hass, c, surface, t(10, 1, 10))
    assert await tick(hass, c, surface, t(10, 14, 10)) == "on"
    box["targets"] = (pub(t(10, 30), t(14, 0), {t(12, 0): 2.0}, pid="B"),)


def _soc(hass, percent):
    from .conftest import BATTERY_SOC, set_sensor

    set_sensor(hass, BATTERY_SOC, percent, "%", "battery")


HOLD_REASONS = ["below_reserve", "other"]


def _recovery_decide(reason="below_reserve"):
    def decide(now):
        if now < t(10, 15):
            return ("charge", 9.0)
        return ("hold", 0.0, reason)

    return decide


@pytest.mark.parametrize("reason", HOLD_REASONS)
async def test_open_recovery_row_keeps_running_recovery_charge(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    reason,
):
    """#4400 AC-11 / #4401 AC-3: below the write floor, an open recovery row keeps
    charging beside a newer publication whose latched decision is a hold, whatever
    the hold reason."""
    c, box = await setup(
        hass, config_data, frank, live_surface, _recovery_decide(reason)
    )
    _soc(hass, 2)
    await _continuing_charge(
        hass, c, box, live_surface, {"purchase_class": "reserve_recovery_buy"}
    )
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"
    assert _enable_calls(live_surface, "turn_off") == []
    assert c._plan.plan_id == "B"  # B governs; A's running recovery row finishes
    assert c._plan.row_covering(t(10, 16)).executable


async def test_recovery_row_above_the_write_floor_does_not_keep_the_schedule(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-11 counter-proof: the exception applies only below the write floor."""
    c, box = await setup(hass, config_data, frank, live_surface, _recovery_decide())
    _soc(hass, 95)
    await _continuing_charge(
        hass, c, box, live_surface, {"purchase_class": "reserve_recovery_buy"}
    )
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"


@pytest.mark.parametrize("reason", HOLD_REASONS)
async def test_recovery_charge_continues_over_four_moving_boundaries(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    reason,
):
    """#4400 AC-11 / #4401 AC-3: each publication moves its own recovery row one
    quarter ahead; the run keeps running whatever the latched hold reason."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        # The run starts on a charge decision; every later boundary latches a hold.
        lambda now: ("charge", 9.0) if now < t(10, 1) else ("hold", 0.0, reason),
    )
    _soc(hass, 2)
    recovery = {"purchase_class": "reserve_recovery_buy"}
    boundaries = [t(10, 0), t(10, 15), t(10, 30), t(10, 45), t(11, 0)]

    def publication(k):
        # Issued at boundary k: its only recovery row is the next quarter.
        nxt = boundaries[k] + timedelta(minutes=15)
        return pub(nxt, t(14, 0), {nxt: 2.0}, pid=f"P{k}", **recovery)

    # The first publication also has the 10:00 recovery row the run starts on.
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}, pid="P0", **recovery),
    )
    await refresh(hass, c, live_surface, t(10, 0, 5))
    for k in range(1, 5):
        box["targets"] = (publication(k),)
        await refresh(hass, c, live_surface, boundaries[k] + timedelta(seconds=5))
        assert (
            await tick(hass, c, live_surface, boundaries[k] + timedelta(seconds=70))
            == "on"
        ), k
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []


async def test_without_recovery_row_the_old_charge_stops(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """Counter-proof of the recovery rule: the same run without a recovery row stops."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("charge", 9.0) if now < t(10, 15) else ("hold", 0.0),
    )
    await _continuing_charge(hass, c, box, live_surface, {})
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"


async def test_late_first_refresh_does_not_change_the_open_quarter(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """Clarification (a): a first refresh later than the lookback keeps the schedule."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("charge", 9.0) if now < t(10, 15) else ("hold", 0.0),
    )
    await _continuing_charge(hass, c, box, live_surface, {})
    # 5 min after the boundary: beyond PLAN_ADMISSION_LOOKBACK_SECONDS (120 s).
    await refresh(hass, c, live_surface, t(10, 20, 5))
    assert c._plan.plan_id == "A"
    assert await tick(hass, c, live_surface, t(10, 21, 10)) == "on"
    # The next boundary refresh adopts the newest publication.
    await refresh(hass, c, live_surface, t(10, 30, 5))
    assert c._plan.plan_id == "B"


def _enable_calls(surface, service):
    return [
        c
        for c in surface.calls
        if c.data["entity_id"] == DISPATCH_ENABLE and c.service == service
    ]


async def test_adjacent_rows_across_a_schedule_change_do_not_cycle_the_dispatch(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-6: adjacent executable rows of one intent run on without an off/on cycle.

    One run, two comparable windows (tick 14:10 to tick 16:10 around a boundary):
    the 10:15 boundary changes the schedule (A -> B), the 10:30 boundary does not
    (B continues). The inverter calls of the changing window must not exceed those
    of the unchanged one. No state is shared between tests.
    """
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}, pid="A"),
    )
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))

    async def window(boundary):
        before = len(live_surface.calls)
        await tick(hass, c, live_surface, boundary - timedelta(seconds=50))
        await tick(hass, c, live_surface, boundary + timedelta(seconds=9))
        await refresh(hass, c, live_surface, boundary + timedelta(seconds=5))
        assert (
            await tick(hass, c, live_surface, boundary + timedelta(seconds=70)) == "on"
        )
        return len(live_surface.calls) - before

    box["targets"] = (
        pub(
            t(10, 15),
            t(14, 0),
            {t(10, 15): 2.0, t(10, 30): 2.0, t(10, 45): 2.0},
            pid="B",
        ),
    )
    changed = await window(t(10, 15))
    assert c._plan.plan_id == "B"
    unchanged = await window(t(10, 30))
    assert c._plan.plan_id == "B"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []
    assert changed <= unchanged, (changed, unchanged)


async def test_publication_in_the_middle_of_a_quarter_changes_nothing(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-3: a publication inside an open quarter: no stop, no second start, same energy."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}, pid="A"),
    )
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    row_before = (c._quarter.quarter_start, c._quarter.battery_target_kwh)
    calls_before = len(live_surface.calls)
    starts_before = len(_enable_calls(live_surface, "turn_on"))
    box["targets"] = (pub(t(10, 15), t(14, 0), {t(10, 30): 5.0}, pid="B"),)
    await refresh(hass, c, live_surface, t(10, 7, 5))
    assert await tick(hass, c, live_surface, t(10, 8, 10)) == "on"
    assert c._plan.plan_id == "A"
    assert (c._quarter.quarter_start, c._quarter.battery_target_kwh) == row_before
    assert len(_enable_calls(live_surface, "turn_on")) == starts_before == 1
    assert _enable_calls(live_surface, "turn_off") == []
    del calls_before


async def test_no_order_from_another_run_when_the_governing_schedule_has_no_row(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-5: governing B has no executable row at 10:15; older A has one: no order."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    a = pub(t(10, 0), t(14, 0), {t(10, 15): 2.0, t(12, 0): 2.0}, pid="A")
    b = pub(t(10, 0), t(14, 0), {t(12, 0): 2.0}, pid="B")
    # B was issued after A: it governs, A is only the older run.
    a["issued_at"] = t(9, 0).isoformat()
    b["issued_at"] = t(9, 30).isoformat()
    box["targets"] = (a,)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    box["targets"] = (a, b)
    await refresh(hass, c, live_surface, t(10, 15, 5))
    await tick(hass, c, live_surface, t(10, 16, 10))
    assert _enable_calls(live_surface, "turn_on") == []
    assert state(hass, c) == "off"


async def _row_running(hass, c, box, surface, rows):
    box["targets"] = (pub(t(10, 0), t(14, 0), rows, pid="A"),)
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    await tick(hass, c, surface, t(10, 1, 10))
    assert state(hass, c) == "on"


async def test_tick_before_the_boundary_refresh_leaves_a_running_dispatch(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-4: a tick between the boundary and the boundary refresh stops nothing."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0})
    assert await tick(hass, c, live_surface, t(10, 15, 9)) == "on"
    assert _enable_calls(live_surface, "turn_off") == []


async def test_tick_acts_again_when_no_refresh_completes_within_the_lookback(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-4: past PLAN_ADMISSION_LOOKBACK_SECONDS without a refresh the tick acts."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0})
    assert await tick(hass, c, live_surface, t(10, 16, 59)) == "on"  # 119 s: waits
    assert await tick(hass, c, live_surface, t(10, 17, 1)) == "off"  # 121 s: acts


async def test_tick_after_the_boundary_refresh_acts_on_the_schedule(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-4: once the boundary refresh completed the tick is not held back."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0})
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 15, 9)) == "off"


async def test_failed_cycle_keeps_the_current_schedule_and_its_later_rows(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-4: a refresh without a completed LP cycle is not a publication."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0})
    box["targets"] = ()
    box["completed"] = False
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert c._plan.plan_id == "A"
    assert len(_enable_calls(live_surface, "turn_on")) == 1


async def test_completed_cycle_without_a_target_replaces_the_schedule(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-4: a completed LP cycle with no target: no row, the dispatch ends at row scope."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0})
    box["targets"] = ()
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    stops = [(s["reason"], s["scope"]) for s in c._recent_stops]
    assert stops[-1] == ("quarter_expired", "row")


async def _governed_by_b(hass, c, box, surface):
    """A runs 10:00-10:15; at 10:15 the newer publication B (10:15, 10:30) governs."""
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}, pid="A"),
    )
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    await tick(hass, c, surface, t(10, 1, 10))
    box["targets"] = (
        pub(t(10, 15), t(14, 0), {t(10, 15): 2.0, t(10, 30): 2.0}, pid="B"),
    )
    await refresh(hass, c, surface, t(10, 15, 5))
    assert await tick(hass, c, surface, t(10, 16, 10)) == "on"
    assert c._plan.plan_id == "B"


async def test_schedule_change_is_persisted_in_the_execution_record(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-8: the record names the governing publication and its rows."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _governed_by_b(hass, c, box, live_surface)
    record = c.store.execution_record
    assert record["plan_id"] == "B"
    assert record["admitted_plan_id"] == "B"
    starts = [row["start"] for row in record["target"]["quarter_schedule"]]
    assert t(10, 15).isoformat() in starts
    assert t(10, 30).isoformat() in starts


@pytest.mark.parametrize("first_cycle", ["publishes_nothing", "publishes_b"])
async def test_restart_in_the_open_quarter_resumes_the_governing_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    first_cycle,
):
    """AC-8: a restart resumes B's row, without a stop and without a second start."""
    from .test_beta27_restart import simulate_restart

    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _governed_by_b(hass, c, box, live_surface)
    starts = len(_enable_calls(live_surface, "turn_on"))
    simulate_restart(c)
    if first_cycle == "publishes_nothing":
        box["targets"] = ()
    await refresh(hass, c, live_surface, t(10, 20, 5))
    assert c._plan is not None, "the governing schedule is resumed"
    assert c._plan.plan_id == "B"
    assert await tick(hass, c, live_surface, t(10, 21, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"
    assert _enable_calls(live_surface, "turn_off") == []
    assert len(_enable_calls(live_surface, "turn_on")) <= starts + 1


CAMPAIGN = {"campaign_id": "camp-1"}


def _count_closes(c):
    closes = []
    real = c._close_campaign

    def spy(now, reason):
        closes.append(reason)
        return real(now, reason)

    c._close_campaign = spy
    return closes


async def test_four_schedule_changes_during_one_continuous_charge(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-7: one campaign, one start, one terminal over four schedule changes."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    closes = _count_closes(c)
    boundaries = [t(10, 0), t(10, 15), t(10, 30), t(10, 45), t(11, 0)]

    def publication(k):
        b = boundaries[k]
        return pub(
            b,
            t(14, 0),
            {b: 2.0, b + timedelta(minutes=15): 2.0},
            pid=f"P{k}",
            **CAMPAIGN,
        )

    box["targets"] = (publication(0),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    closes.clear()  # the opening handshake is not a schedule change
    instance, run_id = c._campaign_instance_id, c._carried.run_id
    assert instance is not None
    for k in range(1, 5):
        box["targets"] = (publication(k),)
        await refresh(hass, c, live_surface, boundaries[k] + timedelta(seconds=5))
        assert (
            await tick(hass, c, live_surface, boundaries[k] + timedelta(seconds=70))
            == "on"
        ), k
        assert c._plan.plan_id == f"P{k}"
        assert c._campaign_instance_id == instance
        assert c._carried.run_id == run_id
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []
    assert closes == []
    # The last schedule ends: exactly one terminal for the whole campaign.
    box["targets"] = ()
    box["completed"] = True
    await refresh(hass, c, live_surface, t(11, 30, 5))
    await tick(hass, c, live_surface, t(11, 31, 10))
    assert len(closes) == 1
    assert len(_enable_calls(live_surface, "turn_on")) == 1


async def test_energy_cap_counts_only_what_was_delivered_after_the_publication(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-7 (b): the cap of the new schedule is its target minus later deliveries."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}, pid="A", **CAMPAIGN),
    )
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    run = c._carried
    c._execution_run = run.run_id
    c._execution_closed_kwh = 3.0
    c._execution_delivered_log = [(t(9, 50), 1.0), (t(10, 5), 2.5)]
    newer = pub(
        t(10, 15), t(14, 0), {t(10, 15): 2.0, t(10, 30): 2.0}, pid="B", **CAMPAIGN
    )
    newer["issued_at"] = t(10, 0).isoformat()
    box["targets"] = (newer,)
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert c._carried.plan_id == "B"
    assert c._execution_offset_run == run.run_id
    # Delivered 3.0 in total, 1.0 of it before B was issued: 2.0 counts against B.
    assert c._run_battery_delivered_kwh(run.run_id) == pytest.approx(2.0, abs=0.01)
    assert state(hass, c) == "on"


async def test_abort_latches_the_quarter_for_every_schedule(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-7 (c): after an abort nothing starts in that quarter; a later quarter may."""
    from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
    from custom_components.alpha_ems_manager.const import (
        EXECUTION_STOP_EXECUTION_ERROR,
        STOP_SCOPE_ABORT,
    )

    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}, pid="A", **CAMPAIGN),
    )
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 15, 20)) == "on"
    starts = len(_enable_calls(live_surface, "turn_on"))
    live_surface.at(t(10, 15, 30))
    with frozen(t(10, 15, 30)):
        async with c._execution_lock:
            await c._async_stop_dispatch(
                t(10, 15, 30),
                read_snapshot(hass),
                EXECUTION_STOP_EXECUTION_ERROR,
                scope=STOP_SCOPE_ABORT,
            )
    await hass.async_block_till_done()
    assert state(hass, c) == "off"
    # A new publication with an executable row for the same quarter starts nothing.
    box["targets"] = (
        pub(t(10, 15), t(14, 0), {t(10, 15): 2.0, t(10, 30): 2.0}, pid="B", **CAMPAIGN),
    )
    await refresh(hass, c, live_surface, t(10, 15, 45))
    await tick(hass, c, live_surface, t(10, 16, 10))
    assert len(_enable_calls(live_surface, "turn_on")) == starts
    assert state(hass, c) == "off"
    # A later quarter may be admitted as a new attempt.
    await refresh(hass, c, live_surface, t(10, 30, 5))
    assert len(_enable_calls(live_surface, "turn_on")) == starts + 1


async def test_waiting_tick_still_renews_the_deadman_of_a_running_dispatch(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """While the tick waits for the boundary refresh it only extends the dead-man."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0})
    await tick(hass, c, live_surface, t(10, 14, 9))
    deadline = live_surface.timer_finishes_at
    before = len(live_surface.calls)
    assert c._awaiting_boundary_refresh(t(10, 15, 9))
    assert await tick(hass, c, live_surface, t(10, 15, 9)) == "on"
    written = live_surface.calls[before:]
    assert written, "the waiting tick renewed nothing"
    assert {call.data["entity_id"] for call in written} == {DISPATCH_DURATION}
    assert live_surface.timer_finishes_at > deadline
    assert _enable_calls(live_surface, "turn_off") == []
    assert len(_enable_calls(live_surface, "turn_on")) == 1


FIRST_REFRESH = ["republished", "completed_empty", "incomplete"]


def _first_refresh_targets(box, first, earlier):
    """The first refresh at +5 s: the earlier schedule again, a completed LP cycle
    without a target, or an incomplete cycle (no publication)."""
    if first == "republished":
        box["targets"] = (earlier,)
        box["completed"] = True
    elif first == "completed_empty":
        box["targets"] = ()
        box["completed"] = True
    else:
        box["targets"] = ()
        box["completed"] = False


def _self_consume_then_charge(now):
    # The first cycle of the quarter decides self_consume/0; the later one charges.
    return ("self_consume", 0.0) if now < t(10, 15, 10) else ("charge", 8.0)


def _charging(hass):
    power = float(hass.states.get(DISPATCH_POWER).state)
    return hass.states.get(DISPATCH_ENABLE).state == "on" and power != 0.0


async def _later_publication_case(hass, c, box, surface, earlier, first):
    box["targets"] = (earlier,)
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    await tick(hass, c, surface, t(10, 1, 10))
    _first_refresh_targets(box, first, earlier)
    await refresh(hass, c, surface, t(10, 15, 5))
    await tick(hass, c, surface, t(10, 15, 9))
    box["targets"] = (
        pub(t(10, 15), t(14, 0), {t(10, 15): 2.0, t(10, 30): 2.0}, pid="B"),
    )
    box["completed"] = True
    await refresh(hass, c, surface, t(10, 15, 11))
    await tick(hass, c, surface, t(10, 16, 10))


@pytest.mark.parametrize("first", FIRST_REFRESH)
async def test_later_publication_inside_the_lookback_governs_after_the_old_row_ended(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    first,
):
    """The old row ends at the boundary; the first refresh (+5 s) decides
    self_consume/0, the charge publication follows at +11 s: it governs the quarter."""
    c, box = await setup(
        hass, config_data, frank, live_surface, _self_consume_then_charge
    )
    earlier = pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(12, 0): 2.0}, pid="A")
    await _later_publication_case(hass, c, box, live_surface, earlier, first)
    assert c._plan.plan_id == "B"
    assert _charging(hass), "the +70 s tick must leave a non-zero charge dispatch"


@pytest.mark.parametrize("first", FIRST_REFRESH)
async def test_later_publication_inside_the_lookback_governs_without_an_old_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    first,
):
    """The same, where the active schedule has no row for the quarter at all."""
    c, box = await setup(
        hass, config_data, frank, live_surface, _self_consume_then_charge
    )
    earlier = pub(t(10, 0), t(10, 15), {t(10, 0): 2.0}, pid="A")
    await _later_publication_case(hass, c, box, live_surface, earlier, first)
    assert c._plan.plan_id == "B"
    assert _charging(hass), "the +70 s tick must leave a non-zero charge dispatch"


@pytest.mark.parametrize("first", FIRST_REFRESH)
async def test_recovery_row_survives_a_later_publication_inside_the_lookback(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    first,
):
    """AC-11 lock-out case: P0's recovery row for 10:15, the first refresh at +5 s,
    the newer P1 (row moved to 10:30, hold below_reserve) at +11 s: it keeps charging."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("hold", 0.0, "below_reserve"),
    )
    _soc(hass, 2)
    recovery = {"purchase_class": "reserve_recovery_buy"}
    p0 = pub(t(10, 15), t(14, 0), {t(10, 15): 2.0}, pid="P0", **recovery)
    box["targets"] = (p0,)
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 0, 5))
    _first_refresh_targets(box, first, p0)
    await refresh(hass, c, live_surface, t(10, 15, 5))
    await tick(hass, c, live_surface, t(10, 15, 9))
    box["targets"] = (pub(t(10, 30), t(14, 0), {t(10, 30): 2.0}, pid="P1", **recovery),)
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 11))
    await tick(hass, c, live_surface, t(10, 16, 10))
    assert _charging(hass), "the recovery row must keep charging at the +70 s tick"
    assert c._plan.row_covering(t(10, 16)).executable


async def test_started_row_is_kept_against_a_later_publication_inside_the_lookback(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-3/AC-6: once a row of the earlier schedule runs in this quarter, a later
    publication inside the lookback does not replace it and does not cycle it."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 8.0)
    )
    await _row_running(hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0})
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 15, 9)) == "on"
    box["targets"] = (pub(t(10, 30), t(14, 0), {t(10, 30): 2.0}, pid="B"),)
    await refresh(hass, c, live_surface, t(10, 15, 11))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert c._plan.plan_id == "A"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []


# == #4401: the quarter decision latched for a quarter ======================

INTENTS = [("grid_charge", "charge"), ("net_export", "export")]


def _spy_stops(c):
    """Record (reason, scope) of every verified stop the coordinator performs."""
    seen = []
    real = c._async_stop_dispatch

    async def spy(now, snapshot, reason, *args, **kwargs):
        seen.append((reason, kwargs.get("scope")))
        return await real(now, snapshot, reason, *args, **kwargs)

    c._async_stop_dispatch = spy
    return seen


def _restart(c):
    """A restart drops the carried state and the in-memory decision latch."""
    from .test_beta27_restart import simulate_restart

    simulate_restart(c)
    c._decision_latch = None


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_latched_hold_stops_the_dispatch_of_the_adjacent_earlier_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-11, AC-9: one schedule has adjacent rows (10:00, 10:15, 10:30); the decision
    latched for 10:15 is a hold. The tick after the boundary refresh stops the run
    at row scope with ``quarter_decision_hold``, it stays off for the rest of the
    quarter, no abandonment is latched and 10:30 starts normally."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("hold", 0.0) if t(10, 15) <= now < t(10, 30) else (move, 9.0),
    )
    stops = _spy_stops(c)
    rows = {t(10, 0): 2.0, t(10, 15): 2.0, t(10, 30): 2.0}
    box["targets"] = (pub(t(10, 0), t(14, 0), rows, intent=intent, pid="A"),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "on"
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"
    assert ("quarter_decision_hold", "row") in stops
    assert await tick(hass, c, live_surface, t(10, 20, 10)) == "off"
    assert await refresh(hass, c, live_surface, t(10, 20, 5)) == "off"
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert c._abandoned_admissions == []
    assert c._abandoned_quarters == []
    await refresh(hass, c, live_surface, t(10, 30, 5))
    assert await tick(hass, c, live_surface, t(10, 31, 10)) == "on"
    assert len(_enable_calls(live_surface, "turn_on")) == 2


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_no_decision_row_of_the_schedule_runs_to_its_end(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-4: no decision is not a hold: the executable row starts and runs to its
    end, and the tick never stops it for want of a decision."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 15): 2.0}, intent=intent),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 15, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"
    await refresh(hass, c, live_surface, t(10, 30, 5))
    assert await tick(hass, c, live_surface, t(10, 31, 10)) == "off"
    assert [r for r, _ in stops if r == "quarter_decision_hold"] == []


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_no_decision_and_no_row_starts_nothing(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-4: without a decision and without a row nothing starts."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(12, 0): 2.0}, intent=intent),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 15, 5)) == "off"
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"
    assert _enable_calls(live_surface, "turn_on") == []


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_decision_turning_to_hold_mid_quarter_changes_nothing(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-5: the decision latched at the quarter's first refresh governs; a later
    flip to hold stops nothing and no second start follows."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: (move, 9.0) if now < t(10, 5) else ("hold", 0.0),
    )
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0}, intent=intent),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    assert await refresh(hass, c, live_surface, t(10, 6, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 7, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "on"
    assert stops == []
    assert len(_enable_calls(live_surface, "turn_on")) == 1


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_decision_turning_from_hold_to_charge_mid_quarter_starts_nothing(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-5: a hold latched at the first refresh, then a decision for charge/export:
    nothing starts in that quarter."""
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("hold", 0.0) if now < t(10, 5) else (move, 9.0),
    )
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0}, intent=intent),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 6, 5)) == "off"
    assert await tick(hass, c, live_surface, t(10, 7, 10)) == "off"
    assert await refresh(hass, c, live_surface, t(10, 10, 5)) == "off"
    assert _enable_calls(live_surface, "turn_on") == []


async def test_hold_quarters_get_no_charge_write_over_eight_quarters(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-6: eight quarters, alternating publications, every other quarter a hold.
    The dispatch changes state at most once per boundary and a hold quarter gets
    no start. Everything is compared inside this one test."""
    held = {t(10, 15) + timedelta(minutes=30 * k) for k in range(4)}

    def decide(now):
        start = t(10, 0) + timedelta(
            minutes=15 * ((now - t(10, 0)) // timedelta(minutes=15))
        )
        return ("hold", 0.0) if start in held else ("charge", 9.0)

    c, box = await setup(hass, config_data, frank, live_surface, decide)
    rows = {t(10, 0) + timedelta(minutes=15 * k): 2.0 for k in range(8)}
    box["targets"] = (pub(t(10, 0), t(14, 0), rows, pid="P0"),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    for k in range(8):
        q = t(10, 0) + timedelta(minutes=15 * k)
        box["targets"] = (pub(q, t(14, 0), rows, pid=f"P{k % 2}x{k}"),)
        before = [(x.service) for x in _enable_calls(live_surface, "turn_on")]
        offs = len(_enable_calls(live_surface, "turn_off"))
        ons = len(before)
        await refresh(hass, c, live_surface, q + timedelta(seconds=5))
        first = await tick(hass, c, live_surface, q + timedelta(seconds=70))
        await tick(hass, c, live_surface, q + timedelta(minutes=8))
        last = await tick(hass, c, live_surface, q + timedelta(minutes=14, seconds=10))
        new_ons = len(_enable_calls(live_surface, "turn_on")) - ons
        new_offs = len(_enable_calls(live_surface, "turn_off")) - offs
        if q in held:
            assert (first, last) == ("off", "off"), k
            assert new_ons == 0, k
            assert new_offs <= 1, k
        else:
            assert (first, last) == ("on", "on"), k
            assert new_ons + new_offs <= 1, k


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_restart_with_hold_inside_the_lookback_stops_the_run_once(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-8: after a restart the first completed refresh (inside the lookback)
    latches a hold: the resumed run is stopped once and not restarted."""
    box_hold = {"hold": False}
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("hold", 0.0) if box_hold["hold"] else (move, 9.0),
    )
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 15): 2.0}, intent=intent),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 15, 5)) == "on"
    box_hold["hold"] = True
    _restart(c)
    await refresh(hass, c, live_surface, t(10, 15, 50))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"
    assert await tick(hass, c, live_surface, t(10, 20, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert len(_enable_calls(live_surface, "turn_off")) == 1


@pytest.mark.parametrize("intent,move", INTENTS)
async def test_restart_with_hold_after_the_lookback_runs_the_row_to_its_end(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    intent,
    move,
):
    """AC-8: a hold latched later than the lookback does not stop the resumed row."""
    box_hold = {"hold": False}
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("hold", 0.0) if box_hold["hold"] else (move, 9.0),
    )
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 15): 2.0}, intent=intent),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 15, 5)) == "on"
    box_hold["hold"] = True
    _restart(c)
    await refresh(hass, c, live_surface, t(10, 20, 5))
    assert await tick(hass, c, live_surface, t(10, 21, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"
    assert [r for r, _ in stops if r == "quarter_decision_hold"] == []


async def test_restart_never_stops_a_resumed_recovery_run_for_a_hold(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-8: a resumed recovery run below the reserve is not stopped by a hold."""
    box_hold = {"hold": False}
    c, box = await setup(
        hass,
        config_data,
        frank,
        live_surface,
        lambda now: ("hold", 0.0, "other") if box_hold["hold"] else ("charge", 9.0),
    )
    stops = _spy_stops(c)
    _soc(hass, 2)
    box["targets"] = (
        pub(
            t(10, 0), t(14, 0), {t(10, 15): 2.0}, purchase_class="reserve_recovery_buy"
        ),
    )
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 15, 5)) == "on"
    box_hold["hold"] = True
    _restart(c)
    await refresh(hass, c, live_surface, t(10, 15, 50))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert [r for r, _ in stops if r == "quarter_decision_hold"] == []


# == #4400: rows a newer publication drops, without a carried run ===========
#
# The LP gives every window start its own campaign, so a newer publication of
# the same intent is not adopted by A's run: the run ends and A, opened, stays
# the governing schedule with its later rows. A's row at 10:00 is the stale one.

DECISION = [True, False]


def _decide(with_decision):
    return (lambda now: ("charge", 8.0)) if with_decision else None


def _newer(start, end, rows, *, pid, intent="grid_charge", issued=None):
    """A publication issued after A, with its own campaign, as the LP does."""
    return pub(
        start,
        end,
        rows,
        intent=intent,
        pid=pid,
        campaign_id=f"camp-{pid}",
        issued_at=(issued or t(9, 15)).isoformat(),
    )


async def _a_ran_then(hass, c, box, surface, targets, *, completed=True):
    """A charges 09:00 and has a row at 10:00; at 09:15 ``targets`` are published."""
    box["targets"] = (
        pub(
            t(9, 0),
            t(14, 0),
            {t(9, 0): 2.0, t(10, 0): 2.0},
            pid="A",
            campaign_id="camp-A",
        ),
    )
    await refresh(hass, c, surface, t(9, 0, 5))
    await tick(hass, c, surface, t(9, 1, 10))
    assert await tick(hass, c, surface, t(9, 14, 10)) == "on"
    box["targets"] = targets
    box["completed"] = completed
    await refresh(hass, c, surface, t(9, 15, 5))
    await tick(hass, c, surface, t(9, 16, 10))
    await refresh(hass, c, surface, t(9, 30, 5))
    await refresh(hass, c, surface, t(9, 45, 5))
    assert len(_enable_calls(surface, "turn_on")) == 1


def _stale_row(c):
    return c._plan.row_covering(t(10, 0))


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_newer_publication_with_a_later_charge_drops_the_stale_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """A newer complete publication charges only later: A's 10:00 row never starts."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    later = _newer(t(12, 0), t(14, 0), {t(13, 0): 2.0}, pid="B")
    await _a_ran_then(hass, c, box, live_surface, (later,))
    assert c._carried is None, "precondition: no run carries A or B"
    assert c._plan.plan_id == "A"
    assert await refresh(hass, c, live_surface, t(10, 0, 5)) == "off"
    assert _stale_row(c).not_executable == "superseded"
    # A second, different publication seconds later changes nothing.
    box["targets"] = (
        _newer(t(12, 30), t(14, 0), {t(13, 30): 2.0}, pid="C", issued=t(10, 0)),
    )
    assert await refresh(hass, c, live_surface, t(10, 0, 11)) == "off"
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "off"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert c._plan.plan_id == "A"
    assert _stale_row(c).not_executable == "superseded"
    # The rows before the cut are history and keep what they were.
    assert c._plan.row_covering(t(9, 0)).executable


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_completed_cycle_without_any_target_still_drops_the_stale_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """The empty-publication path: no target at all, A's 10:00 row never starts."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    await _a_ran_then(hass, c, box, live_surface, ())
    assert await refresh(hass, c, live_surface, t(10, 0, 5)) == "off"
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _stale_row(c).not_executable == "superseded"


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_newer_publication_of_another_intent_keeps_the_charge_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """An export-only publication says nothing about A's charge rows: 10:00 runs."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    export = _newer(t(12, 0), t(14, 0), {t(13, 0): 2.0}, pid="B", intent="net_export")
    await _a_ran_then(hass, c, box, live_surface, (export,))
    assert c._carried is None, "precondition: no run carries A"
    assert _stale_row(c).executable
    assert await refresh(hass, c, live_surface, t(10, 0, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    assert c._plan.plan_id == "A"
    assert _stale_row(c).executable
    assert len(_enable_calls(live_surface, "turn_on")) == 2


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_failed_cycle_with_a_later_target_keeps_the_stale_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """Targets without a completed LP cycle are no publication: A's 10:00 row runs."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    later = _newer(t(12, 0), t(14, 0), {t(13, 0): 2.0}, pid="B")
    await _a_ran_then(hass, c, box, live_surface, (later,), completed=False)
    assert c._carried is None, "precondition: no run carries A"
    assert await refresh(hass, c, live_surface, t(10, 0, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    assert c._plan.plan_id == "A"
    assert _stale_row(c).executable
    assert len(_enable_calls(live_surface, "turn_on")) == 2


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_newer_publication_naming_the_row_starts_it_once(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """The newer publication still charges at 10:00: one start, never a second."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    same = _newer(t(10, 0), t(14, 0), {t(10, 0): 2.0}, pid="B")
    await _a_ran_then(hass, c, box, live_surface, (same,))
    stops = len(_enable_calls(live_surface, "turn_off"))
    assert await refresh(hass, c, live_surface, t(10, 0, 5)) == "on"
    assert await refresh(hass, c, live_surface, t(10, 0, 11)) == "on"
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "on"
    assert len(_enable_calls(live_surface, "turn_on")) == 2
    assert len(_enable_calls(live_surface, "turn_off")) == stops
    assert c._plan.row_covering(t(10, 0)).executable


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_running_dispatch_with_a_carried_run_adopts_the_newer_publication(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """A carried run keeps the ``adopt_newest_publication`` path: B governs, no restart."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    await _row_running(
        hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0, t(12, 0): 2.0}
    )
    assert c._carried is not None, "precondition: the run carries A"
    box["targets"] = (
        pub(t(10, 15), t(14, 0), {t(10, 15): 2.0, t(10, 30): 2.0}, pid="B"),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert c._plan.plan_id == "B"
    assert c._carried is not None and c._carried.plan_id == "B"
    assert c._plan.row_covering(t(10, 15)).executable
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []


def _admitted(rows):
    """Plan A admitted at 08:50 from a publication issued at 08:45."""
    from custom_components.alpha_ems_manager.execution import AdmittedPlan

    return AdmittedPlan(
        plan_id="A",
        revision=1,
        run_id="run-A",
        intent="grid_charge",
        purpose="grid_charge",
        admitted_at=t(8, 50),
        rows=tuple(
            QuarterRow(
                start=start,
                end=start + timedelta(minutes=15),
                battery_kwh=kwh,
                grid_authorised_kwh=kwh,
                grid_export_target_kwh=0.0,
                grid_export_caused_kwh=0.0,
                desired_grid_kw=kwh * 4,
            )
            for start, kwh in rows
        ),
    )


def _executable_starts(plan):
    return [row.start for row in plan.rows if row.executable]


def test_dropped_rows_only_the_rows_the_newer_publication_no_longer_names():
    """Rows the newer publication still names stay; earlier rows are not touched."""
    from custom_components.alpha_ems_manager.execution import supersede_dropped_rows

    plan = _admitted([(t(9, 0), 2.0), (t(10, 0), 2.0), (t(10, 15), 2.0)])
    newer = _newer(t(10, 15), t(14, 0), {t(10, 15): 2.0}, pid="B")
    got = supersede_dropped_rows(plan, (newer,), t(9, 45, 5))
    assert _executable_starts(got) == [t(9, 0), t(10, 15)]
    assert got.row_covering(t(10, 0)).not_executable == "superseded"


@pytest.mark.parametrize(
    "case",
    [
        "own_publication_still_published",
        "older_publication",
        "no_issued_at",
        "issued_at_without_zone",
    ],
)
def test_dropped_rows_keep_the_schedule_without_a_newer_publication(case):
    """A's own publication still published, or nothing provably newer: A is kept."""
    from custom_components.alpha_ems_manager.execution import supersede_dropped_rows

    plan = _admitted([(t(9, 0), 2.0), (t(10, 0), 2.0)])
    later = _newer(t(12, 0), t(14, 0), {t(13, 0): 2.0}, pid="B")
    if case == "own_publication_still_published":
        targets = (pub(t(9, 0), t(14, 0), {t(10, 0): 2.0}, pid="A"), later)
    elif case == "older_publication":
        targets = (
            _newer(t(12, 0), t(14, 0), {t(13, 0): 2.0}, pid="B", issued=t(8, 30)),
        )
    elif case == "no_issued_at":
        later.pop("issued_at")
        targets = (later,)
    else:
        later["issued_at"] = t(9, 15).replace(tzinfo=None).isoformat()
        targets = (later,)
    got = supersede_dropped_rows(plan, targets, t(9, 45, 5))
    assert _executable_starts(got) == [t(9, 0), t(10, 0)]


# == #4400: a carried run and a newer publication of another campaign =======
#
# ``adopt_newest_publication`` skips a publication of another campaign, so the
# run keeps naming A. The newest publication must still govern A's later rows.


async def _campaign_run(hass, c, box, surface, rows, **extra):
    """A (camp-A, issued 09:00) runs its 10:00 row; the run carries A."""
    box["targets"] = (
        pub(
            t(10, 0),
            t(14, 0),
            rows,
            pid="A",
            campaign_id="camp-A",
            issued_at=t(9, 0).isoformat(),
            **extra,
        ),
    )
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    await tick(hass, c, surface, t(10, 1, 10))
    assert await tick(hass, c, surface, t(10, 14, 10)) == "on"
    assert c._carried is not None and c._carried.plan_id == "A"


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_carried_run_of_another_campaign_drops_the_later_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """B (camp-B) names 10:15 and 13:00 but drops A's 12:00: 10:15 keeps running
    without a stop or a second start, and A's 12:00 row is superseded."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    await _campaign_run(
        hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0, t(12, 0): 2.0}
    )
    box["targets"] = (
        _newer(
            t(10, 15),
            t(14, 0),
            {t(10, 15): 2.0, t(13, 0): 2.0},
            pid="B",
            issued=t(10, 15),
        ),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 5))
    # A second, different publication seconds later changes nothing.
    box["targets"] = (
        _newer(
            t(10, 15),
            t(14, 0),
            {t(10, 15): 2.0, t(13, 30): 2.0},
            pid="C",
            issued=t(10, 15, 10),
        ),
    )
    await refresh(hass, c, live_surface, t(10, 15, 11))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert _enable_calls(live_surface, "turn_off") == []
    assert c._plan.row_covering(t(10, 15)).executable
    assert c._plan.row_covering(t(12, 0)).not_executable == "superseded"
    # The row that already ran is history and keeps what it was.
    assert c._plan.row_covering(t(10, 0)).executable


@pytest.mark.parametrize(
    "with_decision", DECISION, ids=["decision_hold", "no_decision"]
)
async def test_carried_run_of_another_campaign_stops_where_the_newer_plan_holds(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """AC-2 with LP campaign ids: B (camp-B) holds at 10:15, A's 10:15 row does not
    run on; the dispatch ends at row scope at the boundary."""
    decide = (
        (lambda now: ("charge", 9.0) if now < t(10, 15) else ("hold", 0.0))
        if with_decision
        else None
    )
    c, box = await setup(hass, config_data, frank, live_surface, decide)
    stops = _spy_stops(c)
    await _campaign_run(
        hass, c, box, live_surface, {t(10, 0): 2.0, t(10, 15): 2.0, t(12, 0): 2.0}
    )
    box["targets"] = (
        _newer(t(10, 30), t(14, 0), {t(13, 0): 2.0}, pid="B", issued=t(10, 15)),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1
    assert c._plan.row_covering(t(10, 15)).not_executable == "superseded"
    assert all(scope == "row" for _, scope in stops)
    assert c._abandoned_quarters == []


@pytest.mark.parametrize("soc", [2, 95], ids=["below_floor", "above_floor"])
async def test_carried_recovery_run_of_another_campaign_finishes_its_quarter(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    soc,
):
    """AC-11 with LP campaign ids: B (camp-B) drops A's open recovery row and its
    later row. Below the write floor the open recovery row finishes its quarter
    (``graft_recovery_row``); above it the dispatch ends. A's 12:00 row is
    superseded either way."""
    c, box = await setup(hass, config_data, frank, live_surface, _recovery_decide())
    _soc(hass, soc)
    await _campaign_run(
        hass,
        c,
        box,
        live_surface,
        {t(10, 0): 2.0, t(10, 15): 2.0, t(12, 0): 2.0},
        purchase_class="reserve_recovery_buy",
    )
    box["targets"] = (
        _newer(t(13, 0), t(14, 0), {t(13, 0): 2.0}, pid="B", issued=t(10, 15)),
    )
    box["completed"] = True
    await refresh(hass, c, live_surface, t(10, 15, 5))
    running = await tick(hass, c, live_surface, t(10, 16, 10))
    assert c._plan.row_covering(t(12, 0)).not_executable == "superseded"
    if soc == 2:
        assert running == "on"
        assert await tick(hass, c, live_surface, t(10, 29, 10)) == "on"
        assert _enable_calls(live_surface, "turn_off") == []
        assert c._plan.row_covering(t(10, 15)).executable
    else:
        assert running == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == 1


async def _frozen_charge_then(hass, c, box, surface, targets, *, completed=True):
    """A (grid_charge) charges 09:00 only; every later row is ``lp_other_intent``.

    At 09:15 ``targets`` are published (a net_export plan B for the afternoon)."""
    box["targets"] = (
        pub(
            t(9, 0),
            t(14, 0),
            {t(9, 0): 2.0},
            pid="A",
            campaign_id="camp-A",
        ),
    )
    await refresh(hass, c, surface, t(9, 0, 5))
    await tick(hass, c, surface, t(9, 1, 10))
    assert await tick(hass, c, surface, t(9, 14, 10)) == "on"
    box["targets"] = targets
    box["completed"] = completed
    await refresh(hass, c, surface, t(9, 15, 5))
    await tick(hass, c, surface, t(9, 16, 10))
    for minute in (30, 45):
        await refresh(hass, c, surface, t(9, minute, 5))


def _export_b():
    return _newer(t(12, 0), t(14, 0), {t(13, 0): 2.0}, pid="B", intent="net_export")


async def test_completed_export_publication_dispatches_in_its_own_quarter(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-1/AC-4: B (net_export, completed) beats the frozen A: its 13:00 export row
    is dispatched in 13:00 and stays active for every 60 s tick to the quarter end."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    await _frozen_charge_then(hass, c, box, live_surface, (_export_b(),))
    assert c._plan.plan_id == "A"
    assert await refresh(hass, c, live_surface, t(13, 0, 5)) == "on"
    assert c._plan.plan_id == "B"
    starts = len(_enable_calls(live_surface, "turn_on"))
    stops = len(_enable_calls(live_surface, "turn_off"))
    for second in range(70, 15 * 60 - 40, 60):
        assert await tick(hass, c, live_surface, t(13, 0, second)) == "on"
    assert len(_enable_calls(live_surface, "turn_on")) == starts
    assert len(_enable_calls(live_surface, "turn_off")) == stops


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_incomplete_export_publication_does_not_supersede_the_frozen_plan(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """AC-2: targets without a completed LP cycle are no publication."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    await _frozen_charge_then(
        hass, c, box, live_surface, (_export_b(),), completed=False
    )
    assert await refresh(hass, c, live_surface, t(13, 0, 5)) == "off"
    assert c._plan.plan_id == "A"
    assert len(_enable_calls(live_surface, "turn_on")) == 1


@pytest.mark.parametrize("with_decision", DECISION, ids=["decision", "no_decision"])
async def test_export_publication_does_not_cut_off_a_charge_row_of_the_quarter(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    with_decision,
):
    """AC-3: A's executable 10:00 charge row runs its whole quarter although a
    completed export publication exists for 13:00."""
    c, box = await setup(hass, config_data, frank, live_surface, _decide(with_decision))
    await _a_ran_then(hass, c, box, live_surface, (_export_b(),))
    stops = len(_enable_calls(live_surface, "turn_off"))
    assert await refresh(hass, c, live_surface, t(10, 0, 5)) == "on"
    for minute in range(1, 15):
        assert await tick(hass, c, live_surface, t(10, minute, 10)) == "on"
    assert _stale_row(c).executable
    assert len(_enable_calls(live_surface, "turn_on")) == 2
    assert len(_enable_calls(live_surface, "turn_off")) == stops


# == #4667: execution_stop_on_live_hold ======================================


def _live_hold(c, on=True):
    """Switch the stop-on-live-hold option on or off for this coordinator."""
    from dataclasses import replace

    c.config = replace(c.config, execution_stop_on_live_hold=on)


def _flip_decide(shape, flip_at=None, back_at=None):
    """Charge, a hold of the given shape from ``flip_at``, optionally charge again."""

    flip_at = flip_at or t(10, 2, 31)

    def decide(now):
        if now < flip_at or (back_at is not None and now >= back_at):
            return ("charge", 9.0)
        if shape == "hold":
            return ("hold", 0.0)
        return ("self_consume", 0.0, "hold_not_executable", "hold_not_executable")

    return decide


SHAPES = ["hold", "self_consume_hold_not_executable"]


def _patch_hold_reason(c):
    inner = c.current_quarter_decision

    def decision(now=None):
        got = inner(now)
        if got is not None and got.reason == "hold_not_executable":
            from dataclasses import replace

            return replace(got, hold_reason="hold_not_executable")
        return got

    c.current_quarter_decision = decision


async def _flip_run(hass, config_data, frank, surface, shape, back_at=None):
    c, box = await setup(
        hass, config_data, frank, surface, _flip_decide(shape, back_at=back_at)
    )
    _patch_hold_reason(c)
    _live_hold(c)
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0}),)
    await refresh(hass, c, surface, t(10, 0, 5))
    assert await tick(hass, c, surface, t(10, 1, 10)) == "on"
    return c, box, stops


@pytest.mark.parametrize("shape", SHAPES)
async def test_live_hold_option_on_stops_once_and_writes_nothing_after(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    shape,
):
    """AC-1, AC-3, AC-4: one row-scope stop, then no start, re-arm or planned entry."""
    c, _box, stops = await _flip_run(hass, config_data, frank, live_surface, shape)
    ons = len(_enable_calls(live_surface, "turn_on"))
    assert await tick(hass, c, live_surface, t(10, 3, 10)) == "off"
    assert stops == [("quarter_decision_hold", "row")]
    writes = len(live_surface.calls)
    assert await refresh(hass, c, live_surface, t(10, 6, 5)) == "off"
    assert await tick(hass, c, live_surface, t(10, 7, 10)) == "off"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "off"
    assert stops == [("quarter_decision_hold", "row")]
    assert len(_enable_calls(live_surface, "turn_on")) == ons
    assert len(live_surface.calls) == writes
    assert c._abandoned_quarters == [t(10, 0).isoformat()]


@pytest.mark.parametrize("shape", SHAPES)
async def test_live_hold_option_on_flip_back_to_charge_starts_nothing(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    shape,
):
    """AC-2, AC-3: a charge decision again at 10:08 starts nothing in the quarter."""
    c, _box, stops = await _flip_run(
        hass, config_data, frank, live_surface, shape, back_at=t(10, 8)
    )
    ons = len(_enable_calls(live_surface, "turn_on"))
    assert await tick(hass, c, live_surface, t(10, 3, 10)) == "off"
    assert await refresh(hass, c, live_surface, t(10, 8, 5)) == "off"
    assert await tick(hass, c, live_surface, t(10, 9, 10)) == "off"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "off"
    assert len(_enable_calls(live_surface, "turn_on")) == ons
    assert stops == [("quarter_decision_hold", "row")]


async def test_live_hold_option_on_unchanged_decision_keeps_charging(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-7: no flip, nothing stops."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("charge", 9.0)
    )
    _live_hold(c)
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0}),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    assert await refresh(hass, c, live_surface, t(10, 6, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "on"
    assert stops == []
    assert c._abandoned_quarters == []


@pytest.mark.parametrize("shape", SHAPES)
async def test_live_hold_option_off_changes_nothing(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    shape,
):
    """AC-8: with the option off a live flip to hold stops nothing (as before)."""
    c, box = await setup(hass, config_data, frank, live_surface, _flip_decide(shape))
    _patch_hold_reason(c)
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0}),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    assert await tick(hass, c, live_surface, t(10, 3, 10)) == "on"
    assert await refresh(hass, c, live_surface, t(10, 6, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 14, 10)) == "on"
    assert stops == []
    assert c._abandoned_quarters == []


async def test_live_hold_option_on_eight_quarters_no_write_after_hold(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-5: from the first tick that sees the hold there is no enable-on."""
    held = {t(10, 15) + timedelta(minutes=30 * k) for k in range(4)}

    def decide(now):
        start = t(10, 0) + timedelta(
            minutes=15 * ((now - t(10, 0)) // timedelta(minutes=15))
        )
        flipped = now >= start + timedelta(minutes=2, seconds=31)
        return ("hold", 0.0) if start in held and flipped else ("charge", 9.0)

    c, box = await setup(hass, config_data, frank, live_surface, decide)
    _live_hold(c)
    rows = {t(10, 0) + timedelta(minutes=15 * k): 2.0 for k in range(8)}
    box["targets"] = (pub(t(10, 0), t(14, 0), rows, pid="P0"),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    for k in range(8):
        q = t(10, 0) + timedelta(minutes=15 * k)
        box["targets"] = (pub(q, t(14, 0), rows, pid=f"P{k % 2}x{k}"),)
        await refresh(hass, c, live_surface, q + timedelta(seconds=5))
        await tick(hass, c, live_surface, q + timedelta(seconds=70))
        await tick(hass, c, live_surface, q + timedelta(minutes=3))
        ons = len(_enable_calls(live_surface, "turn_on"))
        calls = len(live_surface.calls)
        await refresh(hass, c, live_surface, q + timedelta(minutes=6))
        await tick(hass, c, live_surface, q + timedelta(minutes=8))
        last = await tick(hass, c, live_surface, q + timedelta(minutes=14, seconds=10))
        if q in held:
            assert last == "off", k
            assert len(_enable_calls(live_surface, "turn_on")) == ons, k
            assert len(live_surface.calls) == calls, k


# (emergency reserve state, effective write floor %, SoC %, recovery exempt)
RECOVERY_STATES = [
    ("off", 10.0, 2.0, True),
    ("on_not_raised", 10.0, 2.0, True),
    ("on_raised", 40.0, 2.0, True),
    ("off", 10.0, 25.0, False),
    ("on_not_raised", 10.0, 25.0, False),
    # Raised: the higher floor wins, so 25 % is still below the floor.
    ("on_raised", 40.0, 25.0, True),
]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("state_name,floor,soc,exempt", RECOVERY_STATES)
async def test_live_hold_option_on_recovery_matrix(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    shape,
    state_name,
    floor,
    soc,
    exempt,
):
    """AC-6: a recovery charge below the write floor keeps running beside a live
    hold (emergency reserve off, on-not-raised, on-raised); above it, it stops."""
    c, box = await setup(
        hass, config_data, frank, live_surface, _flip_decide(shape, flip_at=t(10, 17))
    )
    _patch_hold_reason(c)
    _live_hold(c)
    from custom_components.alpha_ems_manager import coordinator as m

    real = m.recovery_run_exempt_from_hold

    def with_floor(**kwargs):
        # The effective write floor of the emergency-reserve state under test.
        return real(**{**kwargs, "floor_percent": floor})

    monkeypatch.setattr(m, "recovery_run_exempt_from_hold", with_floor)
    stops = _spy_stops(c)
    _soc(hass, soc)
    box["targets"] = (
        pub(
            t(10, 0), t(14, 0), {t(10, 15): 2.0}, purchase_class="reserve_recovery_buy"
        ),
    )
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await refresh(hass, c, live_surface, t(10, 15, 5)) == "on"
    assert await tick(hass, c, live_surface, t(10, 16, 10)) == "on"
    after = await tick(hass, c, live_surface, t(10, 18, 10))
    await refresh(hass, c, live_surface, t(10, 20, 5))
    after_refresh = await tick(hass, c, live_surface, t(10, 28, 10))
    hold_stops = [r for r, _ in stops if r == "quarter_decision_hold"]
    quarter = t(10, 15).isoformat()
    if exempt:
        assert (after, after_refresh) == ("on", "on")
        assert hold_stops == []
        assert quarter not in c._abandoned_quarters
    else:
        assert after == "off"
        assert hold_stops == ["quarter_decision_hold"]
        assert quarter in c._abandoned_quarters


@pytest.mark.parametrize("shape", SHAPES)
async def test_live_hold_option_on_keeps_the_shadow_conflict_record(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    shape,
):
    """AC-9: the P-2314 shadow diagnostic still records the flip with the option on."""
    c, _box, _stops = await _flip_run(hass, config_data, frank, live_surface, shape)
    await tick(hass, c, live_surface, t(10, 3, 10))
    flips = [e for e in c.live_hold_conflicts if e["kind"] == "live_hold_flip"]
    assert len(flips) == 1
    assert flips[0]["quarter_start"] == t(10, 0).isoformat()


@pytest.mark.parametrize("shape", SHAPES)
async def test_live_hold_option_on_refresh_alone_starts_and_rearms_nothing(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    shape,
):
    """AC-4: a refresh that sees the flip before any tick adds no start or write."""
    c, _box, _stops = await _flip_run(hass, config_data, frank, live_surface, shape)
    ons = len(_enable_calls(live_surface, "turn_on"))
    writes = len(live_surface.calls)
    await refresh(hass, c, live_surface, t(10, 3, 5))
    assert len(_enable_calls(live_surface, "turn_on")) == ons
    assert len(live_surface.calls) == writes
    report = (c.control_report or {}).get("commands_planned")
    assert not report


# == #4938: replayed export plan for the running quarter ======================
# Synthetic replay of the 29-12 evening shape: frozen A has ``lp_no_charge`` for
# the 16:30 quarter; the replan B exports for 16:30, 16:45 and 17:00.


def _evening_a():
    """Frozen A: charges 16:00, then ``lp_no_charge`` for 16:30 and later."""
    a = pub(t(16, 0), t(17, 30), {t(16, 0): 2.0}, pid="A", campaign_id="camp-A")
    for row in a["quarter_schedule"]:
        if row["executable"] is False:
            row["not_executable"] = "lp_no_charge"
    return a


def _evening_b():
    """Completed net_export B: -10 kW (2.5 kWh), -4.2 kW, -10 kW from 16:30."""
    return _newer(
        t(16, 15),
        t(17, 15),
        {t(16, 30): 2.5, t(16, 45): 1.05, t(17, 0): 2.5},
        pid="B",
        intent="net_export",
        issued=t(16, 15),
    )


async def test_replayed_export_plan_publishes_an_executable_row_for_the_running_quarter(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """Published stage: B's schedule holds an executable export row for the running
    quarter; the executor dispatches it (export enable on) and never reports
    ``lp_self_consume`` for it."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    box["targets"] = (_evening_a(),)
    await refresh(hass, c, live_surface, t(16, 0, 5))
    await tick(hass, c, live_surface, t(16, 1, 10))
    assert await tick(hass, c, live_surface, t(16, 14, 10)) == "on"
    box["targets"] = (_evening_b(),)
    box["completed"] = True
    await refresh(hass, c, live_surface, t(16, 15, 5))
    await tick(hass, c, live_surface, t(16, 16, 10))
    await refresh(hass, c, live_surface, t(16, 30))
    await refresh(hass, c, live_surface, t(16, 30, 5))
    published_b = _evening_b()
    row = next(
        r
        for r in published_b["quarter_schedule"]
        if r["start"] == t(16, 30).isoformat()
    )
    assert row["executable"] and row["grid_export_target_kwh"] > 0
    assert c._plan.plan_id == "B"
    assert c._plan.row_covering(t(16, 30, 5)).executable
    assert state(hass, c) == "on"
    for second in range(70, 14 * 60 + 20, 60):
        assert await tick(hass, c, live_surface, t(16, 30, second)) == "on"
    assert c._quarter is not None and c._quarter.intent == "net_export"


def _admission_target(kwh, export_kwh):
    """A net_export target whose only upcoming row carries the given energies."""
    pubd = _newer(t(16, 0), t(17, 0), {t(16, 30): 2.0}, pid="Z", intent="net_export")
    for row in pubd["quarter_schedule"]:
        if row["start"] == t(16, 30).isoformat():
            row["battery_kwh"] = kwh
            row["grid_export_target_kwh"] = export_kwh
    return pubd


@pytest.mark.parametrize(
    ("kwh", "export_kwh", "admitted"),
    [(0.0, 0.0, False), (2.0, 0.0, True), (0.0, 2.0, True)],
    ids=["zero_energy", "battery_only", "export_only"],
)
def test_admission_stage_skips_only_a_zero_energy_row(kwh, export_kwh, admitted):
    """Admitted stage (execution.carry_quarter): a row with no battery energy and no
    export target is skipped; a row with either is admitted."""
    from custom_components.alpha_ems_manager.const import EXECUTION_INTENT_NET_EXPORT
    from custom_components.alpha_ems_manager.execution import carry_quarter

    got = carry_quarter(
        None,
        [_admission_target(kwh, export_kwh)],
        t(16, 29, 50),
        run=None,
        executable_intents=frozenset({EXECUTION_INTENT_NET_EXPORT}),
    )
    assert (got is not None) is admitted


async def _export_power_block(hass, c, box, surface, moment):
    await refresh(hass, c, surface, moment)
    return ((c.control_report or {}).get("execution") or {}).get("power")


async def test_power_diagnostics_show_the_running_export_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """#4989 AC-3: a 1.75 kWh export row reports 7.0 kW; no open row reports 0.0."""
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("export", 7.0)
    )
    box["targets"] = (
        pub(t(10, 0), t(14, 0), {t(10, 0): 1.75, t(12, 0): 2.0}, "net_export"),
    )
    await refresh(hass, c, live_surface, t(9, 45, 5))
    inside = await _export_power_block(hass, c, box, live_surface, t(10, 0, 5))
    assert inside is not None
    assert inside["basis"] == "campaign_window_rolling"
    assert inside["running_row_kw"] == 7.0
    # 11:00 is inside the plan but its row carries no export energy.
    later = await _export_power_block(hass, c, box, live_surface, t(11, 0, 5))
    assert later is not None
    assert later["running_row_kw"] == 0.0
    # A plan whose open quarter has no row at all: 0.0, not null and not a stale 7.0.
    assert c._plan is not None
    c._plan = replace(c._plan, rows=c._plan.rows[-2:])
    assert c._plan.row_covering(t(11, 0, 5)) is None
    report = c._stage_b_report(
        plan=None, snapshot=None, now=t(11, 0, 5), mode=c.control_mode
    )
    assert report["power"]["running_row_kw"] == 0.0
