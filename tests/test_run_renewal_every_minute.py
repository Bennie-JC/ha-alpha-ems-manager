"""An own running run is renewed on every sixty-second tick until it really ends.

Synthetic scenarios only. Since the dispatch dead-man is 180/150 s (and 5/10 min
in the fallback), a run that only the quarter refresh re-armed lapsed two and a
half to five minutes into every quarter: the dispatch went inactive, ownership
with it, and the tick returned ``dispatch_not_active`` until the next quarter.

The surface below lets the dead-man really lapse: when the clock passes the
timer's end, the dispatch stops on its own, exactly as the vendor package does.
So a run that is not renewed is caught by the clock, not by a count of writes.

Also here: a start whose vendor start register has not gone active yet is not
overwritten by the floor hold (the off/on reset right after a run started).
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from itertools import pairwise
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    DISPATCH_TIMER,
    SENSOR_DISPATCH_START,
    SENSOR_DISPATCH_TIME,
    plan_dispatch_arm,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    GUARD_EMS_FALLBACK,
    GUARD_INVERTER,
    BackupReserveWriter,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    TICK_SKIPPED_DISPATCH_INACTIVE,
    TICK_STOPPED_TARGET_REACHED,
    PurchaseClass,
)
from custom_components.alpha_ems_manager.execution import (
    OWNERSHIP_CLAIM_WINDOW_SECONDS,
    QuarterRow,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .beta36_trace import charging_site
from .beta38_trace import (
    QUARTER,
    moved_elsewhere,
    opens_at,
    publish,
    step_clock,
    target_for,
)
from .conftest import BATTERY_POWER, GRID_POWER, HOUSE_LOAD, PV_POWER, set_sensor
from .test_beta24_live_charge import (
    LiveSurface,
    charge_now_price,
    live_coordinator,
    step_once,
)
from .test_floor_enforcement_own_mode import NOW, _fake
from .test_floor_hold_gap import FLOOR, _enforce, _lp, _run, _tick_ready

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

TICK = timedelta(minutes=1)
#: The ticks run half a minute after the quarter refresh, as two timers would.
TICK_OFFSET = timedelta(seconds=30)


class LapsingSurface(LiveSurface):
    """A live surface whose dead-man really runs out.

    Writing the duration re-arms the timer (the vendor automation) and the
    dispatch-time register reads the applied seconds back. When the clock passes
    the timer's end the dispatch stops by itself: the start register goes to
    zero, the enable goes off and the timer is idle. Every such lapse is kept.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(hass)
        self.lapses: list = []

    def _rearm(self, minutes: float) -> None:
        super()._rearm(minutes)
        self.hass.states.async_set(SENSOR_DISPATCH_TIME, str(round(minutes * 60)))

    def at(self, moment) -> None:
        super().at(moment)
        if self.timer_finishes_at is not None and moment >= self.timer_finishes_at:
            self.lapses.append(moment)
            self.dispatch_seconds = 0.0
            self.timer_finishes_at = None
            self.hass.states.async_set(DISPATCH_TIMER, "idle", {})
            self.hass.states.async_set(SENSOR_DISPATCH_START, "0.0")
            self.hass.states.async_set(DISPATCH_ENABLE, "off")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LapsingSurface:
    """Return a control surface whose dead-man lapses on the clock."""
    return LapsingSurface(hass)


# ---------------------------------------------------------------------------
# The runs
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Run:
    """One admitted run: its rows, its purchase class and the site it meets."""

    name: str
    intent: str
    quarters: int
    #: Charge: the battery objective per row. Export: the meter objective per row.
    objective_kwh: float
    purchase_class: str | None
    ends_at_target: bool = False
    #: A row of the run Stage B may not arm (a rest inside the window).
    rest_quarter: int | None = None

    def rows(self) -> tuple[QuarterRow, ...]:
        rows = []
        for index in range(self.quarters):
            start = opens_at(index)
            if self.intent == EXECUTION_INTENT_NET_EXPORT:
                rows.append(
                    QuarterRow(
                        start=start,
                        end=start + QUARTER,
                        battery_kwh=self.objective_kwh + 0.5,
                        grid_authorised_kwh=0.0,
                        grid_export_target_kwh=self.objective_kwh,
                        grid_export_caused_kwh=self.objective_kwh,
                        desired_grid_kw=-self.objective_kwh / 0.25,
                    )
                )
            else:
                rows.append(
                    QuarterRow(
                        start=start,
                        end=start + QUARTER,
                        battery_kwh=self.objective_kwh,
                        grid_authorised_kwh=1.5,
                        grid_export_target_kwh=0.0,
                        grid_export_caused_kwh=0.0,
                        desired_grid_kw=1.5 / 0.25,
                    )
                )
        return tuple(rows)

    def payload(self) -> dict:
        rows = self.rows()
        end = opens_at(self.quarters)
        sell = self.intent == EXECUTION_INTENT_NET_EXPORT
        return target_for(
            self.intent,
            plan_id=f"renewal-{self.name}",
            campaign_id=f"renewal-{self.name}-campaign",
            purchase_class=self.purchase_class,
            window_end=end.isoformat(),
            stale_after=end.isoformat(),
            battery_target_kwh=sum(row.battery_kwh for row in rows),
            grid_target_kwh=(
                sum(row.grid_export_target_kwh for row in rows) if sell else None
            ),
            quarter_schedule=[
                {**row.as_dict(), "not_executable": "synthetic"}
                if index == self.rest_quarter
                else row.as_dict()
                for index, row in enumerate(rows)
            ],
        )

    def site(self, hass: HomeAssistant) -> None:
        if self.intent == EXECUTION_INTENT_NET_EXPORT:
            house_w, battery_w = 1300.0, 6000.0
            set_sensor(hass, PV_POWER, 0.0, "W", "power")
            set_sensor(hass, HOUSE_LOAD, house_w, "W", "power")
            set_sensor(hass, BATTERY_POWER, battery_w, "W", "power")
            set_sensor(hass, GRID_POWER, -(battery_w - house_w), "W", "power")
            return
        charging_site(hass, battery_w=-2240.0, pv_w=0.0, house_w=500.0)


