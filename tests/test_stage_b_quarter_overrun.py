"""Regression: no charge after an admitted charge row ends into a non-executable one.

**The beta.64 live observation, replayed on synthetic values.** Row 1 of a
two-row schedule is an executable recovery charge with a limited admitted
energy. Row 2 is published ``not_executable: lp_other_intent``. The run window is
far longer than the quarter, so the dead-man timer (20 minutes) outlives the
row. On the install, charging continued past the end of row 1 until the dead-man
expired a few minutes later, and the dispatch power rose at the boundary instead
of dropping to zero.

What the code says should happen
--------------------------------

``ExecutionSchedule.executing_quarter`` (execution.py) returns ``None`` for a
non-executable row, so ``AlphaEmsCoordinator._refresh_executing_quarter``
returns the ended row and ``_async_correct_setpoint`` calls
``_async_end_row(stop=True)`` and notes ``stopped_quarter_expired``.

What this test does
-------------------

It drives real sixty-second ticks (``_async_physical_tick``) across the boundary
on the Stage B harness (``LiveSurface`` keeps a 20-minute run timer and records
every register write). The plant follows the dispatch: it charges at the
written power (capped by the battery limit) while the dispatch is on and
draws nothing otherwise, so energy is *measured from what was written*.
Every write site is traced, not only the tick: the refresh at the boundary
(``step_once``) is driven too.

Parametrised over the emergency-reserve states (rule 7f243f0f): off, on and not
raised, on and raised.

Outcome: a guard test, not an expected failure
----------------------------------------------

The test PASSES on the current code in all three reserve states, so it is a
normal guard test and not a strict xfail. No write site that produces
post-boundary power was found: on the boundary tick
``coordinator.py:_async_correct_setpoint`` takes the ``ended is not None``
branch, ``_async_end_row(stop=True)`` writes the stop (dispatch off, power 0,
owner marker released) and the tick note is ``stopped_quarter_expired``; later
ticks see an inactive dispatch and write nothing. The reserve decision is not
read on this path, so the reserve states give the same trace. A mutation
(``stop=False`` in that call) makes all three cases fail on (a)-(c), so the
guard is not vacuous. The live beta.64 overrun therefore needs a different
trigger than this synthetic shape (for example a write-boundary or
economic-cadence refresh after the stop, or a row-1 shape this fixture does not
build).

Synthetic values only; no owner data.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    MIN_EXECUTABLE_QUARTER_KWH,
    OWNERSHIP_OWNED,
    PLAN_ADMISSION_LOOKBACK_SECONDS,
    TICK_SKIPPED_AWAITING_REFRESH,
    TICK_STOPPED_QUARTER_EXPIRED,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveDecision,
    RiskAssessment,
    RiskLevel,
)
from custom_components.alpha_ems_manager.execution import QuarterRow

from .beta36_trace import (
    CAMPAIGN_ID,
    PLAN_A,
    SITE_LOAD_W,
    charging_site,
    opens_at,
    published_target,
    step_clock,
    tick_at,
)
from .forecast_helpers import NORMAL as NORMAL_DAY
from .lp_targets import inject_targets
from .test_beta24_live_charge import (
    LiveSurface,
    charge_now_price,
    live_coordinator,
    step_once,
)

pytestmark = pytest.mark.usefixtures("control_surface")

QUARTER = timedelta(minutes=15)
TICK = timedelta(minutes=1)

#: What row 1 admits, in kWh at the battery. The plant below cannot deliver it in
#: fifteen minutes, so the row *expires* rather than being satisfied.
ADMITTED_KWH = 0.56
#: The plant's own charge limit in kW. 1.4 kW x 15 min = 0.35 kWh < 0.56 kWh.
PLANT_LIMIT_KW = 1.4
NON_EXECUTABLE_REASON = "lp_other_intent"

#: The run window is much longer than the quarter (two hours).
RUN_WINDOW = timedelta(hours=2)

RESERVE_STATES = ("off", "on_not_raised", "on_raised")

# Margin above the floor from which an own hold used to be released.
FLOOR_HOLD_RELEASE_MARGIN_PERCENT = 5.0


def reserve_decision(state: str) -> ReserveDecision | None:
    """Return the coordinator's emergency-reserve decision for one state."""
    if state == "off":
        return None
    frac = 0.8 if state == "on_raised" else 0.1
    opened = opens_at(0)
    return ReserveDecision(
        enabled=True,
        risk=RiskAssessment(
            RiskLevel.STORM if state == "on_raised" else RiskLevel.NORMAL,
            "storm_warning" if state == "on_raised" else "none",
            "synthetic",
            opened,
            opened + RUN_WINDOW,
            None,
            opened,
        ),
        floor_frac_per_step=(frac,),
        current_reserve_frac=frac,
        current_reserve_kwh=round(frac * 10.0, 3),
        backup_hours=None,
        next_change_at=None,
        next_change_frac=None,
        cost_eur=None,
        sources=(),
    )


