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
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    device_cutoff_percent,
)
from custom_components.alpha_ems_manager.dashboard import build_dashboard
from custom_components.alpha_ems_manager.ems.emergency_reserve.enforcement_status import (  # noqa: E501
    BLOCK_COMMAND_FAILED,
    BLOCK_READBACK_MISMATCH,
    ENFORCEMENT_FAILED,
    MAX_ATTEMPTS,
    REASON_WORDS,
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
from custom_components.alpha_ems_manager.ems.planner.fallback import FallbackReason
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from . import upgrade_fixtures as uf
from .fakes import FakeAlphaEss
from .test_dashboard_generator_entities import FULL, _requested_keys
from .test_emergency_reserve_sensors import _decision, _sensor
from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)
from .test_floor_yoyo_regression import (
    CAP,
    FLOOR_KWH,
    QN,
    TOL,
    _campaign,
    _planner_inputs,
)
from .test_lp_recovery_charge import STATES, _prepare_state, _prepare_state_quiet
from .test_reserve_enforcement_notice import _failing, _issue, _tick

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


@pytest.mark.parametrize("level", list(RiskLevel), ids=lambda lvl: lvl.name.lower())
@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_each_level_is_enforced_and_read_back(
    hass: HomeAssistant, reserve, floor, level
) -> None:
    fake = _fake(hass)
    asked = LEVEL_FLOORS[level]
    # A level that asks for a floor raises the reserve; the higher floor wins.
    if asked is not None:
        reserve = _reserve(10, max(asked, reserve.discharge_floor_percent or 0))
    expected = device_cutoff_percent(reserve.write_floor_percent)
    assert expected >= floor
    coord = _coordinator(hass, reserve)
    assert await coord._async_enforce_floor_hold(NOW, _snapshot(hass)) == (
        const.FLOOR_ENFORCE_WRITTEN
    )
    _held(fake, expected)
    _assert_write_budget(fake)


# --- Rev 8 scenarios, each with its own test -----------------------------------