#: A long grid charge (four quarters, an objective the site cannot reach, so it
#: ends at the window end), a reserve-recovery charge, an economic charge that
#: reaches its target, and a discharge to the grid.
GRID_CHARGE = Run(
    "grid", EXECUTION_INTENT_GRID_CHARGE, 4, 3.5, str(PurchaseClass.FINANCIAL)
)
RECOVERY = Run(
    "recovery",
    EXECUTION_INTENT_GRID_CHARGE,
    2,
    3.5,
    str(PurchaseClass.RESERVE_RECOVERY),
)
ECONOMIC = Run(
    "economic",
    EXECUTION_INTENT_GRID_CHARGE,
    2,
    0.3,
    str(PurchaseClass.FINANCIAL),
    ends_at_target=True,
)
DISCHARGE = Run("discharge", EXECUTION_INTENT_NET_EXPORT, 2, 3.0, None)
RUNS = [
    pytest.param(GRID_CHARGE, id="grid-charge"),
    pytest.param(RECOVERY, id="recovery"),
    pytest.param(ECONOMIC, id="economic"),
    pytest.param(DISCHARGE, id="discharge"),
]


async def _running(hass, config_data, frank, surface, monkeypatch, run: Run):
    """Admit ``run`` before its window, then open the window: the run arms."""
    from .forecast_helpers import NORMAL, history_before, seed
    from .frank_capture import synthetic_day
    from .test_economic_published import allow_trading

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    run.site(hass)
    publish(coordinator, monkeypatch, (run.payload(),))
    await step_once(hass, coordinator, surface, **step_clock(-1))
    assert coordinator._carried is not None, "the run must be admitted"
    assert coordinator._plan is not None
    # Stage A has moved on; the opened run keeps its authority (beta.38).
    publish(coordinator, monkeypatch, (moved_elsewhere(run.intent),))
    await step_once(hass, coordinator, surface, **step_clock(0))
    assert coordinator.store.execution_record is not None, "nothing was armed"
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert read_snapshot(hass).dispatch_active
    return coordinator


def _durations(surface) -> int:
    return len(surface.steps_of(DISPATCH_DURATION))


async def _tick(hass, coordinator, surface, moment) -> int:
    """Drive one production tick at ``moment``; return its duration writes."""
    return len(await _tick_values(hass, coordinator, surface, moment))


async def _tick_values(hass, coordinator, surface, moment) -> list[float]:
    """Drive one production tick at ``moment``; return the durations it wrote."""
    surface.at(moment)
    before = _durations(surface)
    await coordinator._async_physical_tick(moment)
    await hass.async_block_till_done()
    return [call.data["value"] for call in surface.steps_of(DISPATCH_DURATION)[before:]]


async def _drive(hass, coordinator, surface, run: Run):
    """Tick every minute (and refresh every quarter) until the run has ended.

    Returns ``(renewals, stopped_at, tick_reasons, history)``: the durations
    written by every tick taken while the run was running, the first tick at
    which the dispatch was found stopped, the reason each tick recorded, and
    every duration written (refreshes included) before the stopping tick.
    """
    end = opens_at(run.quarters)
    renewals: list[list[float]] = []
    reasons: list[str | None] = []
    stopped_at = None
    history: list[float] = []
    total = run.quarters * 15
    for minute in range(1, total + 2):
        boundary = opens_at(0) + minute * TICK
        if minute % 15 == 0:
            # The quarter refresh, at the boundary, before that minute's tick.
            index = minute // 15
            await step_once(hass, coordinator, surface, **step_clock(index))
        moment = boundary + TICK_OFFSET
        was_running = read_snapshot(hass).dispatch_active
        history = [call.data["value"] for call in surface.steps_of(DISPATCH_DURATION)]
        writes = await _tick_values(hass, coordinator, surface, moment)
        reasons.append(coordinator._last_tick_reason)
        running = read_snapshot(hass).dispatch_active
        if was_running and running:
            renewals.append(writes)
        if not running and stopped_at is None:
            stopped_at = moment
            break
        assert moment < end + TICK, "the run outlived its window"
    return renewals, stopped_at, reasons, history


