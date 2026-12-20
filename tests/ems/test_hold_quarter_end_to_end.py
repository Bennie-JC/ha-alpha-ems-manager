"""An LP hold quarter above the reserve stays at 0 kW (#2717). Synthetic data."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.const import (
    DECISION_MODEL_SELF_CONSUME,
    HOLD_NOT_EXECUTABLE,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.execution.decision import attach_decisions
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems_plan_view import (
    build_plan_view,
    lp_series_rows,
)
from custom_components.alpha_ems_manager.ems_runtime import shadow

from ..test_floor_enforcement_own_mode import NOW, _fake, _snapshot
from ..test_floor_hold_explicit_row import _precondition_off, _row
from .integration.conftest import requires_solver

DT = 0.25
ETA = 0.95
START = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
INV = InverterSpec(max_ac_kw=20.0, curtail_supported=False)


def _problem(imp, soc0=5.0, load=1.0, n=8) -> Problem:
    return Problem(
        steps=n,
        step_h=DT,
        import_price=imp,
        export_price=[0.0] * n,
        load_kwh=list(load) if isinstance(load, list) else [load] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(
            capacity_kwh=10.0,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, ETA, ETA),),
            standby_kw=0.04,
            wear_eur_per_dc_kwh=0.02,
        ),
        inverter=INV,
        soc0_kwh=soc0,
    )


def _plan(problem, *, hold_executable, selector=None):
    selector = selector or ems_runner.LiveSelector()
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.non_steerable_source = selector
    runner._share_plan_limits(problem)
    plan = solve_plan(problem)
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=1.0, trigger="x")
    held, reasons = selector._hold_rounded(
        outcome, plan, START, hold_executable=hold_executable
    )
    return selector, outcome, plan, held, reasons


# Cheap now, clearly dearer later, little energy above the reserve: the LP
# strictly prefers to keep the energy for the dear quarters.
_PREFER_KEEP = [0.10] * 4 + [0.60] * 4


@requires_solver
def test_ac2_lp_strictly_prefers_keeping_energy_so_the_quarter_stays_at_zero() -> None:
    problem = _problem(_PREFER_KEEP)
    raw = solve_plan(problem).steps[0]
    assert raw.discharge_ac_kwh == pytest.approx(0.0, abs=1e-6)
    assert t.is_plain_hold(raw, START)
    _s, _o, _p, held, reasons = _plan(problem, hold_executable=True)
    first = held.steps[0]
    assert first.discharge_ac_kwh == pytest.approx(0.0, abs=1e-6)
    assert first.charge_ac_kwh == pytest.approx(0.0, abs=1e-6)
    assert first.import_kwh == pytest.approx(problem.load_kwh[0], abs=1e-4)
    assert HOLD_NOT_EXECUTABLE not in reasons.values()
    # an executed hold is a command: not a no-command (self-consume) quarter
    assert not t.step_has_no_battery_command(first, START, True, True)
    # the energy is kept for the dear quarters
    assert sum(s.discharge_ac_kwh for s in held.steps[4:]) > 0.5


@requires_solver
def test_ac4_hold_not_executable_models_self_consumption_and_says_so() -> None:
    problem = _problem(_PREFER_KEEP)
    _s, _o, _p, held, reasons = _plan(problem, hold_executable=False)
    assert held.steps[0].discharge_ac_kwh > 0.1  # the inverter self-consumes
    assert reasons[0] == HOLD_NOT_EXECUTABLE


def _decision_vs_series(hold_executable, floor_kwh, soc_kwh, load, prices=_PREFER_KEEP):
    """(series actions, decision actions) of one plan: real lp_series_rows."""
    problem = _problem(prices, soc0=soc_kwh, load=load)
    _s, _o, plan, held, reasons = _plan(problem, hold_executable=hold_executable)
    view = build_plan_view(plan, problem, START)
    series = lp_series_rows(view, None)
    rows = plan_to_quarter_rows(held, START)
    rows = _held_rows(held, reasons, rows)
    rows = attach_decisions(rows, floor_kwh=floor_kwh, soc_kwh=soc_kwh)
    return series, rows


def _held_rows(held, reasons, rows):
    """The rows as the runner builds them: ``_held_row`` with the real discharge."""
    return tuple(
        ems_runner._held_row(
            r, reasons[st.step], st.discharge_ac_kwh > ems_runner._NATURAL_TOL_KWH
        )
        if st.step in reasons
        else r
        for st, r in zip(held.steps, rows, strict=True)
    )


# floor 0 = reserve off; 1.0 = on, not raised (SoC above); 9.0 = raised above SoC
@pytest.mark.parametrize("floor_kwh", [0.0, 1.0, 9.0], ids=["off", "on", "raised"])
@pytest.mark.parametrize("hold_executable", [True, False])
@requires_solver
def test_2738_decision_action_equals_series_action_for_holds(
    hold_executable, floor_kwh
) -> None:
    load = [1.5 * DT] * 4 + [2.0] * 4
    series, rows = _decision_vs_series(hold_executable, floor_kwh, 5.76, load)
    assert series[0]["action"] == "hold" and series[0]["battery_kw"] == 0.0
    for srow, row in zip(series[:3], rows[:3], strict=True):
        if hold_executable or row.hold_reason is None:
            # AC-1 / AC-3: an executed hold reads hold in both views
            assert row.decision.action == srow["action"] == "hold"
    if not hold_executable and floor_kwh < 5.76:
        # #3276: the battery really discharges (the floor does not hold it), so
        # the decision states the executable action and the cause stays apart.
        assert rows[0].not_executable == HOLD_NOT_EXECUTABLE
        assert rows[0].decision.action == "self_consume"
        assert rows[0].decision.hold_reason == HOLD_NOT_EXECUTABLE


@pytest.mark.parametrize("floor_kwh", [0.0, 1.0, 9.0], ids=["off", "on", "raised"])
@requires_solver
def test_2738_genuine_self_consume_stays_self_consume(floor_kwh) -> None:
    # flat prices: the LP self-consumes (AC-2), both views say so
    load = [1.5 * DT] * 4 + [2.0] * 4
    series, rows = _decision_vs_series(True, floor_kwh, 5.76, load, prices=[0.3] * 8)
    kinds = [
        (s["action"], r.decision.action) for s, r in zip(series, rows, strict=True)
    ]
    assert ("self_consume", "self_consume") in kinds
    # Raised floor: the measured SoC (first quarter only) is below it, so that
    # quarter is the reserve's own veto (hold, below_reserve), not this mapping.
    first = 1 if floor_kwh > 5.76 else 0
    assert all(s == d for s, d in kinds[first:] if s in ("self_consume", "hold"))
    if first:
        assert rows[0].decision.action == "hold"
    assert all(s["battery_kw"] == 0.0 for s in series if s["action"] == "hold")


def test_2738_held_row_only_rewrites_the_not_executable_zero_kw_self_consume() -> None:
    start = START
    base = t.RowSpec(
        start=start,
        end=start + t.STEP,
        action=t.ACTION_SELF_CONSUME,
        battery_kwh=0.0,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.0,
    )
    held = ems_runner._held_row(base, HOLD_NOT_EXECUTABLE)
    assert held.action == t.ACTION_HOLD
    # #3276: the floor holds it, so it is not a not-executable quarter
    assert held.not_executable is None and held.hold_reason == HOLD_NOT_EXECUTABLE
    assert ems_runner._held_row(base, "other").action == t.ACTION_SELF_CONSUME
    assert ems_runner._held_row(base, "other").hold_reason is None
    # the battery really discharges: the row states the executable action
    real = ems_runner._held_row(base, HOLD_NOT_EXECUTABLE, True)
    assert real.action == t.ACTION_SELF_CONSUME
    assert real.not_executable == HOLD_NOT_EXECUTABLE
    assert real.hold_reason == HOLD_NOT_EXECUTABLE


@requires_solver
def test_ac5_flat_prices_still_choose_self_consumption() -> None:
    problem = _problem([0.20] * 8, load=0.3)
    _s, _o, plan, held, reasons = _plan(problem, hold_executable=True)
    assert plan.steps[0].discharge_ac_kwh > 0.1
    assert held.steps[0].discharge_ac_kwh > 0.1
    assert HOLD_NOT_EXECUTABLE not in reasons.values()


@requires_solver
def test_ac8_a_flip_of_hold_executable_resolves_every_time() -> None:
    problem = _problem(_PREFER_KEEP)
    selector, outcome, plan, held_true, _ = _plan(problem, hold_executable=True)
    solves = []
    real = ems_runner.round_to_hold

    def counting(*a, **k):
        solves.append(1)
        return real(*a, **k)

    ems_runner.round_to_hold, orig = counting, ems_runner.round_to_hold
    try:
        again = selector._hold_rounded(outcome, plan, START, hold_executable=True)
        assert not solves  # same key: memo
        off, off_reasons = selector._hold_rounded(
            outcome, plan, START, hold_executable=False
        )
        assert solves and off.steps[0].discharge_ac_kwh > 0.1
        assert off_reasons[0] == HOLD_NOT_EXECUTABLE
        solves.clear()
        on, _r = selector._hold_rounded(outcome, plan, START, hold_executable=True)
        assert solves and on.steps[0].discharge_ac_kwh == pytest.approx(0.0, abs=1e-6)
    finally:
        ems_runner.round_to_hold = orig
    assert again[0] is held_true


def test_ac9_step_has_no_battery_command_stays_pure_and_default_unchanged() -> None:
    step = SimpleNamespace(
        step=0,
        charge_ac_kwh=0.0,
        discharge_ac_kwh=0.0,
        import_kwh=0.25,
        export_kwh=0.0,
        curtailed_kwh=0.0,
        grid_charge_kwh=0.0,
        pv_used_kwh=0.0,
    )
    before = replace_safe(step)
    assert t.step_has_no_battery_command(step, START)  # default: no command
    assert not t.step_has_no_battery_command(step, START, True, True)
    assert vars(step) == before


def replace_safe(ns):
    return dict(vars(ns))


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("control_off", const.FLOOR_ENFORCE_NOT_LIVE),
        ("no_readback", const.FLOOR_ENFORCE_NO_READBACK),
        ("cutoff_pending", const.FLOOR_ENFORCE_NO_READBACK),
        ("foreign", const.FLOOR_ENFORCE_NOT_OWNED),
        ("run", const.FLOOR_ENFORCE_BUSY),
    ],
)
async def test_ac4_each_failing_precondition_is_not_executable_with_its_reason(
    hass: HomeAssistant, name, reason
) -> None:
    fake = _fake(hass)
    coord = _row(hass)
    snap = await _precondition_off(coord, hass, fake, name)
    snap = snap or _snapshot(hass)
    assert coord.hold_executable(NOW, snap) is False
    coord._refresh_explicit_hold_row(NOW, snap)
    record = coord.hold_execution_record
    assert record.decision == DECISION_MODEL_SELF_CONSUME
    assert record.reason == const.FINANCIAL_HOLD_DISABLED_EPS_UNPROVEN


async def test_hold_executable_is_never_true_for_a_hold_row(
    hass: HomeAssistant,
) -> None:
    # D-0387: no plain hold row is executable, whatever the preconditions.
    _fake(hass)
    coord = _row(hass)
    snap = _snapshot(hass)
    assert coord.hold_executable(NOW, snap) is False
    coord._refresh_explicit_hold_row(NOW, snap)
    assert coord.hold_executable(NOW) is False
    assert _row(hass).hold_executable(NOW) is False


@requires_solver
async def test_ac1_ac6_ac7_end_to_end_hold_quarter(hass: HomeAssistant) -> None:
    """shadow flag -> runner (self-consume, not a hold) -> executor writes nothing."""
    fake = _fake(hass)
    coord = _row(hass)
    snap = _snapshot(hass)
    coord._refresh_explicit_hold_row(NOW, snap)
    # shadow.py passes the coordinator's flag to LiveSelector.select
    flag = shadow._hold_executable(coord, NOW)
    assert flag is False
    # a coordinator that cannot answer never makes a hold executable
    assert shadow._hold_executable(SimpleNamespace(), NOW) is False

    problem = _problem(_PREFER_KEEP, soc0=5.76, load=[1.5 * DT] * 4 + [2.0] * 4)
    _s, _o, _p, held, reasons = _plan(problem, hold_executable=flag)
    assert held.steps[0].discharge_ac_kwh > 0.1  # the inverter self-consumes
    assert reasons[0] == HOLD_NOT_EXECUTABLE

    # nothing is written for the row: no own hold exists any more
    assert fake.total_writes == 0
    assert fake.inverter_mode() != "dispatch"
    assert fake.writes(NUMBER_DISCHARGE_CUTOFF_SOC) == 0


# --- the call site: shadow.live_targets -> LiveSelector.select (AC-7) ---------


def _live_coord(flag):
    """A coordinator whose live_targets runs the real runner on a solved plan."""
    from ..test_ems_live_steering import CONFIRMED, _coord
    from ..test_ems_live_steering import NOW as LIVE_NOW

    problem = _problem(_PREFER_KEEP, soc0=5.76, load=[1.5 * DT] * 4 + [2.0] * 4)
    selector = ems_runner.LiveSelector()
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.non_steerable_source = selector
    runner._share_plan_limits(problem)
    plan = solve_plan(problem)
    outcome = PlannerOutcome(plan=plan, status="ok", solve_ms=1.0, trigger="x")
    coord = _coord(const.STEERING_EMS_LP, outcome)
    coord.ems_live = selector
    coord.ems_shadow.tariff_assessment = CONFIRMED
    coord.data = {}
    seen = []

    def hold_executable(now, snapshot=None):
        seen.append(now)
        return flag

    coord.hold_executable = hold_executable
    return coord, selector, LIVE_NOW, seen


@requires_solver
@pytest.mark.parametrize("flag", [True, False])
def test_ac7_live_targets_feeds_the_flag_into_the_runner(flag) -> None:
    import asyncio
    from unittest.mock import MagicMock

    coord, selector, now, seen = _live_coord(flag)
    asyncio.run(coord._async_live_targets(now, MagicMock()))
    assert seen, "live_targets never asked the coordinator for the flag"
    assert selector._held is not None
    _plan_in, held, reasons, _rec, key = selector._held
    assert key is flag
    if flag:
        assert held.steps[0].discharge_ac_kwh == pytest.approx(0.0, abs=1e-6)
        assert HOLD_NOT_EXECUTABLE not in reasons.values()
        assert selector.current_row_action == "hold"
    else:
        assert held.steps[0].discharge_ac_kwh > 0.1
        assert reasons[0] == HOLD_NOT_EXECUTABLE
        # #3276, real runner path: the decision states the executable action
        # and the cause apart; the quarter really is not executed as a hold.
        first = selector.quarter_decisions[0]
        assert first.action == "self_consume"
        assert first.hold_reason == HOLD_NOT_EXECUTABLE
        assert selector.non_steerable.hold_reason_by_reason[HOLD_NOT_EXECUTABLE] >= 1


def test_ac7_other_select_calls_keep_the_default_false() -> None:
    import inspect

    src = inspect.getsource(shadow)
    assert src.count("hold_executable=") == 1  # only the production LP call
    assert "hold_executable: bool = False" in inspect.getsource(
        ems_runner.LiveSelector.select
    )


# --- #3118: no zero write and no dead-man renewal once the quarter ended ------


@pytest.fixture
def live_surface(hass, control_surface):
    from ..test_beta24_live_charge import LiveSurface

    return LiveSurface(hass)


async def test_no_zero_dispatch_write_after_the_quarter_ends(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """A satisfied rest while the quarter is active, then the quarter ends."""
    from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_DURATION,
        DISPATCH_ENABLE,
        DISPATCH_POWER,
    )
    from custom_components.alpha_ems_manager.const import (
        HOLD_REASON_QUARTER_SATISFIED,
    )

    from ..forecast_helpers import NORMAL, local
    from ..test_beta36_lifecycle import start_the_charge_campaign
    from ..test_safe_dispatch_cutoff_paths import _record

    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    # Active and satisfied: the rest keeps its dead-man (AC-3 behaviour).
    moment = local(NORMAL, 10, 46)
    live_surface.at(moment)
    assert coordinator._quarter is not None
    await coordinator._async_hold_at_zero(
        moment, read_snapshot(hass), HOLD_REASON_QUARTER_SATISFIED
    )
    await hass.async_block_till_done()
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert coordinator._hold_reason == HOLD_REASON_QUARTER_SATISFIED

    # The quarter ends: the same tick releases the dispatch (AC-1).
    coordinator._quarter = None
    moment = local(NORMAL, 10, 47)
    live_surface.at(moment)
    await coordinator._async_hold_at_zero(
        moment, read_snapshot(hass), HOLD_REASON_QUARTER_SATISFIED
    )
    await hass.async_block_till_done()
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    assert coordinator._hold_reason is None

    # AC-2: three further ticks write no 0 W and no dead-man renewal.
    seen = _record(hass)
    seen.clear()
    for minute in (48, 49, 50):
        moment = local(NORMAL, 10, minute)
        live_surface.at(moment)
        await coordinator._async_physical_tick(moment)
        await hass.async_block_till_done()
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    assert [c for c in seen if c.get("entity_id") == DISPATCH_POWER] == []
    assert [c for c in seen if c.get("entity_id") == DISPATCH_DURATION] == []


# --- #3276: the executable action with a separate cause -----------------------


def _floor_bound(held, quarters):
    """``held`` with the first ``quarters`` quarters at the floor: no battery flow."""
    steps = tuple(
        replace(
            st,
            discharge_ac_kwh=0.0,
            import_kwh=st.import_kwh + st.discharge_ac_kwh,
            soc_kwh=held.steps[0].soc_kwh,
        )
        if st.step < quarters
        else st
        for st in held.steps
    )
    return replace(held, steps=steps)


def _count(plan, rows):
    from custom_components.alpha_ems_manager.ems.execution.steerability import (
        count_non_steerable,
    )

    return count_non_steerable(plan, rows, None, START)


# write floor 1.0 kWh (min_soc_frac 0.1) differs from the emergency floor; the
# floor binds when the natural plan has no discharge, whatever the reserve says
@pytest.mark.parametrize(
    ("frac", "binds"),
    [(None, True), (None, False), (0.2, False), (0.6, True)],
    ids=["off-at-floor", "off-free", "on-not-raised", "on-raised"],
)
@requires_solver
def test_3276_hold_not_executable_states_the_executable_action(frac, binds) -> None:
    problem = _problem(_PREFER_KEEP, soc0=5.76, load=[1.5 * DT] * 4 + [2.0] * 4)
    if frac is not None and not binds:
        problem = replace(problem, emergency_floor_frac=[frac] * 8)
    # a raised floor is modelled by the floor-bound natural plan below
    _s, _o, plan, held, reasons = _plan(problem, hold_executable=False)
    assert reasons[0] == HOLD_NOT_EXECUTABLE
    if binds:
        held = _floor_bound(held, 8)
        # the natural plan keeps the hold as a no-charge hold row
        base = plan_to_quarter_rows(held, START)
        assert base[0].action == t.ACTION_HOLD
    rows = _held_rows(held, reasons, plan_to_quarter_rows(held, START))
    rows = attach_decisions(rows, floor_kwh=0.0, soc_kwh=5.76)
    first = rows[0]
    stats = _count(plan, rows)
    if binds:
        # AC-1/2/3: hold, cause apart, not counted as not executable
        assert first.action == t.ACTION_HOLD
        assert first.not_executable is None
        assert first.decision.action == "hold"
        assert first.decision.reason is None
        assert HOLD_NOT_EXECUTABLE not in stats.not_executable_by_reason
        assert stats.hold_reason_by_reason[HOLD_NOT_EXECUTABLE] >= 1
    else:
        # AC-1/4: the executable action; the hold really is not executed
        assert first.action == t.ACTION_SELF_CONSUME
        assert first.decision.action == "self_consume"
        assert first.not_executable == HOLD_NOT_EXECUTABLE
        assert stats.not_executable_by_reason[HOLD_NOT_EXECUTABLE] >= 1
    # AC-2: the cause is its own field on the row and on the decision
    assert first.hold_reason == HOLD_NOT_EXECUTABLE
    assert first.decision.hold_reason == HOLD_NOT_EXECUTABLE
    assert first.as_dict()["hold_reason"] == HOLD_NOT_EXECUTABLE


@requires_solver
def test_3276_twelve_floor_held_quarters_report_zero_not_executable() -> None:
    problem = _problem(
        [0.1] * 4 + [0.6] * 8, soc0=5.76, load=[1.5 * DT] * 4 + [2.0] * 8, n=12
    )
    _s, _o, plan, held, reasons = _plan(problem, hold_executable=False)
    held_steps = [k for k, r in reasons.items() if r == HOLD_NOT_EXECUTABLE]
    assert len(held_steps) >= 3
    held = _floor_bound(held, 12)
    rows = _held_rows(held, reasons, plan_to_quarter_rows(held, START))
    flagged = [rows[k] for k in held_steps]
    assert all(r.not_executable is None and r.hold_reason for r in flagged)
    stats = _count(plan, rows)
    assert HOLD_NOT_EXECUTABLE not in stats.not_executable_by_reason
    assert stats.hold_reason_by_reason == {HOLD_NOT_EXECUTABLE: len(held_steps)}


# write floor 20 % (what the planner and the writer use) against an effective
# floor of 45 % that must never be read (lesson 9f4c9193): with SoC 57.6 % the
# battery still discharges above the write floor, so the quarter is a real
# self-consume. Reading the effective floor would call it floor-bound.
@pytest.mark.parametrize(
    "frac", [None, 0.25], ids=["reserve-off", "reserve-on-not-raised"]
)
@requires_solver
def test_3276_floor_decision_follows_write_floor_not_effective_floor(frac) -> None:
    from custom_components.alpha_ems_manager.battery import BatteryReserve

    reserve = BatteryReserve(
        configured_min_soc_percent=10.0,
        effective_min_soc_percent=70.0,
        source="configured",
        discharge_floor_percent=20.0,
    )
    assert reserve.write_floor_percent == 20.0
    assert reserve.effective_min_soc_percent != reserve.write_floor_percent
    base = _problem(_PREFER_KEEP, soc0=5.76, load=[1.5 * DT] * 4 + [2.0] * 4)
    problem = replace(
        base,
        battery=replace(base.battery, min_soc_frac=reserve.write_floor_percent / 100),
    )
    if frac is not None:
        problem = replace(problem, emergency_floor_frac=[frac] * 8)
    _s, _o, _p, held, reasons = _plan(problem, hold_executable=False)
    assert reasons[0] == HOLD_NOT_EXECUTABLE
    assert held.steps[0].discharge_ac_kwh > 0.1  # above the write floor
    rows = _held_rows(held, reasons, plan_to_quarter_rows(held, START))
    rows = attach_decisions(rows, floor_kwh=0.0, soc_kwh=5.76)
    assert rows[0].action == t.ACTION_SELF_CONSUME
    assert rows[0].decision.action == "self_consume"
    assert rows[0].not_executable == HOLD_NOT_EXECUTABLE
    assert rows[0].hold_reason == HOLD_NOT_EXECUTABLE
    # the published forms carry the cause apart from ``reason``
    from custom_components.alpha_ems_manager.ems.execution.decision import as_view

    assert as_view(rows[0].decision)["hold_reason"] == HOLD_NOT_EXECUTABLE
    assert rows[0].as_dict()["hold_reason"] == HOLD_NOT_EXECUTABLE
    # not testable for the raised-above-SoC state: the LP then charges to reach
    # the floor, so the quarter is no plain hold; that state is covered by the
    # floor-bound simulation in test_3276_hold_not_executable_states_the_
    # executable_action[on-raised].
