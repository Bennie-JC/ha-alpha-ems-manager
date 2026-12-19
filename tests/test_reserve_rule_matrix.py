"""Validation matrix for the one reserve rule and its autonomous enforcement.

Synthetic values only. Every case runs against the fake AlphaESS of
``tests/fakes`` (registers, read-back, expiry and the SoC model); nothing here
proves real hardware behaviour. The three emergency-reserve states are always
exercised: off, on and not raised, on and raised (the higher floor wins).

The own-mode floor hold is the enforcement mechanism (F-202): it writes only the
volatile dispatch registers, so no persistent inverter setting is ever written.
The planner side (recovery purchase, above-floor optimisation) is solved with
the real LP and run through the real ``LiveSelector`` for its decisions.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.enforcement_status import (  # noqa: E501
    ReserveEnforcementStatus,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import RiskLevel
from custom_components.alpha_ems_manager.ems.insight.recovery_label import (
    classify_recovery,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.model import (
    RECOVERY_WINDOW_STEPS_NORMAL,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from . import upgrade_fixtures as uf
from .fakes import FakeAlphaEss
from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    NOW,
    _reserve,
)
from .test_floor_yoyo_regression import (
    FLOOR_KWH,
    QN,
    TOL,
    _campaign,
    _planner_inputs,
)
from .test_lp_recovery_charge import STATES, _prepare_state, _prepare_state_quiet
from .test_reserve_enforcement_notice import _issue

# The reserve states at the inverter: (reserve, rounded cutoff the hold writes).
# The manual minimum is 10 %; raised, the reserve floor of 30 % wins.
RESERVE_STATES = [
    pytest.param(_reserve(10, None), 11, id="off"),
    pytest.param(_reserve(10, None), 11, id="on-not-raised"),
    pytest.param(_reserve(10, 30), 31, id="on-raised"),
]

# The five risk levels and the floor each asks for (percent; ``None`` = none).
LEVEL_FLOORS = {
    RiskLevel.NORMAL: None,
    RiskLevel.WINTER: 20,
    RiskLevel.ELEVATED: 30,
    RiskLevel.STORM: 40,
    RiskLevel.ANNOUNCED: 60,
}


def _assert_write_budget(fake: FakeAlphaEss) -> None:
    """F-202: only the volatile dispatch registers are written, never a flash one."""
    written = {entity for entity, _ in fake.write_log}
    assert written <= _DISPATCH_ENTITIES
    assert not any(e.endswith("max_feed_to_grid") for e in written)


def _held(fake: FakeAlphaEss, floor: int) -> None:
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
    assert registers[DISPATCH_POWER] == 0.0
    assert fake.inverter_mode() == "dispatch"


# --- Enforcement: the enforced floor, read back, in every state and level -------


# --- Rev 8 scenarios, each with its own test -----------------------------------


# --- Planner side: below the floor and above the floor -------------------------

# Window quarters in price order; everything else is dearer and flat, so the
# cheapest quarters of the bounded window are unambiguous.
CHEAP = {0: 0.10, 7: 0.12, 12: 0.14, 20: 0.16}
DEAR = 0.40


def _prices(cheap: dict[int, float] | None = None) -> list[float]:
    prices = [DEAR] * QN
    for quarter, price in (CHEAP if cheap is None else cheap).items():
        prices[quarter] = price
    return prices


def _solve(state: str, soc0: float, prices: list[float]):
    inputs = _planner_inputs(soc0)
    inputs = replace(inputs, problem=replace(inputs.problem, import_price=prices))
    out = _prepare_state(state, inputs)
    sol = build_and_solve(out.problem)
    assert sol.status == "Optimal"
    return out.problem, sol


def _outcome(sol) -> PlannerOutcome:
    steps = tuple(
        StepPlan(
            step=i,
            import_kwh=float(sol.import_kwh[i]),
            export_kwh=float(sol.export_kwh[i]),
            charge_ac_kwh=float(sol.charge_ac_kwh[i]),
            discharge_ac_kwh=float(sol.discharge_ac_kwh[i]),
            pv_used_kwh=float(sol.pv_used_kwh[i]),
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=float(sol.soc_kwh[i]),
            stored_energy_value_eur_kwh=0.0,
        )
        for i in range(len(sol.soc_kwh))
    )
    plan = PlanResult(
        status="optimal",
        objective_eur=float(sol.objective),
        breakdown=None,
        steps=steps,
        end_soc_kwh=float(sol.end_soc_kwh),
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    return PlannerOutcome(plan=plan, status="ok", solve_ms=5.0, trigger="x")


@pytest.mark.parametrize("state", STATES)
def test_below_the_floor_recovers_without_trading_in_the_cheapest_quarters(
    state,
) -> None:
    floor = FLOOR_KWH[state]
    soc0 = max(0.2, floor - 3.0)
    prices = _prices()
    problem, sol = _solve(state, soc0, prices)
    campaign = _campaign(sol, soc0, floor)
    assert campaign
    # Inside the bounded window, and in the cheapest quarters of it.
    window = range(RECOVERY_WINDOW_STEPS_NORMAL)
    assert set(campaign) <= set(window)
    ranked = sorted(window, key=lambda q: prices[q])
    assert set(campaign) <= set(ranked[: len(campaign) + 1])
    reached = int(np.argmax(np.asarray(sol.soc_kwh) >= floor - TOL))
    # No trade: nothing is exported, and nothing is discharged until the floor.
    assert float(np.asarray(sol.export_kwh).sum()) <= TOL
    assert float(np.asarray(sol.discharge_ac_kwh)[: reached + 1].sum()) <= TOL
    # Every charge of the campaign is labelled as the recovery purchase (the
    # plan-derived label), and the current quarter's decision carries the reason.
    ctx = ems_runner._recovery_context(problem)
    assert ctx is not None
    labels = classify_recovery(_outcome(sol).plan, ctx)
    assert all(labels[q] is not None for q in campaign)
    assert campaign[0] == 0
    selector = ems_runner.LiveSelector()
    selector.select(
        const.STEERING_EMS_LP,
        _outcome(sol),
        NOW,
        reserve_floor_kwh=floor,
        measured_soc_kwh=soc0,
        previous={},
        revision=lambda *_: 1,
    )
    first = selector.quarter_decisions[0]
    assert first.action == "charge"
    assert first.reason == const.ECONOMIC_REASON_RESERVE_RECOVERY


@pytest.mark.parametrize("state", STATES)
def test_above_the_floor_the_economic_plan_is_the_plan_without_a_reserve(
    state,
) -> None:
    # Start well above every floor, with a price swing and a PV surplus covering
    # most of the load: the floor never binds, so the reserve rule must not
    # change one number.
    soc0 = 9.0

    def solve(which: str):
        inputs = _planner_inputs(soc0)
        prices = [0.15 if (i // 8) % 2 else 0.45 for i in range(QN)]
        problem = replace(
            inputs.problem,
            import_price=prices,
            load_kwh=[0.25] * QN,
            pv_kwh=[0.17] * QN,
            export_price=[-0.05] * QN,
        )
        out = _prepare_state_quiet(which, replace(inputs, problem=problem))
        return out.problem, build_and_solve(out.problem)

    problem, sol = solve(state)
    _, base = solve("off")
    assert problem.recovery_grid_charge_kwh == 0.0
    assert float(np.asarray(sol.soc_kwh).min()) >= FLOOR_KWH[state] - TOL
    # The plan actually trades (the comparison is not vacuous).
    assert float(np.asarray(base.charge_ac_kwh).sum()) > 0.0 or (
        float(np.asarray(base.discharge_ac_kwh).sum()) > 0.0
    )
    for name in ("import_kwh", "export_kwh", "charge_ac_kwh", "discharge_ac_kwh"):
        np.testing.assert_allclose(
            getattr(sol, name), getattr(base, name), atol=1e-6, err_msg=name
        )
    assert sol.objective == pytest.approx(base.objective, abs=1e-6)
    assert sol.recovery_slack_kwh == 0.0


@pytest.mark.parametrize("state", STATES)
def test_extreme_price_keeps_the_recovery_bounded_and_trades_nothing(state) -> None:
    floor = FLOOR_KWH[state]
    soc0 = max(0.2, floor - 3.0)
    _, sol = _solve(state, soc0, [25.0] * QN)
    campaign = _campaign(sol, soc0, floor)
    charge = np.asarray(sol.charge_ac_kwh)
    # Whatever the price, the shortfall is bought, and the purchase before the
    # floor is reached overshoots it by less than one charge step (the last step
    # of the campaign is a whole quarter of charge power).
    bought = float(charge[campaign].sum())
    step = float(charge.max())
    assert floor - soc0 - TOL <= bought <= floor - soc0 + step
    assert campaign[-1] < RECOVERY_WINDOW_STEPS_NORMAL
    assert float(np.asarray(sol.export_kwh).sum()) <= TOL
    reached = int(np.argmax(np.asarray(sol.soc_kwh) >= floor - TOL))
    assert float(np.asarray(sol.discharge_ac_kwh)[: reached + 1].sum()) <= TOL


# --- Fake inverter: reserve reached, outage, grid back, communication ----------


# --- A failed enforcement shows the block reason and the repair ----------------


# --- Upgrade from beta.63 and beta.64 stored entries ---------------------------

_UPGRADE_OPTIONS = {
    "off": {},
    "on-not-raised": {
        const.CONF_EMERGENCY_RESERVE_ENABLED: True,
        const.CONF_EMERGENCY_TARGET_NORMAL: 0.15,
    },
    "on-raised": {
        const.CONF_EMERGENCY_RESERVE_ENABLED: True,
        const.CONF_EMERGENCY_TARGET_NORMAL: 0.4,
    },
}


async def _restart(hass: HomeAssistant, entry) -> None:
    """Set the entry up, or unload and set it up again (an HA restart)."""
    if entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


@pytest.fixture
def _before_price_burst_end(freezer) -> None:
    """Run in the morning: with no price source the notice only fires after 15:00."""
    freezer.move_to("2026-08-19 07:00:00+00:00")


@pytest.mark.usefixtures("_before_price_burst_end")
@pytest.mark.parametrize("state", sorted(_UPGRADE_OPTIONS))
@pytest.mark.parametrize("builder", [uf.beta63_entry, uf.beta64_entry])
async def test_upgrade_keeps_the_reserve_options_and_raises_no_enforcement_issue(
    hass: HomeAssistant, builder, state, config_data, source_entities
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, config_data)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **_UPGRADE_OPTIONS[state]}
    )
    await _restart(hass, entry)
    for key, value in _UPGRADE_OPTIONS[state].items():
        assert entry.options[key] == value
    assert entry.minor_version == const.CONFIG_ENTRY_MINOR_VERSION
    assert entry.runtime_data.reserve_enforcement == ReserveEnforcementStatus()
    assert _issue(hass) is None
    # A second restart changes nothing (idempotent upgrade).
    options = dict(entry.options)
    await _restart(hass, entry)
    assert dict(entry.options) == options
    assert entry.runtime_data.reserve_enforcement == ReserveEnforcementStatus()
    assert _issue(hass) is None