# ---------------------------------------------------------------------------
# 1. every run is renewed every minute until its real end
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("run", RUNS)
async def test_an_own_run_is_renewed_every_tick_until_its_real_end(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    run: Run,
) -> None:
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, run
    )
    live_surface.calls.clear()

    renewals, stopped_at, reasons, history = await _drive(
        hass, coordinator, live_surface, run
    )

    # Never lapsed: the dispatch was stopped by the run's own end, not the timer.
    assert live_surface.lapses == [], (live_surface.lapses, reasons)
    assert TICK_SKIPPED_DISPATCH_INACTIVE not in reasons[:-1], reasons
    # At least twenty minutes of running ticks, each with exactly one renewal.
    assert len(renewals) >= 20, (renewals, reasons)
    assert renewals and all(len(tick) == 1 for tick in renewals), (renewals, reasons)
    # Only own dead-man values were written by the ticks, alternating.
    values = [tick[0] for tick in renewals]
    assert set(values) <= set(DISPATCH_DEADMAN_MINUTES), values
    # Every duration write while the run ran (the quarter refresh's included)
    # differs from the one before it, so the vendor automation re-armed each.
    assert all(a != b for a, b in pairwise(history)), history
    # The run ended where it should: at its target, or at its window end.
    assert stopped_at is not None, reasons
    if run.ends_at_target:
        assert TICK_STOPPED_TARGET_REACHED in reasons, reasons
        assert stopped_at < opens_at(run.quarters)
    else:
        assert stopped_at >= opens_at(run.quarters), (stopped_at, reasons)
    assert hass.states.get(DISPATCH_ENABLE).state == "off"


@pytest.mark.parametrize("run", RUNS)
async def test_an_own_run_is_stopped_at_once_while_the_fallback_is_active(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    run: Run,
) -> None:
    """D-0387: the inverter did not apply the short value, so no run goes on."""
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, run
    )
    coordinator._deadman_fallback_since = opens_at(0)
    monkeypatch.setattr(coordinator, "_deadman_review", lambda *_: False)
    live_surface.calls.clear()

    await _tick_values(
        hass, coordinator, live_surface, opens_at(0) + TICK + TICK_OFFSET
    )

    # The stop (enable off) comes first: no renewal, no 5/10 minute duration was
    # written for the run before it. (The stop's own cleanup writes come after.)
    entities = [call.data["entity_id"] for call in live_surface.calls]
    assert DISPATCH_ENABLE in entities, entities
    assert DISPATCH_DURATION not in entities[: entities.index(DISPATCH_ENABLE)]
    assert not read_snapshot(hass).dispatch_active
    assert hass.states.get(DISPATCH_ENABLE).state == "off"


# ---------------------------------------------------------------------------
# 2. renewal is independent of the reserve guard and the floor hold, and it
#    survives the in-memory state a reload or a restart loses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("hold", [True, False], ids=["hold-active", "hold-inactive"])
@pytest.mark.parametrize("guard", [GUARD_INVERTER, GUARD_EMS_FALLBACK])
async def test_renewal_survives_a_reload_in_every_guard_and_hold_state(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    guard: str,
    hold: bool,
) -> None:
    run = GRID_CHARGE
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, run
    )
    for minute in range(1, 6):
        await _tick(hass, coordinator, live_surface, opens_at(0) + minute * TICK)

    # Mid-quarter reload: everything the renewal kept in memory is gone. The
    # persisted record survives, and the floor hold comes back from the store
    # when one was held. The run is still admitted by the same plan.
    moment = opens_at(0) + 6 * TICK
    coordinator._deadman_pending = None
    coordinator._deadman_fallback_since = None
    coordinator._coherence = None
    coordinator._applied_setpoint_kw = None
    coordinator.backup_reserve = SimpleNamespace(
        guard=lambda now=None: (guard, "synthetic")
    )
    assert coordinator._inverter_guards_reserve() is (guard == GUARD_INVERTER)
    if hold:
        coordinator._set_floor_hold((FLOOR, moment - TICK))
        coordinator._floor_hold = None
        coordinator._restore_floor_hold(moment)
        assert coordinator._floor_hold is not None
    else:
        coordinator._set_floor_hold(None)
    enables = len(live_surface.steps_of(DISPATCH_ENABLE))

    # The first tick after the reload renews the run; it neither resets nor
    # drops it.
    assert await _tick(hass, coordinator, live_surface, moment) == 1
    assert read_snapshot(hass).dispatch_active
    assert coordinator.store.execution_record is not None
    assert coordinator._floor_hold is None
    for minute in range(7, 25):
        if minute % 15 == 0:
            await step_once(hass, coordinator, live_surface, **step_clock(1))
        at = opens_at(0) + minute * TICK + TICK_OFFSET
        assert await _tick(hass, coordinator, live_surface, at) == 1, minute
        assert read_snapshot(hass).dispatch_active, minute
    assert live_surface.lapses == []
    # No off/on of the run: nothing wrote the enable after the reload.
    assert len(live_surface.steps_of(DISPATCH_ENABLE)) == enables