def two_row_target(state: str, *, issued_at: datetime) -> dict:
    """Publish an executable charge row followed by a non-executable one."""
    rows = (
        QuarterRow(
            start=opens_at(0),
            end=opens_at(1),
            battery_kwh=ADMITTED_KWH,
            grid_authorised_kwh=2.0,
            grid_export_target_kwh=0.0,
            grid_export_caused_kwh=0.0,
            desired_grid_kw=ADMITTED_KWH / 0.25 + SITE_LOAD_W / 1000.0,
        ),
        QuarterRow(
            start=opens_at(1),
            end=opens_at(2),
            battery_kwh=0.0,
            grid_authorised_kwh=0.0,
            grid_export_target_kwh=0.0,
            grid_export_caused_kwh=0.0,
            desired_grid_kw=0.0,
            not_executable=NON_EXECUTABLE_REASON,
        ),
    )
    return published_target(
        PLAN_A,
        issued_at=issued_at,
        window_end=(opens_at(0) + RUN_WINDOW).isoformat(),
        stale_after=(opens_at(0) + RUN_WINDOW + QUARTER).isoformat(),
        battery_target_kwh=ADMITTED_KWH,
        intent=EXECUTION_INTENT_GRID_CHARGE,
        reserve_floor_kwh=8.0 if state == "on_raised" else 1.0,
        campaign_end=(opens_at(0) + RUN_WINDOW).isoformat(),
        quarter_schedule=[row.as_dict() for row in rows],
    )


def follow_the_dispatch(hass: HomeAssistant) -> float:
    """Point the plant at what the dispatch registers now say; return its kW.

    The site charges at the written power (capped) while the dispatch is on and
    the power register is non-zero (negative = charge), and idles otherwise.
    """
    enabled = hass.states.get(DISPATCH_ENABLE)
    power = hass.states.get(DISPATCH_POWER)
    kw = 0.0
    if enabled is not None and enabled.state == "on" and power is not None:
        try:
            kw = min(abs(float(power.state)), PLANT_LIMIT_KW)
        except ValueError:
            kw = 0.0
    charging_site(hass, battery_w=-kw * 1000.0)
    return kw


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


