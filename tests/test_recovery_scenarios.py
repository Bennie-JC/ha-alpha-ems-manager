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
The HA restart uses the fake's rebuild of the HA side plus a planner that lost
its memory (``restart_entry``); the integration's own restart gate belongs to
#1838 and is not exercised here.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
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
from custom_components.alpha_ems_manager.dispatch import deadman_minutes
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .fakes import FakeAlphaEss
from .test_lp_recovery_charge import (
    CAP,
    MIN_SOC,
    QN,
    STATES,
    _inputs,
    _low_problem,
    _options,
    _runtime,
)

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
FLOOR_KWH = MIN_SOC * CAP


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
                        duration_minutes=int(deadman_minutes(self._last_duration)),
                        pv_enabled=True,
                    ),
                )
                self._last_power = -kw
                self._last_duration = float(reg[DISPATCH_DURATION])
            elif self._last_power is None or abs(-kw - reg[DISPATCH_POWER]) > 1e-6:
                await _apply(self.hass, plan_dispatch_power(-kw))
                self._last_power = -kw
            remaining = float(reg[DISPATCH_DURATION]) - self.fake.elapsed_minutes
            if remaining <= QUARTER_MIN:
                # Renewed before it expires, to the other alternation value.
                minutes = deadman_minutes(float(reg[DISPATCH_DURATION]))
                await _apply(self.hass, plan_dispatch_rearm(minutes))
                self._last_duration = float(minutes)
        elif not self._holding and self.soc_kwh >= FLOOR_KWH - 1e-6:
            self._holding = True
            await _apply(self.hass, plan_dispatch_floor_hold(cutoff, 20))
        before = self.soc_kwh
        self.fake.advance(QUARTER_MIN)
        self.q += 1
        self.charged_kwh += max(0.0, self.soc_kwh - before)
        self.powers.append(kw)
        self.modes.append(mode)
        return kw

    async def run(self, modes: list[str]) -> None:
        for mode in modes:
            await self.quarter(mode)


def restart_entry(hass: HomeAssistant, fake: FakeAlphaEss, driver: Driver) -> None:
    """HA restarts: its states are lost and rebuilt, the planner forgets its past.

    The fake keeps its registers, the running dispatch and the SoC, as the real
    inverter does. The driver keeps only what is measured (the SoC) and what is
    read back from the registers.
    """
    for entity_id in VOLATILE:
        hass.states.async_remove(entity_id)
    fake.restart_ha(hass)
    driver._last_power = None
    driver._last_duration = None
    driver._holding = False


def _make(hass: HomeAssistant, state: str, soc_kwh: float = 1.0):
    fake = FakeAlphaEss(hass)
    fake.battery_capacity_kwh = CAP
    fake.soc = soc_kwh / CAP * 100.0
    fake.registers[DISPATCH_CUTOFF_SOC] = 10.0
    return fake, Driver(hass, fake, state)


def _no_persistent_write(fake: FakeAlphaEss) -> None:
    """Only volatile dispatch registers are ever called, each with its payload."""
    assert fake.calls
    for domain, service, data in fake.calls:
        assert data["entity_id"] in VOLATILE, (domain, service, data)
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


@pytest.mark.parametrize("state", STATES)
async def test_ha_restart_mid_charge_resumes_from_the_measured_soc(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state, soc_kwh=0.0)
    # 1.5 kWh to go at 1.25 kWh per quarter (5 kW): restart after the first.
    await driver.run(["outage_imminent"])
    assert 0.0 < driver.soc_kwh < FLOOR_KWH
    soc_before = fake.soc
    writes_before = fake.total_writes
    restart_entry(hass, fake, driver)
    assert fake.soc == soc_before  # the pack keeps its charge
    assert fake.inverter_mode() == "dispatch"  # the dispatch keeps running
    assert hass.states.get(DISPATCH_POWER) is not None  # HA state rebuilt
    await driver.run(["outage_imminent"] * 4)
    # Resumed from the measured SoC: only what was left, nothing twice.
    assert driver.charged_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    assert driver.soc_kwh <= FLOOR_KWH + 1e-3
    assert driver.powers[1] > 0
    # The restart itself rewrote nothing persistent and no arm sequence ran
    # while the dispatch was still on (at most the power change and the renewal).
    assert fake.total_writes >= writes_before
    assert fake.writes(DISPATCH_MODE_SELECT) <= 2  # no second arm sequence
    assert fake.writes(DISPATCH_CUTOFF_SOC) <= 2
    _no_persistent_write(fake)


@pytest.mark.parametrize("state", STATES)
async def test_ha_restart_after_the_charge_finished_charges_nothing(
    hass: HomeAssistant, state: str
) -> None:
    fake, driver = _make(hass, state)
    await driver.run(["elevated_risk"] * 4)
    assert driver.soc_kwh == pytest.approx(FLOOR_KWH, abs=1e-3)
    charged = driver.charged_kwh
    restart_entry(hass, fake, driver)
    await driver.run(["elevated_risk"] * 4)
    assert driver.charged_kwh == pytest.approx(charged, abs=1e-6)
    assert all(kw == 0.0 for kw in driver.powers[4:])
    _no_persistent_write(fake)