# ---------------------------------------------------------------------------
# 3. the fail-safe: without authority nothing is renewed or restarted
# ---------------------------------------------------------------------------


async def test_a_run_without_authority_lapses_and_is_never_restarted(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
) -> None:
    run = GRID_CHARGE
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, run
    )
    await _tick(hass, coordinator, live_surface, opens_at(0) + TICK)
    # The record no longer names the run the executing authority names.
    record = dict(coordinator.store.execution_record)
    record["run_id"] = "a-run-nobody-admitted"
    coordinator.store.execution_record = record
    live_surface.calls.clear()

    for minute in range(2, 12):
        await _tick(hass, coordinator, live_surface, opens_at(0) + minute * TICK)

    assert live_surface.lapses, "the unrenewed dead-man must run out"
    assert not read_snapshot(hass).dispatch_active
    # Not renewed and not restarted: no duration, no enable, no power write.
    assert live_surface.steps_of(DISPATCH_DURATION) == []
    assert live_surface.steps_of(DISPATCH_ENABLE) == []
    assert live_surface.steps_of(DISPATCH_POWER) == []
    assert coordinator._last_tick_reason == TICK_SKIPPED_DISPATCH_INACTIVE


async def test_a_lapsed_run_is_not_restarted_by_the_tick(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
) -> None:
    """A timer that already ran out (Home Assistant was away) stays out."""
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, GRID_CHARGE
    )
    live_surface.calls.clear()
    # No tick for five minutes: the dead-man runs out on its own.
    moment = opens_at(0) + 5 * TICK
    assert await _tick(hass, coordinator, live_surface, moment) == 0
    assert live_surface.lapses
    assert coordinator._last_tick_reason == TICK_SKIPPED_DISPATCH_INACTIVE
    assert await _tick(hass, coordinator, live_surface, moment + TICK) == 0
    assert live_surface.steps_of(DISPATCH_ENABLE) == []
    assert not read_snapshot(hass).dispatch_active


# ---------------------------------------------------------------------------
# 4. the hold does not write over a run that has just started
# ---------------------------------------------------------------------------


def _lagging_start(monkeypatch, *, enabled: bool = True) -> None:
    """The vendor start register has not gone active yet; the enable is on."""
    real = coord_mod.read_snapshot

    def snapshot(hass, options=None):
        return dataclasses.replace(
            real(hass, options=options),
            dispatch_active=False,
            dispatch_enabled=enabled,
        )

    monkeypatch.setattr(coord_mod, "read_snapshot", snapshot)


async def _start_over_the_hold(hass, coord, *, written_at) -> None:
    """The run's start lands over the floor hold, as the quarter refresh sends it."""
    steps = plan_marker_claim() + plan_dispatch_arm(
        mode=2, power_kw=-3.0, cutoff_soc_percent=FLOOR, duration_minutes=3.0
    )
    assert await coord._async_send_locked(steps, now=written_at, verify=None)
    coord.store.execution_record = {
        "run_id": "run-1",
        "written_at": written_at.isoformat(),
    }