@pytest.mark.parametrize("refresh_first", [False, True], ids=["tick", "refresh"])
@pytest.mark.parametrize("reserve_state", RESERVE_STATES)
async def test_no_charge_after_an_admitted_row_ends_into_a_non_executable_row(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    reserve_state: str,
    refresh_first: bool,
) -> None:
    """Drive row 1, cross the boundary into row 2, and trace every write."""
    from .forecast_helpers import history_before, seed
    from .frank_capture import synthetic_day
    from .test_economic_published import allow_trading

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    inject_targets(
        coordinator,
        monkeypatch,
        lambda issued_at: (two_row_target(reserve_state, issued_at=issued_at),),
    )
    coordinator.emergency_reserve = reserve_decision(reserve_state)
    charging_site(hass)

    await step_once(hass, coordinator, live_surface, **step_clock(0))
    sustained = await step_once(hass, coordinator, live_surface, **step_clock(0))
    execution = sustained.get("execution") or {}
    assert (execution.get("ownership") or {}).get("state") == OWNERSHIP_OWNED
    assert coordinator._plan is not None
    assert coordinator._plan.campaign_id == CAMPAIGN_ID
    assert [row.executable for row in coordinator._plan.rows] == [True, False]
    assert coordinator._plan.rows[1].not_executable == NON_EXECUTABLE_REASON
    assert hass.states.get(DISPATCH_ENABLE).state == "on"

    energy_kwh = 0.0
    # Row 1: minutes 1..14, plant follows the written dispatch.
    for minute in range(1, 15):
        energy_kwh += follow_the_dispatch(hass) * TICK.total_seconds() / 3600.0
        await tick_at(hass, coordinator, live_surface, opens_at(0) + minute * TICK)
        coordinator.emergency_reserve = reserve_decision(reserve_state)
    assert energy_kwh > 0.2, "the row must actually charge before the boundary"
    assert energy_kwh < ADMITTED_KWH, "the row must expire, not be satisfied"

    # The boundary and the five minutes after it, every tick traced.
    boundary = opens_at(1)
    live_surface.calls.clear()
    notes: list[str | None] = []
    post_boundary_kwh = 0.0
    waited_kwh = 0.0
    for minute in range(0, 6):
        moment = boundary + minute * TICK
        kw = follow_the_dispatch(hass)
        energy_kwh += kw * TICK.total_seconds() / 3600.0
        post_boundary_kwh += kw * TICK.total_seconds() / 3600.0
        if not refresh_first and minute * TICK <= timedelta(
            seconds=PLAN_ADMISSION_LOOKBACK_SECONDS
        ):
            # #4400: until the boundary refresh completes (at most the admission
            # lookback) the tick neither starts nor stops anything; the dispatch
            # runs on at its old setpoint.
            waited_kwh += kw * TICK.total_seconds() / 3600.0
        if refresh_first and minute == 0:
            # The quarter refresh notices the boundary before the tick does.
            await step_once(hass, coordinator, live_surface, **step_clock(1))
        await tick_at(hass, coordinator, live_surface, moment)
        notes.append(coordinator._last_tick_reason)
        coordinator.emergency_reserve = reserve_decision(reserve_state)

    writes = [
        (call.data["entity_id"], call.data.get("value"), call.service)
        for call in live_surface.calls
    ]
    nonzero_power = [
        w
        for w in writes
        if w[0] == DISPATCH_POWER and w[1] is not None and float(w[1]) != 0.0
    ]
    cutoffs = [w[1] for w in writes if w[0] == DISPATCH_CUTOFF_SOC]
    trace = {"writes": writes, "notes": notes, "energy": energy_kwh}

    # (a) no setpoint of row 1 is written after the boundary: the only power
    # write allowed is the zero of the stop or the floor hold.
    assert not nonzero_power, trace
    # (b) energy stays within the admitted energy plus one resolution step.
    assert energy_kwh <= ADMITTED_KWH + MIN_EXECUTABLE_QUARTER_KWH + waited_kwh, trace
    assert post_boundary_kwh <= MIN_EXECUTABLE_QUARTER_KWH + waited_kwh, trace
    # (c) the boundary stops the row and says so, from whichever cadence got there
    # first. The tick path names it itself.
    if not refresh_first:
        # #4400: the first ticks wait for the boundary refresh, the first tick
        # past the lookback names the stop itself.
        stopped = [n for n in notes if n != TICK_SKIPPED_AWAITING_REFRESH]
        assert stopped[0] == TICK_STOPPED_QUARTER_EXPIRED, trace
    # (d) nothing of the row keeps charging and nothing holds the battery through
    # the dispatch any more (the own floor hold is removed, #3086: the reserve is
    # kept by the managed backup reserve instead). The dispatch is stopped, the
    # power is zero and the cutoff is back at its resting value, never below the
    # 4 % protection floor and never raised to the reserve floor through a hold.
    floor = coordinator.data["battery_plan"].reserve.rounded_write_floor_percent
    assert floor >= 4, trace
    soc = coordinator._read_soc_percent()
    assert soc is not None, trace
    assert float(hass.states.get(DISPATCH_POWER).state) == 0.0, trace
    assert coordinator._applied_setpoint_kw is None, trace
    assert all(float(c) >= 4 for c in cutoffs), trace
    if soc > floor + FLOOR_HOLD_RELEASE_MARGIN_PERCENT:
        assert hass.states.get(DISPATCH_ENABLE).state == "off", trace
        assert cutoffs and float(cutoffs[-1]) < floor, trace