@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_restart_enforces_the_floor_again_without_a_manual_step(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    # HA restarts while the inverter's dispatch runs out: the in-memory hold is
    # gone and the inverter is back in its native mode.
    fake.expire()
    fake.restart_ha(hass)
    assert fake.inverter_mode() == "self_consumption"
    restarted = _coordinator(hass, reserve)
    later = NOW + timedelta(minutes=5)
    result = await restarted._async_enforce_floor_hold(later, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    _held(fake, floor)
    assert restarted.reserve_enforcement == ReserveEnforcementStatus()
    _assert_write_budget(fake)


@pytest.mark.parametrize("reason", [FallbackReason.LP_TIMEOUT, FallbackReason.LP_ERROR])
@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_fallback_still_holds_the_floor(
    hass: HomeAssistant, reserve, floor, reason
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    coord.ems_live = SimpleNamespace(own_mode_active=True, reason=str(reason))
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    _held(fake, floor)
    _assert_write_budget(fake)


@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_missing_plan_still_holds_the_floor(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    # The real selector with no plan at all: own mode with reason lp_missing.
    selector = ems_runner.LiveSelector()
    out = selector.select(const.STEERING_EMS_LP, None, NOW)
    assert out == () and selector.own_mode_active
    assert selector.reason == str(FallbackReason.LP_MISSING)
    coord.ems_live = selector
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    _held(fake, floor)
    _assert_write_budget(fake)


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


@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_reserve_reached_the_battery_stays_on_the_floor(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    fake.house_load_kw = 1.0
    fake.battery_capacity_kwh = CAP
    fake.cutoff_enforced = True
    fake.soc = floor + 1.0
    coord = _coordinator(hass, reserve)
    for quarter in range(12):
        now = NOW + timedelta(minutes=15 * quarter)
        snapshot = _snapshot(hass)
        await coord._async_renew_floor_hold(now, snapshot)
        if coord._floor_hold is None:
            await coord._async_enforce_floor_hold(now, snapshot)
        # beta.77.1: the dead-man is 180 s and the hold is renewed on every 60 s
        # tick, so the quarter is walked minute by minute with a renewal each.
        fake.advance(1)
        assert fake.soc >= floor - 1e-9
        for minute in range(1, 15):
            tick = now + timedelta(minutes=minute)
            await coord._async_renew_floor_hold(tick, _snapshot(hass))
            assert fake.inverter_mode() == "dispatch", "the hold lapsed"
            fake.advance(1)
            assert fake.soc >= floor - 1e-9
    # Power 0 under the hold: the battery idles at its level and never goes
    # under the cutoff the inverter reads back.
    assert fake.soc == pytest.approx(floor + 1.0)
    _held(fake, floor)
    assert coord.reserve_enforcement == ReserveEnforcementStatus()
    _assert_write_budget(fake)


@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_real_outage_holds_the_protection_floor_and_grid_back_restores(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    protection = device_cutoff_percent(reserve.configured_min_soc_percent)
    outage = SimpleNamespace(reserve=_reserve(10, None))
    coord.data = {"battery_plan": outage}
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _snapshot(hass))
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(protection)
    assert fake.inverter_mode() == "dispatch"
    coord.data = {"battery_plan": SimpleNamespace(reserve=reserve)}
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=2), _snapshot(hass))
    _held(fake, floor)
    _assert_write_budget(fake)


@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_communication_failure_is_retried_then_reported_and_recovers(
    hass: HomeAssistant, reserve, floor
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, reserve)
    real = _failing(coord, hass)
    for attempt in range(MAX_ATTEMPTS):
        assert await _tick(coord, hass, attempt * 30) == const.FLOOR_ENFORCE_FAILED
    # Nothing reached the inverter, and the failure is named, not hidden.
    assert fake.total_writes == 0
    status = coord.reserve_enforcement
    assert (status.state, status.block_reason) == (
        ENFORCEMENT_FAILED,
        BLOCK_COMMAND_FAILED,
    )
    assert _issue(hass) is not None
    # The link comes back: the floor is enforced by itself and the notice clears.
    coord._async_send_locked = real
    assert await _tick(coord, hass, 300) == const.FLOOR_ENFORCE_WRITTEN
    _held(fake, floor)
    assert coord.reserve_enforcement == ReserveEnforcementStatus()
    assert _issue(hass) is None
    _assert_write_budget(fake)


# --- A failed enforcement shows the block reason and the repair ----------------


@pytest.mark.parametrize("failure", ["command", "readback"])
@pytest.mark.parametrize(("reserve", "floor"), RESERVE_STATES)
async def test_failed_enforcement_shows_block_reason_and_repair_everywhere(
    hass: HomeAssistant, reserve, floor, failure
) -> None:
    _fake(hass)
    coord = _coordinator(hass, reserve)
    if failure == "command":
        _failing(coord, hass)
        reason = BLOCK_COMMAND_FAILED
    else:

        def wrong() -> None:
            hass.states.async_set(
                DISPATCH_CUTOFF_SOC,
                "77",
                hass.states.get(DISPATCH_CUTOFF_SOC).attributes,
            )

        _failing(coord, hass, apply=True, tweak=wrong)
        reason = BLOCK_READBACK_MISMATCH
    for attempt in range(MAX_ATTEMPTS):
        await _tick(coord, hass, attempt * 30)
    status = coord.reserve_enforcement
    assert (status.state, status.block_reason) == (ENFORCEMENT_FAILED, reason)
    # Repair issue: raised once, under the agreed id.
    issue = _issue(hass)
    assert issue is not None
    assert (
        issue.issue_id
        == const.RESERVE_ENFORCEMENT_ISSUE_ID
        == ("reserve_enforcement_failed")
    )
    assert issue.severity == ir.IssueSeverity.WARNING
    # The repair issue carries the block reason in words.
    assert issue.translation_placeholders == {
        "reason": REASON_WORDS.get(reason, "an unknown fault")
    }
    # The reason sensor no longer carries loose enforcement attributes (#3014);
    # it and the dashboard card show the one reserve guard instead.
    attributes = _sensor(
        const.SENSOR_EMERGENCY_RESERVE_REASON, _decision(), status
    ).extra_state_attributes
    assert "enforcement_status" not in attributes
    assert "enforcement_block_reason" not in attributes
    ids = {k: f"sensor.x_{k}" for k in _requested_keys(FULL)}
    config = build_dashboard(FULL, lambda key: ids.get(key))
    cards = [c for v in config["views"] for s in v["sections"] for c in s["cards"]]
    card = next(c for c in cards if c.get("title") == "Emergency reserve status")
    entity = ids[const.SENSOR_EMERGENCY_RESERVE_REASON]
    assert f"state_attr('{entity}', 'reserve_guard')" in card["content"]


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
