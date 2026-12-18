"""Reserve-recovery scenarios on the fake AlphaESS (synthetic data only).

The driver re-plans every quarter with the real optimizer (``recovery_mode`` per
risk level, start state from the measured SoC) and writes the first quarter to
the fake through the integration's own volatile dispatch step builders. The fake
keeps registers, SoC and the call list, so each scenario can assert:

* the charge power and where in the window the charge lands;
* that only the shortfall is charged, from the measured SoC, never twice;
* that every inverter write is a volatile dispatch register (never a persistent
  setting) and that nothing is rewritten per change: a power change is one
  write, the duration is renewed before it expires.

Every scenario is parametrised over the three reserve states (off, on-not-raised,
on-raised). Level transitions and the HA restart are driven by the helpers here.
The HA restart is a real config-entry unload and setup (``restart_entry``): the
fake keeps its registers while its HA side is rebuilt, the integration builds a
new coordinator, and the integration's own first-action gate (#1838) is driven
through the live steering hook of that new coordinator.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    CommandStep,
    plan_dispatch_arm,
    plan_dispatch_floor_hold,
    plan_dispatch_power,
    plan_dispatch_rearm,
)
from custom_components.alpha_ems_manager.const import (
    CONF_ALLOW_GRID_CHARGING,
    CONF_STEERING,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.dispatch import deadman_minutes
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .conftest import TEST_TIMEZONE
from .fakes import FakeAlphaEss
from .tariff_fixtures import confirmed_tariffs  # noqa: F401
from .test_ems_live_steering import CHARGING, CONFIRMED
from .test_ems_live_steering import NOW as LIVE_NOW
from .test_lp_recovery_charge import (
    CAP,
    MIN_SOC,
    QN,
    STATES,
    _inputs,
    _low_problem,
    _runtime,
)
from .test_lp_recovery_charge import (
    _options as _state_options,
)
from .test_restart_scenarios import FakeStore

NOW = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
QUARTER_MIN = 15
STEP_H = 0.25
DIP = 20  # a cheap quarter inside the normal window
BASE_PRICE = 0.30
MAX_KW = 5.0  # the synthetic inverter's maximum safe charge power
VOLATILE = {
    DISPATCH_POWER,
    DISPATCH_DURATION,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_PV_SWITCH,
    DISPATCH_MODE_SELECT,
    DISPATCH_ENABLE,
}
RECOVERY = "reserve_recovery_buy"
FLOOR_KWH = MIN_SOC * CAP


def _options(state: str) -> dict:
    """The state's options, with the level target at the scenario floor.

    These scenarios test the recovery charge towards one floor (MIN_SOC). The
    level target is a floor of the reserve (#2723), so the raised state's own
    target (0.4) would move that floor; the reserve size has its own tests
    (test_lp_recovery_charge.py, test_floor_yoyo_regression.py).
    """
    options = _state_options(state)
    if options:
        options[rt.CONF_EMERGENCY_TARGET_NORMAL] = MIN_SOC
    return options


def _prices(dip_at: int | None = DIP) -> list[float]:
    """Absolute price per quarter from the scenario start (the dip is fixed in time)."""
    prices = [BASE_PRICE] * (QN * 3)
    if dip_at is not None:
        prices[dip_at] = 0.05
    return prices


async def _prepare(state: str, inputs):
    coord = type("C", (), {"hass": None, "emergency_reserve": None})()
    return await _runtime().async_prepare(coord, _options(state), NOW, inputs)


async def _plan_charge(state: str, soc_kwh: float, mode: str, prices: list[float]):
    """AC kWh the optimizer charges in each quarter from ``soc_kwh``."""
    base = _low_problem()
    problem = replace(
        base,
        steps=QN,
        step_h=STEP_H,
        import_price=list(prices),
        export_price=[0.0] * QN,
        load_kwh=[0.0] * QN,
        pv_kwh=[0.0] * QN,
        soc0_kwh=soc_kwh,
        recovery_mode=mode,
        max_import_kw=MAX_KW,
    )
    inputs = replace(_inputs(problem), fallback_problem=replace(problem, steps=QN - 2))
    problem = (await _prepare(state, inputs)).problem
    sol = build_and_solve(problem)
    assert sol.status == "Optimal"
    return problem, np.asarray(sol.charge_ac_kwh)


async def _apply(hass: HomeAssistant, steps: tuple[CommandStep, ...]) -> None:
    for s in steps:
        data: dict[str, Any] = {"entity_id": s.entity_id}
        if s.option is not None:
            data["option"] = s.option
        if s.value is not None:
            data["value"] = s.value
        await hass.services.async_call(s.domain, s.service, data, blocking=True)


class Driver:
    """The per-quarter loop: plan from the measured SoC, write, let time pass."""

    def __init__(self, hass: HomeAssistant, fake: FakeAlphaEss, state: str) -> None:
        self.hass = hass
        self.fake = fake
        self.state = state
        self.prices = _prices()
        self.charged_kwh = 0.0
        self.powers: list[float] = []  # AC kW charged per quarter
        self.modes: list[str] = []
        self._last_power: float | None = None  # planner memory, lost on restart
        self._last_duration: float | None = None
        self._holding = False
        self.q = 0  # quarters since the scenario start (the plan horizon slides)

    @property
    def soc_kwh(self) -> float:
        return self.fake.soc / 100.0 * CAP

    async def quarter(self, mode: str) -> float:
        """Plan and write one quarter, then advance the clock; return charge kW."""
        _, charge = await _plan_charge(
            self.state, self.soc_kwh, mode, self.prices[self.q : self.q + QN]
        )
        kw = float(charge[0]) / STEP_H
        kw = 0.0 if kw < 1e-6 else kw
        cutoff = math.ceil(FLOOR_KWH / CAP * 100.0)
        reg = self.fake.registers
        if kw > 0:
            self._holding = False
            if self.fake.inverter_mode() != "dispatch":
                await _apply(
                    self.hass,
                    plan_dispatch_arm(
                        mode=DISPATCH_MODE_SOC_CONTROL,
                        power_kw=-kw,
                        cutoff_soc_percent=cutoff,
                        duration_minutes=deadman_minutes(self._last_duration),
                        pv_enabled=True,
                    ),
                )
                self._last_power = -kw
                self._last_duration = float(reg[DISPATCH_DURATION])
            elif self._last_power is None or abs(-kw - reg[DISPATCH_POWER]) > 1e-6:
                await _apply(self.hass, plan_dispatch_power(-kw))
                self._last_power = -kw
        elif not self._holding and self.soc_kwh >= FLOOR_KWH - 1e-6:
            self._holding = True
            await _apply(
                self.hass, plan_dispatch_floor_hold(cutoff, deadman_minutes(None))
            )
        before = self.soc_kwh
        # beta.77.1: the dead-man is 180 s, renewed on every 60 s tick, so the
        # quarter is walked minute by minute and a running dispatch or hold is
        # renewed on each tick (the alternation value changes every time).
        for _ in range(QUARTER_MIN):
            if self.fake.inverter_mode() == "dispatch" and (kw > 0 or self._holding):
                minutes = deadman_minutes(float(reg[DISPATCH_DURATION]))
                await _apply(self.hass, plan_dispatch_rearm(minutes))
                self._last_duration = float(minutes)
            self.fake.advance(1)
        self.q += 1
        self.charged_kwh += max(0.0, self.soc_kwh - before)
        self.powers.append(kw)
        self.modes.append(mode)
        return kw

    async def run(self, modes: list[str]) -> None:
        for mode in modes:
            await self.quarter(mode)


async def restart_entry(
    hass: HomeAssistant, entry: MockConfigEntry, fake: FakeAlphaEss, driver: Driver
) -> Any:
    """HA restarts: a real config-entry unload and setup, the planner forgets.

    The fake keeps its registers, the running dispatch and the SoC, as the real
    inverter does; only its HA side is rebuilt. The driver keeps only what is
    measured (the SoC) and what is read back from the registers. Returns the
    new coordinator (its restart gate is not armed yet).
    """
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    for entity_id in VOLATILE:
        hass.states.async_remove(entity_id)
    fake.restart_ha(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    driver._last_power = None
    driver._last_duration = None
    driver._holding = False
    return entry.runtime_data


async def _live_rounds(coord: Any, state: str, rounds: int) -> list[tuple]:
    """Run the integration's live steering hook; return the targets per round.

    The planner result is scripted (a charging plan) and the marker store is
    empty, so this is a cold start: the first-action gate must hold the first
    rounds back. The reserve state sets the floor the gate and rows are built on.
    """
    store = FakeStore(None)
    floors = {"off": 20.0, "on_not_raised": 20.0, "on_raised": 40.0}
    coord.ems_shadow.tariff_assessment = CONFIRMED
    coord.ems_shadow.measured_soc_kwh = 1.0  # below the floor: a recovery charge
    coord.data = {
        "battery_plan": SimpleNamespace(
            state=SimpleNamespace(
                limits=SimpleNamespace(energy_for_soc=lambda p: p / 10.0)
            ),
            reserve=SimpleNamespace(rounded_write_floor_percent=floors[state]),
        )
    }
    if state != "off":
        coord.ems_shadow._emergency = SimpleNamespace(reserve_source="fresh")
    out: list[tuple] = []
    with (
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.RestartMarkerStore",
            return_value=store,
        ),
        patch(
            "homeassistant.loader.async_get_integration",
            AsyncMock(return_value=SimpleNamespace(version="1.0.0")),
        ),
        patch(
            "custom_components.alpha_ems_manager.ems_runtime.shadow.emergency_enabled",
            return_value=state != "off",
        ),
        patch.object(coord.ems_shadow, "async_run", AsyncMock(return_value=CHARGING)),
    ):
        for i in range(rounds):
            targets = await coord._async_live_targets(
                LIVE_NOW + i * timedelta(minutes=QUARTER_MIN), MagicMock()
            )
            out.append(tuple(targets))
    return out


def _make(hass: HomeAssistant, state: str, soc_kwh: float = 1.0):
    fake = FakeAlphaEss(hass)
    fake.battery_capacity_kwh = CAP
    fake.soc = soc_kwh / CAP * 100.0
    fake.registers[DISPATCH_CUTOFF_SOC] = 10.0
    return fake, Driver(hass, fake, state)


def _no_persistent_write(fake: FakeAlphaEss) -> None:
    """Only volatile dispatch registers are ever called, each with its payload.

    The owner marker is the EMS's own local helper, claimed by every own dispatch
    write including the floor hold (#2113); it is never an inverter setting.
    """
    assert fake.calls
    for domain, service, data in fake.calls:
        assert data["entity_id"] in VOLATILE | {BOOLEAN_EXECUTION_OWNER}, (
            domain,
            service,
            data,
        )
    for entity_id, count in fake.write_counts.items():
        assert entity_id in VOLATILE, entity_id
        assert count > 0


def _no_rewrite_per_change(fake: FakeAlphaEss, powers: list[float]) -> None:
    """The power register is written once per change; nothing else per quarter."""
    changes = 0
    last = 0.0
    for kw in powers:
        if kw > 0 and abs(-kw - last) > 1e-6:
            changes += 1
        if kw > 0:
            last = -kw
    assert fake.writes(DISPATCH_POWER) <= changes + 1  # + the floor hold (0 kW)
    assert fake.writes(DISPATCH_CUTOFF_SOC) <= 2  # arm, then at most the hold
    assert fake.writes(DISPATCH_MODE_SELECT) <= 2


def _shortfall() -> float:
    return FLOOR_KWH - 1.0


# --- normal ------------------------------------------------------------------


@pytest.mark.parametrize("state", STATES)
async def test_normal_charge_lands_in_the_cheapest_quarter_of_the_window(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state)
    await driver.run(["normal"] * 24)
    charging = [i for i, kw in enumerate(driver.powers) if kw > 0]
    assert charging and charging[0] == DIP and all(c >= DIP for c in charging)
    assert driver.charged_kwh == pytest.approx(_shortfall(), abs=1e-3)
    assert driver.soc_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    _no_persistent_write(fake)
    _no_rewrite_per_change(fake, driver.powers)


# --- elevated and imminent -----------------------------------------------------


@pytest.mark.parametrize("state", STATES)
async def test_elevated_charges_at_once_only_the_shortfall(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state)
    await driver.run(["elevated_risk"] * 12)
    assert driver.powers[0] > 0  # starts at once, not at the dip
    assert driver.charged_kwh == pytest.approx(_shortfall(), abs=1e-3)
    assert driver.soc_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    assert fake.inverter_mode() in {"dispatch", "self_consumption"}
    _no_persistent_write(fake)
    _no_rewrite_per_change(fake, driver.powers)


@pytest.mark.parametrize("state", STATES)
async def test_imminent_charges_at_the_maximum_safe_power(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state)
    await driver.run(["outage_imminent"] * 6)
    assert driver.powers[0] == pytest.approx(
        min(MAX_KW, _shortfall() / STEP_H), abs=1e-3
    )
    assert fake.read_back()[DISPATCH_POWER] <= 0.0
    assert driver.charged_kwh == pytest.approx(_shortfall(), abs=1e-3)
    assert max(driver.powers) <= MAX_KW + 1e-6
    _no_persistent_write(fake)
    _no_rewrite_per_change(fake, driver.powers)


# --- level transitions -------------------------------------------------------

TRANSITIONS = {
    "normal_to_elevated": ["normal", "normal", "elevated_risk", "elevated_risk"],
    "elevated_to_imminent": ["elevated_risk", "outage_imminent", "outage_imminent"],
    "imminent_to_elevated": ["outage_imminent", "elevated_risk", "elevated_risk"],
}


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("name", TRANSITIONS)
async def test_a_level_transition_mid_recovery_has_no_gap_and_no_double_charge(
    hass: HomeAssistant, state: str, name: str
) -> None:
    # A slower pack so the recovery spans several quarters.
    fake, driver = _make(hass, state, soc_kwh=0.0)
    driver.prices = _prices()
    await driver.run(TRANSITIONS[name] + ["elevated_risk"] * 12)
    shortfall = FLOOR_KWH
    charging = [i for i, kw in enumerate(driver.powers) if kw > 0]
    # No gap: once the charge has started it runs on until the floor is met.
    assert charging == list(range(charging[0], charging[-1] + 1))
    # No double charge: exactly the shortfall, and never above the floor.
    assert driver.charged_kwh == pytest.approx(shortfall, abs=1e-3)
    assert driver.soc_kwh <= FLOOR_KWH + 1e-3
    _no_persistent_write(fake)
    _no_rewrite_per_change(fake, driver.powers)


@pytest.mark.parametrize("state", STATES)
async def test_elevated_back_to_normal_defers_the_rest_to_the_cheapest_quarter(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state, soc_kwh=0.0)
    await driver.run(["elevated_risk"] + ["normal"] * 23)
    # The first quarter charged at once; what is left waits for the dip, and the
    # sum is still exactly the shortfall (no double charge).
    assert driver.powers[0] > 0
    later = [i for i, kw in enumerate(driver.powers) if kw > 0 and i > 0]
    assert later and later[0] == DIP
    assert driver.charged_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    _no_persistent_write(fake)


@pytest.mark.parametrize("state", STATES)
async def test_transition_up_switches_to_the_higher_mode_power(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state, soc_kwh=0.0)
    await driver.run(["normal", "normal", "outage_imminent"])
    assert driver.powers[0] == 0.0 and driver.powers[1] == 0.0  # waits for the dip
    assert driver.powers[2] == pytest.approx(min(MAX_KW, FLOOR_KWH / STEP_H), abs=1e-3)
    assert fake.inverter_mode() == "dispatch"


# --- HA restart mid-recovery ---------------------------------------------------


@pytest.fixture
async def entry(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> MockConfigEntry:
    """A real, loaded config entry that steers with the LP."""
    await hass.config.async_set_time_zone(TEST_TIMEZONE)
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={
            **mock_config_entry.options,
            CONF_STEERING: STEERING_EMS_LP,
            CONF_ALLOW_GRID_CHARGING: True,
        },
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.mark.usefixtures("confirmed_tariffs")
@pytest.mark.parametrize("state", STATES)
async def test_ha_restart_mid_charge_resumes_from_the_measured_soc(
    hass: HomeAssistant, entry: MockConfigEntry, state: str
) -> None:
    fake, driver = _make(hass, state, soc_kwh=0.0)
    # 1.5 kWh to go at 1.25 kWh per quarter (5 kW): restart after the first.
    await driver.run(["outage_imminent"])
    assert 0.0 < driver.soc_kwh < FLOOR_KWH
    soc_before = fake.soc
    old = entry.runtime_data
    coord = await restart_entry(hass, entry, fake, driver)
    assert coord is not old  # a real new coordinator, not the old object
    assert fake.soc == soc_before  # the pack keeps its charge
    assert fake.inverter_mode() == "dispatch"  # the dispatch keeps running
    assert hass.states.get(DISPATCH_POWER) is not None  # HA state rebuilt
    # The new coordinator's own first refresh armed the gate: a cold start.
    assert coord.ems_live.gate_pending
    assert coord.ems_live.restart_source == "cold"
    # Below the reserve the recovery charge never waits for the plan recovery
    # (#2227): the first cycle already publishes the reserve-recovery rows.
    targets = await _live_rounds(coord, state, 4)
    steered = [bool(t) for t in targets]
    assert all(steered), steered
    assert all(t["purchase_class"] == RECOVERY for first in targets[:1] for t in first)
    assert not coord.ems_live.gate_pending
    # Once the gate is satisfied the recovery resumes from the measured SoC:
    # only what was left, nothing twice.
    await driver.run(["outage_imminent"] * 4)
    assert driver.charged_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    assert driver.soc_kwh <= FLOOR_KWH + 1e-3
    assert driver.powers[1] > 0
    assert fake.writes(DISPATCH_MODE_SELECT) <= 2  # no second arm sequence
    assert fake.writes(DISPATCH_CUTOFF_SOC) <= 2
    _no_persistent_write(fake)


@pytest.mark.usefixtures("confirmed_tariffs")
@pytest.mark.parametrize("state", STATES)
async def test_ha_restart_after_the_charge_finished_charges_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, state: str
) -> None:
    fake, driver = _make(hass, state)
    await driver.run(["elevated_risk"] * 4)
    assert driver.soc_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    charged = driver.charged_kwh
    writes_before = fake.total_writes
    await restart_entry(hass, entry, fake, driver)
    await driver.run(["elevated_risk"] * 4)
    assert driver.charged_kwh == pytest.approx(charged, abs=1e-6)
    assert all(kw == 0.0 for kw in driver.powers[4:])
    # Only the volatile floor hold is re-issued (power 0), never a charge arm.
    hold = plan_dispatch_floor_hold(
        math.ceil(FLOOR_KWH / CAP * 100.0), deadman_minutes(None)
    )
    # beta.77.1: plus one dead-man renewal write per minute of the four quarters.
    renewals = 4 * QUARTER_MIN
    assert fake.total_writes <= writes_before + len(hold) + renewals
    assert fake.registers[DISPATCH_POWER] == 0.0
    _no_persistent_write(fake)


# --- a deficit below the minimum campaign is still recovered ------------------

SMALL_DEFICIT_KWH = 0.86


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("mode", ["normal", "elevated_risk", "outage_imminent"])
async def test_a_deficit_below_the_minimum_campaign_keeps_its_recovery_charge(
    state: str, mode: str
) -> None:
    from custom_components.alpha_ems_manager.ems.execution.capability import (
        ActuatorCapability,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import (
        ObjectiveBreakdown,
        PlanResult,
        StepPlan,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.hold_rounding import (
        round_to_hold,
    )

    prices = _prices()[:QN]
    problem0, _ = await _plan_charge(state, 1.0, mode, prices)
    b = problem0.battery
    # The floor the state resolved to (the higher one when raised).
    floor = b.capacity_kwh * b.min_soc_frac
    soc = floor - SMALL_DEFICIT_KWH
    problem, charge = await _plan_charge(state, soc, mode, prices)
    steps = tuple(
        StepPlan(
            step=i,
            import_kwh=float(c),
            export_kwh=0.0,
            charge_ac_kwh=float(c),
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=soc,
            stored_energy_value_eur_kwh=0.0,
        )
        for i, c in enumerate(charge)
    )
    plan = PlanResult(
        status="Optimal",
        objective_eur=0.0,
        breakdown=ObjectiveBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        steps=steps,
        end_soc_kwh=soc,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    charged = [i for i, c in enumerate(charge) if c > 1e-6]
    assert charged
    cap = ActuatorCapability.from_specs(b, problem.inverter, None)
    held, reasons = round_to_hold(
        plan, cap, problem, min_campaign_kwh=1.0, recovery_kwh=SMALL_DEFICIT_KWH
    )
    assert not set(charged) & set(reasons)
    assert sum(s.charge_ac_kwh for s in held.steps) > 0
    if mode == "normal":
        # The cheapest quarter of the window, not an earlier one.
        assert charged[0] == DIP
    else:
        assert charged[0] == 0  # at once
    # Without the shortfall the same plan is rounded to hold (the old bug).
    # (In the normal window the price dip makes the campaign pay by itself.)
    _, old = round_to_hold(plan, cap, problem, min_campaign_kwh=1.0)
    assert bool(old) == (mode != "normal")