@pytest.mark.parametrize("reserve_state", RESERVE_STATES)
async def test_an_unverified_boundary_stop_is_retried_and_not_filed_complete(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    reserve_state: str,
) -> None:
    """A stop that never lands keeps the row open and the energy attributed."""
    from .forecast_helpers import history_before, seed
    from .frank_capture import synthetic_day
    from .test_economic_published import allow_trading

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    inject_targets(
        coordinator,
        monkeypatch,
        lambda issued_at: (two_row_target(reserve_state, issued_at=issued_at),),
    )
    coordinator.emergency_reserve = reserve_decision(reserve_state)
    charging_site(hass)
    await step_once(hass, coordinator, live_surface, **step_clock(0))
    await step_once(hass, coordinator, live_surface, **step_clock(0))

    recorded: list = []
    original = type(coordinator)._record_completed_quarter

    def spy(self, row, *args, **kwargs):
        recorded.append(row.quarter_start)
        return original(self, row, *args, **kwargs)

    monkeypatch.setattr(type(coordinator), "_record_completed_quarter", spy)

    for minute in range(1, 15):
        follow_the_dispatch(hass)
        await tick_at(hass, coordinator, live_surface, opens_at(0) + minute * TICK)
        coordinator.emergency_reserve = reserve_decision(reserve_state)
    recorded.clear()

    # From the boundary on the dispatch refuses to switch off.
    stuck = {"on": True}
    apply = live_surface._apply

    def refuse_off(call, value):
        if stuck["on"] and call.data["entity_id"] == DISPATCH_ENABLE and value == "off":
            live_surface.calls.append(call)
            return
        apply(call, value)

    monkeypatch.setattr(live_surface, "_apply", refuse_off)
    # #4400: the first ticks after the boundary wait for the boundary refresh (at
    # most the admission lookback), so the stop is attempted from the first tick
    # past it. Those waiting ticks still run, only they stop nothing.
    boundary = opens_at(1)
    for minute in range(0, 3):
        follow_the_dispatch(hass)
        await tick_at(hass, coordinator, live_surface, boundary + minute * TICK)
        coordinator.emergency_reserve = reserve_decision(reserve_state)
    boundary = boundary + 3 * TICK
    live_surface.calls.clear()
    campaign_before = coordinator._campaign_realized_kwh
    for minute in range(0, 3):
        follow_the_dispatch(hass)
        await tick_at(hass, coordinator, live_surface, boundary + minute * TICK)
        coordinator.emergency_reserve = reserve_decision(reserve_state)
        # (1) never filed complete, never reset, retried on the next tick.
        assert recorded == [], minute
        assert coordinator._unrecorded_end is not None, minute
        assert coordinator._quarter_battery_kwh > 0.0, minute
    powers = [
        float(c.data["value"])
        for c in live_surface.calls
        if c.data["entity_id"] == DISPATCH_POWER
    ]
    assert not [p for p in powers if p != 0.0], powers
    # (2) the energy delivered until the real stop is in the campaign totals.
    assert coordinator._campaign_realized_kwh > campaign_before

    stuck["on"] = False
    follow_the_dispatch(hass)
    await tick_at(hass, coordinator, live_surface, boundary + 3 * TICK)
    assert recorded == [opens_at(0)]
    assert coordinator._unrecorded_end is None
    assert hass.states.get(DISPATCH_ENABLE).state in ("on", "off")
    floor = coordinator.data["battery_plan"].reserve.rounded_write_floor_percent
    assert floor >= 4
    assert float(hass.states.get(DISPATCH_POWER).state) == 0.0


async def test_a_measured_charge_is_never_described_as_a_hold(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    live_surface: LiveSurface,
) -> None:
    """The report's ``hold`` branch asks the plant, not the command."""
    coordinator = await live_coordinator(hass, config_data)
    charging_site(hass, battery_w=-1500.0)
    assert coordinator._measured_charging() is True
    charging_site(hass, battery_w=0.0)
    assert coordinator._measured_charging() is False