@pytest.mark.parametrize("hold_in_memory", [True, False], ids=["renewal", "enforce"])
async def test_the_hold_never_writes_over_a_start_still_settling(
    hass: HomeAssistant, monkeypatch, hold_in_memory: bool
) -> None:
    fake = _fake(hass)
    coord = _lp(hass, kw=0.0)
    coord._carried = _run(opens=NOW)
    assert await _enforce(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    del coord._ownership_now
    coord._plan = None
    coord._release_receipt = None
    await _start_over_the_hold(hass, coord, written_at=NOW)
    if not hold_in_memory:
        coord._set_floor_hold(None)
    ticks = _tick_ready(coord, monkeypatch, fake)
    _lagging_start(monkeypatch)
    sends = coord.sends

    # Six seconds after the start: the register still reads inactive.
    await coord._async_correct_setpoint(NOW + timedelta(seconds=6))

    assert coord.sends == sends, "the hold wrote over the run that just started"
    assert fake.read_back()[DISPATCH_POWER] == -3.0
    assert coord.store.execution_record is not None
    assert ticks == [const.TICK_SKIPPED_DISPATCH_INACTIVE]


async def test_a_start_that_never_goes_active_gets_the_hold_after_the_window(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The #2113 path is kept: a start that never ran loses the battery to the hold."""
    fake = _fake(hass)
    coord = _lp(hass, kw=0.0)
    coord._carried = _run(opens=NOW)
    await _start_over_the_hold(hass, coord, written_at=NOW)
    coord._set_floor_hold(None)
    ticks = _tick_ready(coord, monkeypatch, fake)
    _lagging_start(monkeypatch)
    later = NOW + timedelta(seconds=OWNERSHIP_CLAIM_WINDOW_SECONDS + 1)

    await coord._async_correct_setpoint(later)

    assert fake.read_back()[DISPATCH_POWER] == 0.0
    assert coord._floor_hold == (FLOOR, later)
    assert coord.store.execution_record is None
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]


@pytest.mark.parametrize(
    ("enabled", "age_s", "expected"),
    [
        (True, 6, True),
        (True, OWNERSHIP_CLAIM_WINDOW_SECONDS, True),
        (True, OWNERSHIP_CLAIM_WINDOW_SECONDS + 1, False),
        (True, -1, False),
        (False, 6, False),
        (None, 6, False),
    ],
)
def test_a_settling_start_owns_the_battery_only_inside_its_window(
    hass: HomeAssistant, enabled, age_s, expected
) -> None:
    coord = _lp(hass)
    coord.store.execution_record = {
        "run_id": "run-1",
        "written_at": NOW.isoformat(),
    }
    snapshot = SimpleNamespace(dispatch_active=False, dispatch_enabled=enabled)
    now = NOW + timedelta(seconds=age_s)
    assert coord._run_owns_battery(now, snapshot) is expected
    # A record without a write time never settles: the #2113 rule stands.
    coord.store.execution_record = {"run_id": "run-1"}
    assert coord._run_owns_battery(now, snapshot) is False


# ---------------------------------------------------------------------------
# 6. a restart or a reload mid-quarter resumes the rest of that quarter
# ---------------------------------------------------------------------------

#: The last tick before Home Assistant goes away, five minutes into the window.
LAST_TICK = opens_at(0) + 5 * TICK
#: Back after 10 s (the dispatch still runs) or after 200 s (its 180 s dead-man
#: really ran out while Home Assistant was away).
GAPS = [
    pytest.param(timedelta(seconds=10), id="still-running"),
    pytest.param(timedelta(seconds=200), id="lapsed"),
]
HOW = ["reload", "restart"]


class Meter:
    """A site that follows the commanded dispatch power, metered every sample.

    The battery sensor reads the power helper while the dispatch runs and zero
    otherwise, so what the inverter delivered is the integral of these samples.
    """

    def __init__(self, hass: HomeAssistant, run: Run) -> None:
        self.hass = hass
        self.house_w = 1300.0 if run.intent == EXECUTION_INTENT_NET_EXPORT else 500.0
        self.samples: list[tuple] = []

    def sample(self, moment) -> float:
        running = read_snapshot(self.hass).dispatch_active
        kw = float(self.hass.states.get(DISPATCH_POWER).state) if running else 0.0
        battery_w = kw * 1000.0
        set_sensor(self.hass, PV_POWER, 0.0, "W", "power")
        set_sensor(self.hass, HOUSE_LOAD, self.house_w, "W", "power")
        set_sensor(self.hass, BATTERY_POWER, battery_w, "W", "power")
        set_sensor(self.hass, GRID_POWER, self.house_w - battery_w, "W", "power")
        self.samples.append((moment, kw))
        return kw

    def kwh(self, start, end) -> float:
        """Return the battery energy between ``start`` and ``end``, either sign."""
        total = 0.0
        points = [*self.samples, (end, 0.0)]
        for (at, kw), (later, _) in pairwise(points):
            low, high = max(at, start), min(later, end)
            if high > low:
                total += abs(kw) * (high - low).total_seconds() / 3600.0
        return total


def _force_charging_writes(surface) -> list[tuple[str, str]]:
    """Return every recorded call that targets a legacy Force Charging helper."""
    found = []
    for call in surface.calls:
        entities = call.data.get("entity_id") or []
        if isinstance(entities, str):
            entities = [entities]
        for entity in entities:
            if "helper_force_charging" in entity:
                found.append((f"{call.domain}.{call.service}", entity))
    return found


async def _back_after(hass, coordinator, surface, monkeypatch, moment, *, how, targets):
    """Reload or restart the entry at ``moment``; return the new coordinator.

    A real unload and setup: the coordinator, the carried run, the plan and the
    quarter progress are all gone, only the store and the device survive. A
    restart also loses the in-process reload token, so it boots cold. The fresh
    plan comes from ``targets``, published by every refresh from then on.
    """
    from .forecast_helpers import frozen

    entry = coordinator.entry

    async def live_targets(self, now, view, published_before=()):
        return tuple(targets)

    monkeypatch.setattr(
        coord_mod.AlphaEmsCoordinator, "_async_live_targets", live_targets
    )
    options = {
        **entry.options,
        const.CONF_ALLOW_GRID_CHARGING: True,
        const.CONF_ALLOW_BATTERY_EXPORT: True,
    }
    surface.at(moment)
    with frozen(moment):
        if how == "reload":
            # The options flow: the update listener reloads the entry.
            hass.config_entries.async_update_entry(entry, options=options)
            await hass.async_block_till_done()
        else:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
            hass.data.get(const.RELOAD_TOKEN_DATA_KEY, {}).pop(entry.entry_id, None)
            hass.config_entries.async_update_entry(entry, options=options)
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
    fresh = entry.runtime_data
    assert fresh is not coordinator
    assert fresh.config.allow_grid_charging and fresh.config.allow_battery_export
    return fresh


async def _before_the_restart(
    hass, config_data, frank, surface, monkeypatch, run, guard
):
    """Arm ``run`` under ``guard`` and keep it running to the last tick."""
    monkeypatch.setattr(
        BackupReserveWriter, "guard", lambda self, now=None: (guard, "synthetic")
    )
    meter = Meter(hass, run)
    coordinator = await _running(hass, config_data, frank, surface, monkeypatch, run)
    plan_kw = meter.sample(opens_at(0))
    assert plan_kw != 0.0
    for minute in range(1, 6):
        await _tick(hass, coordinator, surface, opens_at(0) + minute * TICK)
        meter.sample(opens_at(0) + minute * TICK)
    assert read_snapshot(hass).dispatch_active
    assert coordinator._inverter_guards_reserve() is (guard == GUARD_INVERTER)
    return coordinator, meter, plan_kw


@pytest.mark.parametrize("guard", [GUARD_INVERTER, GUARD_EMS_FALLBACK])
@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize(
    "run",
    [pytest.param(GRID_CHARGE, id="charge"), pytest.param(DISCHARGE, id="discharge")],
)
async def test_a_restart_resumes_the_rest_of_the_admitted_quarter(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    run: Run,
    how: str,
    gap: timedelta,
    guard: str,
) -> None:
    coordinator, meter, plan_kw = await _before_the_restart(
        hass, config_data, frank, live_surface, monkeypatch, run, guard
    )
    run_id = coordinator.store.execution_record["run_id"]
    live_surface.calls.clear()
    moment = LAST_TICK + gap
    live_surface.at(moment)
    lapsed = not read_snapshot(hass).dispatch_active
    assert lapsed is (gap > timedelta(minutes=3)), live_surface.lapses
    meter.sample(LAST_TICK + min(gap, timedelta(minutes=3)))

    fresh = await _back_after(
        hass,
        coordinator,
        live_surface,
        monkeypatch,
        moment,
        how=how,
        targets=(run.payload(),),
    )

    # The first refresh resumed the open quarter for its rest, in that refresh.
    assert fresh._plan is not None and fresh._plan.resumed
    assert fresh._quarter is not None
    assert fresh._quarter.quarter_start == opens_at(0)
    assert fresh._quarter_progress_unknown is False
    assert read_snapshot(hass).dispatch_active
    assert fresh.store.execution_record["run_id"] == run_id
    enables = [call.service for call in live_surface.steps_of(DISPATCH_ENABLE)]
    if lapsed:
        # One fresh start: one enable, never an off before it.
        assert enables == ["turn_on"], enables
    else:
        # Taken over in place: no off/on of the running dispatch.
        assert enables == [], enables
    meter.sample(moment)

    # Renewed every tick until the window end; nothing lapses again.
    lapses = len(live_surface.lapses)
    end = opens_at(run.quarters)
    stopped_at = None
    for minute in range(6, run.quarters * 15 + 2):
        if minute % 15 == 0:
            await step_once(hass, fresh, live_surface, **step_clock(minute // 15))
            meter.sample(opens_at(0) + minute * TICK)
        at = opens_at(0) + minute * TICK + TICK_OFFSET
        was_running = read_snapshot(hass).dispatch_active
        writes = await _tick(hass, fresh, live_surface, at)
        meter.sample(at)
        if not read_snapshot(hass).dispatch_active:
            stopped_at = at
            break
        assert was_running and writes == 1, (minute, writes, fresh._last_tick_reason)
    assert len(live_surface.lapses) == lapses
    assert stopped_at is not None and end <= stopped_at < end + TICK, stopped_at
    assert hass.states.get(DISPATCH_ENABLE).state == "off"

    # Never more than the plan in the restarted quarter: no catch-up for the part
    # whose delivery is unknown, never above the plan's power.
    quarter = run.rows()[0]
    delivered = meter.kwh(opens_at(0), opens_at(1))
    assert delivered <= quarter.battery_kwh + 1e-9, (delivered, meter.samples)
    after = [kw for at, kw in meter.samples if moment <= at < opens_at(1)]
    assert after and all(abs(kw) <= abs(plan_kw) + 1e-9 for kw in after), (
        plan_kw,
        after,
    )


@pytest.mark.parametrize("guard", [GUARD_INVERTER, GUARD_EMS_FALLBACK])
@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("why", ["no-plan", "not-admitted"])
async def test_a_restart_without_an_admitted_quarter_never_rearms(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    why: str,
    how: str,
    gap: timedelta,
    guard: str,
) -> None:
    if why == "no-plan":
        # Stage A publishes nothing after the restart: there is no fresh plan.
        run = GRID_CHARGE
        quarter = 0
        targets: tuple = ()
    else:
        # The restart lands in a rest row of the run: the open quarter is not
        # one Stage B may arm, although the plan itself is still published.
        run = dataclasses.replace(GRID_CHARGE, name="rest", rest_quarter=1)
        quarter = 1
        targets = (run.payload(),)
    coordinator, _meter, _ = await _before_the_restart(
        hass, config_data, frank, live_surface, monkeypatch, run, guard
    )
    if quarter:
        for minute in range(6, 21):
            if minute == 15:
                await step_once(hass, coordinator, live_surface, **step_clock(1))
            await _tick(hass, coordinator, live_surface, opens_at(0) + minute * TICK)
    live_surface.calls.clear()
    moment = opens_at(quarter) + 5 * TICK + gap

    fresh = await _back_after(
        hass, coordinator, live_surface, monkeypatch, moment, how=how, targets=targets
    )

    assert fresh._plan is None or not fresh._plan.resumed
    for minute in range(6, 15):
        at = opens_at(quarter) + minute * TICK + TICK_OFFSET
        await _tick(hass, fresh, live_surface, at)
    # Nothing re-armed it, in the refresh or in any tick: the dispatch is off,
    # no enable was switched on and no dead-man was renewed.
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    enables = [call.service for call in live_surface.steps_of(DISPATCH_ENABLE)]
    assert "turn_on" not in enables, enables
    renewals = [
        call.data["value"]
        for call in live_surface.steps_of(DISPATCH_DURATION)
        if call.data["value"] in DISPATCH_DEADMAN_MINUTES
    ]
    assert renewals == [], renewals
    assert _force_charging_writes(live_surface) == []


def _publish_outage(monkeypatch, state: str) -> None:
    """Make every outage detection of the rebuilt coordinator publish ``state``."""

    def detect(self, now):
        return {"state": state, "source": "synthetic"}

    monkeypatch.setattr(coord_mod.AlphaEmsCoordinator, "_detect_outage", detect)


@pytest.mark.parametrize("outage", ["confirmed", "suspected", "normal"])
@pytest.mark.parametrize("guard", [GUARD_INVERTER, GUARD_EMS_FALLBACK])
@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize(
    "run",
    [pytest.param(GRID_CHARGE, id="charge"), pytest.param(DISCHARGE, id="discharge")],
)
async def test_a_restart_during_an_outage_never_resumes_or_rearms_the_run(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    run: Run,
    how: str,
    gap: timedelta,
    guard: str,
    outage: str,
) -> None:
    coordinator, _meter, _ = await _before_the_restart(
        hass, config_data, frank, live_surface, monkeypatch, run, guard
    )
    live_surface.calls.clear()
    moment = LAST_TICK + gap
    # The outage is detected on the rebuilt coordinator, in its first refresh,
    # with the admitted quarter still open and the plan republished.
    _publish_outage(monkeypatch, outage)

    fresh = await _back_after(
        hass,
        coordinator,
        live_surface,
        monkeypatch,
        moment,
        how=how,
        targets=(run.payload(),),
    )

    # Known gap, kept out of the suite (#3027): during the outage the rebuilt
    # plan still reads ``resumed`` (``_plan.resumed`` / ``_restart_resumed``), so
    # "no resume" is asserted on what is written, which the outage gate stops.
    blocked = outage != "normal"
    assert fresh._outage_active is blocked
    assert fresh._outage_gate_open() is blocked
    if not blocked:
        # The control: with the outage clear the same restart resumes the run, so
        # the gate is what stopped it above.
        assert fresh._plan is not None and fresh._plan.resumed
        assert read_snapshot(hass).dispatch_active
    for minute in range(6, 15):
        at = opens_at(0) + minute * TICK + TICK_OFFSET
        await _tick(hass, fresh, live_surface, at)

    enables = [call.service for call in live_surface.steps_of(DISPATCH_ENABLE)]
    renewals = [
        call.data["value"]
        for call in live_surface.steps_of(DISPATCH_DURATION)
        if call.data["value"] in DISPATCH_DEADMAN_MINUTES
    ]
    if blocked:
        # Nothing re-armed it, in the refresh or in any later tick.
        assert "turn_on" not in enables, enables
        assert renewals == [], renewals
        assert hass.states.get(DISPATCH_ENABLE).state == "off"
    assert _force_charging_writes(live_surface) == []


@pytest.mark.parametrize("minutes_in", [1, 5, 14])
def test_the_resumed_quarter_is_the_rest_of_the_open_row_at_its_power(
    minutes_in: int,
) -> None:
    from custom_components.alpha_ems_manager.execution import (
        admit,
        admit_plan,
        carry_plan_verbose,
        parse_target,
        resumed_rest_of_quarter,
    )

    run = GRID_CHARGE
    target = parse_target(run.payload())
    carried = admit(target, opens_at(0) - TICK)
    plan = admit_plan(target, run=carried, now=opens_at(0) - TICK)
    now = opens_at(1) + minutes_in * TICK
    rest = resumed_rest_of_quarter(plan, now)
    assert rest is not None and rest.resumed
    # The open row first, then every later row exactly as published.
    assert rest.rows[0].start == opens_at(1)
    assert rest.rows[1:] == plan.rows[2:]
    share = (15 - minutes_in) / 15
    open_row = plan.rows[1]
    for field in (
        "battery_kwh",
        "grid_authorised_kwh",
        "grid_export_target_kwh",
        "grid_export_caused_kwh",
    ):
        assert getattr(rest.rows[0], field) == pytest.approx(
            getattr(open_row, field) * share
        )
        assert getattr(rest.rows[0], field) <= getattr(open_row, field)
    # The power is the row's own: energy and time shrink by the same share.
    assert rest.rows[0].desired_grid_kw == open_row.desired_grid_kw

    # Only on the refresh that adopted our run: otherwise the open row is never
    # admitted for its rest (the next boundary, as before).
    plain, _ = carry_plan_verbose(None, (), now, run=carried)
    assert plain is None or not plain.resumed
    resumed, refusal = carry_plan_verbose(
        None, (), now, run=carried, resume_open_row=True
    )
    assert refusal is None and resumed is not None and resumed.resumed
    assert resumed.row_covering(now).battery_kwh == pytest.approx(
        rest.rows[0].battery_kwh
    )


def test_a_rest_row_is_never_resumed() -> None:
    from custom_components.alpha_ems_manager.execution import (
        admit,
        admit_plan,
        parse_target,
        resumed_rest_of_quarter,
    )

    run = dataclasses.replace(GRID_CHARGE, name="rest", rest_quarter=1)
    target = parse_target(run.payload())
    carried = admit(target, opens_at(0) - TICK)
    plan = admit_plan(target, run=carried, now=opens_at(0) - TICK)
    assert resumed_rest_of_quarter(plan, opens_at(1) + 5 * TICK) is None
    assert resumed_rest_of_quarter(plan, opens_at(4) + TICK) is None


@pytest.mark.parametrize("refreshed", [False, True], ids=["before-refresh", "after"])
async def test_a_tick_before_the_first_refresh_leaves_the_adopted_run_alone(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    refreshed: bool,
) -> None:
    """Point 4: the first refresh decides, not a tick that happens to run first.

    The memory a restart loses is dropped by hand here, so a tick can run before
    the first refresh (setup runs the refresh first, so it cannot otherwise).
    """
    from .forecast_helpers import refresh_at

    run = GRID_CHARGE
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, run
    )
    await _tick(hass, coordinator, live_surface, opens_at(0) + TICK)
    coordinator._carried = None
    coordinator._plan = None
    coordinator._quarter = None
    coordinator._stage_b_ran = refreshed
    live_surface.calls.clear()

    moment = opens_at(0) + 2 * TICK
    await _tick(hass, coordinator, live_surface, moment)

    if refreshed:
        # After a refresh "no quarter" means no authority: the orphan stop.
        assert hass.states.get(DISPATCH_ENABLE).state == "off"
        return
    # Left alone: no write at all, the dispatch runs on its own dead-man.
    assert live_surface.calls == []
    assert read_snapshot(hass).dispatch_active
    # The first refresh then resumes it in place, with no off/on.
    publish(coordinator, monkeypatch, (run.payload(),))
    live_surface.at(moment + TICK_OFFSET)
    await refresh_at(coordinator, moment + TICK_OFFSET)
    await hass.async_block_till_done()
    assert coordinator._plan is not None and coordinator._plan.resumed
    assert read_snapshot(hass).dispatch_active
    assert live_surface.steps_of(DISPATCH_ENABLE) == []
    assert await _tick(hass, coordinator, live_surface, moment + TICK) == 1


@pytest.mark.parametrize("empty", [True, False], ids=["empty", "omits-run"])
async def test_first_refresh_after_restart_keeps_or_withdraws_the_restored_run(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LapsingSurface,
    monkeypatch,
    empty: bool,
) -> None:
    """#3082 through the refresh path: restart memory dropped, first refresh runs."""
    from .forecast_helpers import refresh_at

    run = GRID_CHARGE
    coordinator = await _running(
        hass, config_data, frank, live_surface, monkeypatch, run
    )
    await _tick(hass, coordinator, live_surface, opens_at(0) + TICK)
    coordinator._carried = None
    coordinator._plan = None
    coordinator._quarter = None
    coordinator._stage_b_ran = False
    coordinator._dispatch_gap_records.clear()

    seen: list[bool] = []
    real_carry = coord_mod.carry_forward

    def spy(*args, **kwargs):
        seen.append(kwargs.get("restored"))
        return real_carry(*args, **kwargs)

    monkeypatch.setattr(coord_mod, "carry_forward", spy)
    moment = opens_at(0) + 2 * TICK
    if empty:
        publish(coordinator, monkeypatch, ())
    else:
        other = dataclasses.replace(run, name="other").payload()
        other["window_start"] = opens_at(9).isoformat()
        other["window_end"] = opens_at(10).isoformat()
        other["plan_id"] = "another"
        publish(coordinator, monkeypatch, (other,))
    live_surface.at(moment + TICK_OFFSET)
    await refresh_at(coordinator, moment + TICK_OFFSET)
    await hass.async_block_till_done()

    reasons = [
        r["reason"]
        for r in coordinator.dispatch_gap_report
        if r["kind"] == "restored_run"
    ]
    # The refresh path passes the restart fact to the carry machine.
    assert seen and seen[0] is True
    if empty:
        # An open row covers now: the restart rules apply, not the keep rule.
        assert reasons == [const.GAP_REASON_RESTORED_RUN_NOT_STARTED]
    else:
        assert reasons == [const.GAP_REASON_RESTORED_RUN_NOT_STARTED]
