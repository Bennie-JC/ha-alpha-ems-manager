"""EV charge stop time: a hard bound expressed through the EV window mask."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.planner.ev_inputs import (
    EvState,
    charge_stop_time,
    ev_spec_from_state,
    stop_mask,
    stop_shortfall_kwh,
    window_mask,
)

TZ = ZoneInfo("Europe/Amsterdam")
STEP = timedelta(minutes=15)
OPTS = {
    "ev_charge_stop_enabled": True,
    "ev_planning_enabled": True,
    "ev_departure_time": "07:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}
EVENING = datetime(2027, 1, 5, 22, 0, tzinfo=TZ)
DAYTIME = datetime(2027, 1, 5, 12, 0, tzinfo=TZ)


def _t(hour):
    return time(hour)


def _local(now, i):
    first = now.astimezone(UTC)
    return (first + i * STEP).astimezone(TZ)


def _allowed(spec):
    return [spec._charging_allowed(t) for t in range(spec.steps)]


ON = {"ev_charge_stop_enabled": True}


def test_default_is_0230_and_empty_or_junk_is_no_bound():
    assert charge_stop_time(ON).strftime("%H:%M") == "02:30"
    assert charge_stop_time({**ON, "ev_charge_stop_time": "03:15:00"}).hour == 3
    assert charge_stop_time({**ON, "ev_charge_stop_time": ""}) is None
    assert charge_stop_time({**ON, "ev_charge_stop_time": None}) is None
    assert charge_stop_time({**ON, "ev_charge_stop_time": "junk"}) is None
    assert stop_mask(EVENING, {**ON, "ev_charge_stop_time": ""}, 96, STEP) is None


@pytest.mark.parametrize(
    "off", [{}, {"ev_charge_stop_enabled": False}, {"ev_charge_stop_enabled": None}]
)
def test_bound_is_off_unless_enabled_even_with_a_time_set(off):
    opts = {**off, "ev_charge_stop_time": "02:30:00"}
    assert charge_stop_time(opts) is None
    assert stop_mask(EVENING, opts, 96, STEP) is None


def test_evening_plan_allows_only_quarters_before_the_stop():
    r = ev_spec_from_state(OPTS, EvState(True), EVENING)
    allowed = _allowed(r.spec)
    # 22:00-02:30 is 18 quarters; 02:30-07:00 is blocked; departure ends at 07:00.
    assert allowed[:18] == [True] * 18
    assert not any(allowed[18:])
    for i, ok in enumerate(allowed):
        local = _local(EVENING, i)
        if ok:
            assert (
                local.hour < 2
                or (local.hour == 2 and local.minute < 30)
                or (local.hour >= 22)
            )
    assert r.spec.reachable_kwh == pytest.approx(18 * 7.0 * 0.25 * r.spec.efficiency)


def test_daytime_plan_allows_until_stop_and_blocks_stop_to_departure():
    r = ev_spec_from_state(OPTS, EvState(True), DAYTIME)
    allowed = _allowed(r.spec)
    # 12:00 -> 02:30 is 58 quarters allowed; 02:30 -> 07:00 is 18 blocked.
    assert allowed[:58] == [True] * 58
    assert allowed[58:76] == [False] * 18
    assert not any(allowed[76:])


def test_empty_option_gives_the_plan_of_before():
    off = {**OPTS, "ev_charge_stop_time": ""}
    r = ev_spec_from_state(off, EvState(True), EVENING)
    assert r.spec.window_mask is None and r.window_source == "none"
    assert all(_allowed(r.spec)[:36])
    # Departure is 07:00: the spec equals one without any stop logic.
    assert r.spec.reachable_kwh == pytest.approx(36 * 7.0 * 0.25 * r.spec.efficiency)


def test_window_result_is_window_mask_and_stop_mask():
    opts = {**OPTS, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00"}
    now = datetime(2027, 1, 5, 21, 0, tzinfo=TZ)
    r = ev_spec_from_state(opts, EvState(True), now)
    win = window_mask(now, opts, 96, STEP)
    stop = stop_mask(now, opts, 96, STEP, departure_time=None)
    assert win is not None and stop is not None
    assert r.spec.window_mask == tuple(a and b for a, b in zip(win, stop, strict=True))
    allowed = _allowed(r.spec)
    # 21:00-22:00 outside the window; 22:00-02:30 allowed; 02:30-22:00 blocked.
    assert allowed[:4] == [False] * 4
    assert allowed[4:22] == [True] * 18
    assert not any(allowed[22:])
    assert r.window_source == "option"


def test_stop_ends_at_the_window_start_not_the_departure():
    opts = {**OPTS, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00"}
    mask = stop_mask(DAYTIME, opts, 96, STEP, departure_time=None)
    # The block runs from the stop to the window start (22:00), departure unused:
    # 12:00-22:00 is blocked (it follows today's stop, outside the window anyway),
    # 22:00-02:30 is allowed again and 02:30 onwards is blocked.
    assert not any(mask[:40])
    assert all(mask[40:58]) and not any(mask[58:])
    assert stop_mask(DAYTIME, opts, 96, STEP, departure_time=None) == stop_mask(
        DAYTIME, opts, 96, STEP, departure_time=_t(7)
    )


@pytest.mark.parametrize(
    ("start", "quarters"),
    [
        # 2027-03-28: 02:00 -> 03:00 skips 02:30; the first wall time at or after
        # the stop is 03:00, so 22:00-02:00 (16 real quarters) is allowed.
        (datetime(2027, 3, 27, 22, 0, tzinfo=TZ), 16),
        # 2027-10-31: 02:00-03:00 occurs twice; the stop is the first 02:30 and
        # the repeated 02:00-02:30 stays blocked: 4 h 30 m after 22:00.
        (datetime(2027, 10, 30, 22, 0, tzinfo=TZ), 18),
    ],
)
def test_dst_change_nights_use_local_wall_time(start, quarters):
    opts = {**OPTS, "ev_departure_time": "08:00:00"}
    allowed = _allowed(ev_spec_from_state(opts, EvState(True), start).spec)
    assert sum(allowed) == quarters and allowed[:quarters] == [True] * quarters


def test_no_departure_blocks_from_the_stop_to_the_horizon_end():
    opts = {k: v for k, v in OPTS.items() if k != "ev_departure_time"}
    mask = stop_mask(EVENING, opts, 96, STEP, departure_time=None)
    assert mask[:18] == (True,) * 18 and not any(mask[18:])


def test_shortfall_reports_what_the_stop_removes():
    opts = {**OPTS, "ev_required_energy_kwh": 40.0}
    now = datetime(2027, 1, 5, 0, 0, tzinfo=TZ)  # 00:00: only 2 h before the stop
    r = ev_spec_from_state(opts, EvState(True), now)
    short = stop_shortfall_kwh(opts, r.spec, now)
    assert short == pytest.approx(r.spec.required_kwh - r.spec.reachable_kwh, abs=1e-3)
    assert short > 0
    off = {**opts, "ev_charge_stop_time": ""}
    assert stop_shortfall_kwh(off, r.spec, now) is None
    default_off = {k: v for k, v in opts.items() if k != "ev_charge_stop_enabled"}
    assert stop_shortfall_kwh(default_off, r.spec, now) is None
    # A need that fits before the stop costs nothing.
    r2 = ev_spec_from_state(OPTS, EvState(True), EVENING)
    assert stop_shortfall_kwh(OPTS, r2.spec, EVENING) == 0.0


# --- runner call sites (executed spec and shadow joint spec) ---------------


@dataclass(frozen=True)
class _P:
    steps: int = 96
    step_h: float = 0.25
    loads: tuple = ()
    max_import_kw: float | None = None
    discharge_house_only_steps: tuple | None = None


@dataclass(frozen=True)
class _Inp:
    problem: _P
    fallback_problem: object = None


def _runner(monkeypatch, stage, extra=None):
    options = {**OPTS, "ev_control_stage": stage, **(extra or {})}
    monkeypatch.setattr(ems_runner, "ev_options", lambda c_: options)
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: EvState(True))
    coordinator = SimpleNamespace(
        data=None, ev_charge_now=False, hass=None, ev_sessions=[]
    )
    runner = ems_runner.ShadowRunner()
    monkeypatch.setattr(runner, "_learned_ev_kwh", lambda *a: 0.0)
    return runner, coordinator


def test_executed_and_shadow_joint_spec_both_carry_the_stop_bound(monkeypatch):
    runner, coordinator = _runner(monkeypatch, "shadow")
    runner._with_ev(coordinator, EVENING, _Inp(_P()))
    executed = _allowed(runner._ev_spec)
    joint_spec = runner._shadow_joint_spec(coordinator, EVENING, _P())[0]
    joint = _allowed(joint_spec)
    for allowed in (executed, joint):
        assert allowed[:18] == [True] * 18 and not any(allowed[18:])


def test_runner_without_bound_keeps_every_quarter_to_departure(monkeypatch):
    runner, coordinator = _runner(monkeypatch, "shadow", {"ev_charge_stop_time": ""})
    runner._with_ev(coordinator, EVENING, _Inp(_P()))
    assert _allowed(runner._ev_spec)[:36] == [True] * 36
    joint = runner._shadow_joint_spec(coordinator, EVENING, _P())[0]
    assert _allowed(joint)[:36] == [True] * 36


def test_shadow_stop_summary_reports_time_and_shortfall(monkeypatch):
    runner, coordinator = _runner(
        monkeypatch, "shadow", {"ev_required_energy_kwh": 40.0}
    )
    now = datetime(2027, 1, 5, 0, 0, tzinfo=TZ)
    spec = runner._shadow_joint_spec(coordinator, now, _P())[0]
    block = runner._shadow_stop(coordinator, now, spec)
    assert block["stop_time_local"] == "02:30"
    assert block["stop_shortfall_kwh"] > 0
    off, coord2 = _runner(monkeypatch, "shadow", {"ev_charge_stop_time": ""})
    assert off._shadow_stop(coord2, now, spec) == {}


# --- default configuration: plans and battery rows are unchanged ------------


def test_default_config_spec_equals_the_explicitly_unbounded_spec():
    default = {k: v for k, v in OPTS.items() if k != "ev_charge_stop_enabled"}
    off = {**OPTS, "ev_charge_stop_time": ""}
    for now in (EVENING, DAYTIME):
        a = ev_spec_from_state(default, EvState(True), now)
        b = ev_spec_from_state(off, EvState(True), now)
        assert a.spec == b.spec and a.spec.window_mask is None
        assert a.window_source == "none"


def test_default_config_battery_plan_is_unchanged_on_a_night_fixture():
    """Same problem, default options: same battery rows and reserve as unbounded."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    base = ems_bridge.build_problem_inputs(_snap()).inputs.problem
    default = {k: v for k, v in OPTS.items() if k != "ev_charge_stop_enabled"}
    off = {**OPTS, "ev_charge_stop_time": ""}

    def solve(options):
        spec = ev_spec_from_state(
            options, EvState(True), EVENING, steps=base.steps, step_hours=base.step_h
        ).spec
        problem = ems_bridge.shadow_joint_problem(base, spec, (0,), None)
        plan = solve_joint(problem, time_limit_s=10.0)
        return [
            (s.charge_ac_kwh, s.discharge_ac_kwh, getattr(s, "soc_kwh", None))
            for s in plan.steps
        ], plan.intents

    assert solve(default) == solve(off)
