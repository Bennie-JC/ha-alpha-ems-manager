"""EV shadow joint solve: separate problem, memory-only, executed run unchanged."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj

from .test_ems_ev_bridge import OPTS, _entity_states, _ev_coordinator, _run
from .test_ems_shadow_runner import NOW

ON = {**OPTS, "ev_shadow_joint_enabled": True}


def _spy(monkeypatch):
    calls = []
    real = ems_runner.solve_joint

    def spy(problem, *, time_limit_s=None):
        calls.append(problem)
        return real(problem, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint", spy)
    return calls


def _has_ev(problem):
    return any(x.spec.name == "ev" for x in problem.loads)


def _coord(options, state="on"):
    coord, solved = _ev_coordinator(state, options)
    coord.ems_shadow.recognition_ok = True
    return coord, solved


def test_never_ran_and_option_off_leave_none():
    assert ems_runner.ShadowRunner().shadow_joint is None
    coord, _ = _coord(OPTS)
    coord.ems_shadow.shadow_joint = sj.skipped("x")  # stale value is reset
    _run(coord)
    assert coord.ems_shadow.shadow_joint is None


def test_ok_state_is_a_separate_solve_with_ev_energy(monkeypatch):
    calls = _spy(monkeypatch)
    coord, solved = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.status == "ok" and res.reason is None
    assert res.ev_kwh > 0
    for f in (
        "net_cost_eur",
        "boiler_kwh",
        "battery_charge_kwh",
        "battery_discharge_kwh",
        "export_kwh",
    ):
        assert getattr(res, f) is not None
    assert res.need_source == "departure"
    joint = [p for p in calls if _has_ev(p)]
    assert len(joint) == 1  # one separate solve; the PV-only shadow has no EV
    # the executed problem never carried the EV
    assert not any(_has_ev(p) for p in solved)
    coord.hass.services.async_call.assert_not_called()


def test_executed_run_is_identical_with_option_on_and_off():
    off, solved_off = _coord(OPTS)
    on, solved_on = _coord(ON)
    _run(off)
    _run(on)
    assert solved_on == solved_off
    for attr in ("ev_reason", "_ev_spec", "ev_plan", "ev_source"):
        assert getattr(on.ems_shadow, attr) == getattr(off.ems_shadow, attr)
    assert on.ems_shadow.shadow_evidence == off.ems_shadow.shadow_evidence
    assert getattr(on, "ev_charge_now", None) == getattr(off, "ev_charge_now", None)
    assert on.ems_shadow.shadow_joint is not None


def test_guards_skip_with_reason(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON)
    coord.ems_shadow.recognition_ok = False
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.status, res.reason) == ("skipped", "recognition_not_ok")
    assert res.ev_kwh is None and res.net_cost_eur is None
    assert not [p for p in calls if _has_ev(p)]


def test_joint_solve_runs_while_the_extended_dispatch_gate_is_open(monkeypatch):
    calls = _spy(monkeypatch)
    coord, solved = _coord(ON)
    coord.ems_shadow.extended_dispatch_open = True
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.status, res.reason) == ("ok", None)
    assert res.ev_kwh > 0 and res.net_cost_eur is not None
    joint = [p for p in calls if _has_ev(p)]
    assert len(joint) == 1
    # reserve floor, inverter limits and battery stay those of the EV-free base
    executed = solved[-1]
    assert joint[0].battery == executed.battery
    assert joint[0].inverter == executed.inverter
    assert joint[0].max_export_kw == executed.max_export_kw
    assert not any(_has_ev(p) for p in solved)
    coord.hass.services.async_call.assert_not_called()


def test_gate_open_executed_run_is_identical_with_option_on_and_off():
    off, solved_off = _coord(OPTS)
    on, solved_on = _coord(ON)
    for c in (off, on):
        c.ems_shadow.extended_dispatch_open = True
    _run(off)
    _run(on)
    assert solved_on == solved_off
    assert on.ems_shadow.shadow_evidence == off.ems_shadow.shadow_evidence
    assert on.ems_shadow.shadow_joint.status == "ok"
    on.hass.services.async_call.assert_not_called()


def test_solver_exception_fails_the_shadow_only(monkeypatch):
    ref, solved_ref = _coord(OPTS)
    _run(ref)

    def boom(problem, *, time_limit_s=None):
        raise RuntimeError("nope")

    coord, solved = _coord(ON)
    monkeypatch.setattr(ems_runner, "solve_joint", boom)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.status, res.reason) == ("failed", "RuntimeError")
    assert res.ev_kwh is None and res.boiler_kwh is None
    assert solved == solved_ref


def test_no_ev_spec_skips(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON, state="off")
    _run(coord)
    assert coord.ems_shadow.shadow_joint.reason == "no_ev_spec"
    assert not [p for p in calls if _has_ev(p)]


def test_not_connected_names_the_real_ev_reason(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON, state="off")
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.reason, res.ev_reason) == ("no_ev_spec", "not_connected")
    assert not [p for p in calls if _has_ev(p)]


@pytest.mark.parametrize("cause", ["soc_stale", "disabled", "state_unknown"])
def test_ev_reason_passes_the_ev_inputs_reason_on(monkeypatch, cause):
    from custom_components.alpha_ems_manager.ems.planner.ev_inputs import EvInputs

    monkeypatch.setattr(
        ems_runner,
        "ev_spec_from_state",
        lambda *a, **k: EvInputs(spec=None, reason=cause),
    )
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.reason, res.ev_reason) == ("no_ev_spec", cause)


def test_missing_spec_without_reason_leaves_ev_reason_none(monkeypatch):
    from custom_components.alpha_ems_manager.ems.insight.shadow_joint_report import (
        shadow_joint_block,
    )
    from custom_components.alpha_ems_manager.ems.planner.ev_inputs import EvInputs

    monkeypatch.setattr(
        ems_runner,
        "ev_spec_from_state",
        lambda *a, **k: EvInputs(spec=None, reason=None),
    )
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.reason == "no_ev_spec" and res.ev_reason is None
    assert "ev_reason" not in shadow_joint_block(res)


def test_recognition_not_ok_skip_has_no_ev_reason():
    coord, _ = _coord(ON, state="off")
    coord.ems_shadow.recognition_ok = False
    _run(coord)
    assert coord.ems_shadow.shadow_joint.ev_reason is None


def test_ev_plan_and_pv_only_counter_are_separate_attributes():
    coord, _ = _coord(ON)
    _run(coord)
    runner = coord.ems_shadow
    assert runner.shadow_joint is not runner.ev_plan
    assert not isinstance(runner.ev_plan, sj.ShadowJointResult)
    assert not isinstance(runner.shadow_evidence, sj.ShadowJointResult)
    ref, _ = _coord(OPTS)
    _run(ref)
    assert runner.ev_plan == ref.ems_shadow.ev_plan
    assert runner.shadow_evidence == ref.ems_shadow.shadow_evidence


def test_shadow_joint_problem_adds_the_ev_and_keeps_the_base():
    from .test_shadow_evidence import _snap

    base = ems_bridge.build_problem_inputs(_snap()).inputs.problem
    ev = EvCharger(
        steps=base.steps,
        plugged_in=True,
        departure_step=base.steps,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )
    out = ems_bridge.shadow_joint_problem(base, ev, (0,), 5.0)
    assert out.max_import_kw == 5.0
    assert out.loads == (*base.loads, out.loads[-1])
    assert out.loads[-1].spec.name == "ev"
    assert (
        replace(
            out,
            loads=base.loads,
            load_phases=base.load_phases,
            max_import_kw=base.max_import_kw,
            discharge_house_only_steps=base.discharge_house_only_steps,
        )
        == base
    )
    assert ems_bridge.shadow_joint_problem(base, None) == base


def _boiler_coord(options):
    from .test_boiler_shadow_pin import TANK, _opts
    from .test_boiler_shadow_pin import _coord as boiler_coord

    coord = boiler_coord({**_opts(True, False), **options})
    inner = coord.hass.states.get
    coord.hass.states = SimpleNamespace(
        get=lambda eid: (
            SimpleNamespace(state="on", attributes={})
            if eid == OPTS["ev_charger_entity"]
            else inner(eid)
        )
    )
    coord.hass.services = MagicMock()
    coord.hass.async_add_executor_job = _exec
    coord.ems_shadow.recognition_ok = True
    coord.legionella_tracker = SimpleNamespace(last_cycle=None, run_open=False)
    assert TANK
    return coord


async def _exec(fn, *args):
    return fn(*args)


def test_boiler_load_without_legionella_rows_reaches_the_shadow_problem(
    monkeypatch,
):
    calls = _spy(monkeypatch)
    coord = _boiler_coord(ON)
    seen = []
    orig = coord.ems_shadow.loop.step

    def step(now, inputs, *a):
        seen.append(inputs.problem)
        return orig(now, inputs, *a)

    coord.ems_shadow.loop.step = step
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.status == "ok"
    # the ordered solve plus its counterfactual solve (#4430)
    joint = [p for p in calls if _has_ev(p) and p.boiler_before_ev]
    assert len(joint) == 1
    boilers = [x for x in joint[0].loads if x.spec.name != "ev"]
    assert len(boilers) == 1
    assert res.boiler_kwh > 0
    # byte-identical to the boiler the executed problem carries
    assert boilers[0] == seen[0].loads[0]
    # no legionella deadline is planned any more, in either solve
    assert seen[0].loads[0].legionella_by_step is None
    assert boilers[0].legionella_by_step is None


def _plan_with_ev(kw):
    intent = SimpleNamespace(kind="ev", kw=kw)
    other = SimpleNamespace(kind="boiler", kw=[1.0, 1.0])
    return SimpleNamespace(
        intents={"ev": intent, "b": other},
        breakdown=SimpleNamespace(import_eur=1.0, export_eur=-0.5),
        steps=[SimpleNamespace(charge_ac_kwh=0, discharge_ac_kwh=0, export_kwh=0)],
    )


def test_dead_band_counts_steps_below_minimum_only():
    plan = _plan_with_ev([0.0, 2.0, 4.14, 7.0, 1.0])
    assert sj.dead_band(plan, 0.25, 4.14) == (2, pytest.approx(0.75))
    res = sj.from_plan(plan, 0.25, 4.14)
    assert res.dead_band_steps == 2
    assert res.dead_band_kwh == pytest.approx(0.75)
    assert sj.from_plan(plan, 0.25).dead_band_steps is None


def test_shadow_spec_gets_the_minimum_current_power_not_the_executed_one(
    monkeypatch,
):
    calls = _spy(monkeypatch)
    coord, _ = _coord({**ON, "ev_phases": 3})
    _run(coord)
    ev = [x.spec for p in calls if _has_ev(p) for x in p.loads if x.spec.name == "ev"]
    assert ev and ev[0].power_min_kw == pytest.approx(4.14)
    res = coord.ems_shadow.shadow_joint
    assert res.dead_band_steps is not None and res.dead_band_kwh >= 0


# --- learned expectation as the shadow need (#3535) -------------------------


def _sessions(kwh=10.0, days=60):
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.ev.sessions import (
        ChargeSession,
        season_key,
    )

    out = []
    for i in range(1, days + 1):
        start = NOW - timedelta(days=i)
        out.append(
            ChargeSession(
                start=start,
                weekday=start.weekday(),
                start_hour=18,
                kwh=kwh,
                peak_kw=7.0,
                season=season_key(start),
            )
        )
    return out


def _spec_spy(monkeypatch):
    """Record the EvCharger handed to the shadow joint problem."""
    specs = []
    real = ems_runner.shadow_joint_problem

    def spy(base, spec, rows, limit, *rest, **kw):
        specs.append(spec)
        return real(base, spec, rows, limit, *rest, **kw)

    monkeypatch.setattr(ems_runner, "shadow_joint_problem", spy)
    return specs


def _soc_coord(soc_state="10", *, charger="on", changed=None, extra=None):
    opts = {
        **ON,
        "ev_soc_entity": "sensor.soc",
        "ev_battery_kwh": 60.0,
        "ev_min_soc": 0.2,
        "ev_target_soc": 0.8,
        **(extra or {}),
    }
    coord, solved = _coord(opts, state=charger)
    at = NOW if changed is None else changed
    coord.hass.states.get.side_effect = _entity_states(
        {"binary_sensor.stub_charger": (charger, at), "sensor.soc": (soc_state, at)}
    )
    return coord, solved


def _learned_kwh():
    from custom_components.alpha_ems_manager.ems.ev.expectation import (
        session_expectation,
    )

    return session_expectation(_sessions(), NOW.date(), NOW.date()).kwh


def test_departure_min_kwh_is_independent_of_the_learned_value(monkeypatch):
    specs = _spec_spy(monkeypatch)
    mins = []
    for sessions in ([], _sessions(kwh=5.0), _sessions(kwh=200.0)):
        coord, _ = _soc_coord()
        coord.ev_sessions = sessions
        _run(coord)
        spec = specs[-1]
        mins.append(spec.min_kwh)
        assert coord.ems_shadow.shadow_joint.status == "ok"
    assert mins[0] > 0 and mins[0] == mins[1] == mins[2]


def test_learned_value_only_raises_the_soft_target_with_a_departure(monkeypatch):
    specs = _spec_spy(monkeypatch)
    coord, _ = _soc_coord()
    _run(coord)
    base = specs[-1]
    assert coord.ems_shadow.shadow_joint.need_source == "departure"
    coord, _ = _soc_coord()
    coord.ev_sessions = _sessions(kwh=200.0)
    _run(coord)
    raised = specs[-1]
    assert raised.soft_target_kwh > base.soft_target_kwh
    assert raised.min_kwh == base.min_kwh
    assert coord.ems_shadow.shadow_joint.need_source == "learned"
    coord, _ = _soc_coord()
    coord.ev_sessions = _sessions(kwh=0.5)  # below the departure need: no change
    _run(coord)
    low = specs[-1]
    assert low.soft_target_kwh == base.soft_target_kwh
    assert coord.ems_shadow.shadow_joint.need_source == "departure"


def test_without_a_session_the_learned_expectation_is_the_soft_target(monkeypatch):
    specs = _spec_spy(monkeypatch)
    coord, solved = _coord(ON, state="off")
    coord.ev_sessions = _sessions()
    _run(coord)
    spec = specs[-1]
    res = coord.ems_shadow.shadow_joint
    assert res.status == "ok" and res.need_source == "learned"
    assert spec.soft_target_kwh == pytest.approx(_learned_kwh())
    assert spec.min_kwh == 0.0
    assert spec.power_min_kw == pytest.approx(4.14) or spec.power_min_kw > 0
    assert not any(_has_ev(p) for p in solved)


def test_without_a_session_and_without_learning_it_still_skips(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON, state="off")
    coord.ev_sessions = _sessions(days=2)  # too few sessions: expectation is 0
    _run(coord)
    assert coord.ems_shadow.shadow_joint.reason == "no_ev_spec"
    assert coord.ems_shadow.shadow_joint.need_source is None
    assert not [p for p in calls if _has_ev(p)]


def test_stale_soc_is_not_overridden_by_the_expectation(monkeypatch):
    from datetime import UTC, datetime

    calls = _spy(monkeypatch)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    coord, _ = _soc_coord(changed=old)
    coord.ev_sessions = _sessions(kwh=200.0)
    _run(coord)
    assert coord.ems_shadow.ev_reason == "soc_stale"
    assert coord.ems_shadow.shadow_joint.reason == "no_ev_spec"
    assert not [p for p in calls if _has_ev(p)]
    # stale SoC with a manual fallback keeps the departure need, never raised
    coord, _ = _soc_coord(changed=old, extra={"ev_manual_kwh": 12.0})
    coord.ev_sessions = _sessions(kwh=200.0)
    _run(coord)
    assert coord.ems_shadow.shadow_joint.need_source == "departure"


def test_executed_plan_is_identical_with_and_without_learned_data():
    for charger in ("on", "off"):
        plain, solved_plain = _coord(ON, state=charger)
        learned, solved_learned = _coord(ON, state=charger)
        learned.ev_sessions = _sessions(kwh=200.0)
        _run(plain)
        _run(learned)
        assert solved_learned == solved_plain
        for attr in ("ev_reason", "_ev_spec", "ev_plan", "ev_source"):
            assert getattr(learned.ems_shadow, attr) == getattr(plain.ems_shadow, attr)
        learned.hass.services.async_call.assert_not_called()


def test_import_limit_option_reaches_the_solve_and_the_result(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord({**ON, "ev_grid_import_limit_kw": 7.5})
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.import_limit_kw, res.import_limit_source) == (7.5, "option")
    assert [p.max_import_kw for p in calls if _has_ev(p)] == [7.5]


def test_without_the_import_limit_option_the_solve_gets_none(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert (res.import_limit_kw, res.import_limit_source) == (None, "unknown")
    assert [p.max_import_kw for p in calls if _has_ev(p)] == [None]


def test_discovered_connection_limit_is_not_read_by_the_solve():
    import inspect

    from custom_components.alpha_ems_manager.ems.planner import ev_inputs

    assert "connection_limit_kw" not in inspect.getsource(ev_inputs)
    assert "connection_limit_kw" not in inspect.getsource(
        ems_runner.ShadowRunner._async_shadow_joint
    )
    assert "connection_limit_kw" not in inspect.getsource(
        ems_runner.ShadowRunner._shadow_joint_spec
    )


def test_ok_result_prices_joint_and_side_plan_on_one_basis(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    problem = next(p for p in calls if _has_ev(p))
    assert res.joint["quarters"] > 0 and res.side["quarters"] > 0
    for fig in (res.joint, res.side):
        assert fig["cost_eur"] is not None and fig["unknown_reason"] is None
        assert fig["kwh"] > 0
    # the joint EV energy in the figures is the EV energy of the joint result
    assert res.joint["kwh"] == pytest.approx(res.ev_kwh, abs=1e-3)
    assert set(res.assumptions) == {
        "charger_efficiency",
        "wear_eur_per_dc_kwh",
        "stored_energy_value_eur_kwh",
        "reserve_floor_pct",
    }
    assert res.assumptions["wear_eur_per_dc_kwh"] == pytest.approx(
        problem.battery.wear_eur_per_dc_kwh, abs=1e-4
    )


def test_runner_sets_actual_from_the_last_session_and_the_counter(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    _spy(monkeypatch)
    coord, _ = _coord(ON)
    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    old = SimpleNamespace(kwh=1.0, start=start.replace(day=1), charging_min=15.0)
    last = SimpleNamespace(
        kwh=7.0,
        start=start,
        charging_min=30.0,
        run_end=None,
        power_avg_kw=6.5,
        power_p10_kw=4.2,
        power_max_kw=7.4,
        minutes_to_90pct=95.0,
    )
    coord.ev_sessions = [last, old]
    coord.price_history = {start: 0.2, start.replace(minute=15): 0.4}
    _run(coord)
    actual = coord.ems_shadow.shadow_joint.actual
    # no energy role and no fresh power in the fixture: the reason is reported
    assert actual["kwh"] is None
    assert actual["unknown_reason"] in {"no_energy_counter", "power_sensor_stale"}
    # the newest session's power profile reaches the actual block
    assert (
        actual["power_avg_kw"],
        actual["power_p10_kw"],
        actual["power_max_kw"],
        actual["minutes_to_90pct"],
    ) == (6.5, 4.2, 7.4, 95.0)
    coord.hass.services.async_call.assert_not_called()


def test_runner_actual_reports_weighted_cost_basis(monkeypatch):
    from dataclasses import replace
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner

    _spy(monkeypatch)
    real_read = ems_runner.read_ev_state

    def _read(*args, **kwargs):
        return replace(real_read(*args, **kwargs), energy_kwh=6.0, power_health="ok")

    monkeypatch.setattr(ems_runner, "read_ev_state", _read)
    coord, _ = _coord(ON)
    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    session = SimpleNamespace(
        kwh=6.0, start=start, charging_min=30.0, quarter_kwh=(4.0, 2.0)
    )
    coord.ev_sessions = [session]
    coord.price_history = {start: 0.2, start.replace(minute=15): 0.4}
    _run(coord)
    actual = coord.ems_shadow.shadow_joint.actual
    assert actual["cost_basis"] == "weighted"
    assert actual["cost_eur"] == pytest.approx(4.0 * 0.2 + 2.0 * 0.4)
    session.quarter_kwh = None
    _run(coord)
    actual = coord.ems_shadow.shadow_joint.actual
    assert actual["cost_basis"] == "average_fallback"
    assert actual["cost_eur"] == pytest.approx(6.0 * 0.3)


def test_runner_actual_without_session_is_no_session(monkeypatch):
    _spy(monkeypatch)
    coord, _ = _coord(ON)
    coord.ev_sessions = []
    _run(coord)
    actual = coord.ems_shadow.shadow_joint.actual
    assert actual["unknown_reason"] == "no_session"
    for key in ("power_avg_kw", "power_p10_kw", "power_max_kw", "minutes_to_90pct"):
        assert actual[key] is None


def _peak_fixture(load_kwh):
    from types import SimpleNamespace as NS

    plan = NS(
        intents={
            "a": NS(kind="ev", kw=(2.0, 0.0, 1.0)),
            "b": NS(kind="boiler", kw=(9.0, 9.0, 9.0)),
        },
        steps=[NS(charge_ac_kwh=x) for x in (0.5, 1.0, 0.0)],
    )
    return plan, NS(step_h=0.25, load_kwh=load_kwh)


def test_peak_sum_is_max_of_car_battery_house_per_quarter():
    plan, problem = _peak_fixture((0.25, 0.5, 1.0))
    # kW per quarter: 2+2+1=5, 0+4+2=6, 1+0+4=5
    out = sj.peak_sum(plan, problem, None)
    assert out["peak_sum_max_kw"] == pytest.approx(6.0)
    assert out["quarters_above_limit"] is None
    assert out["import_limit_hint"] == "set_ev_grid_import_limit_kw"
    out = sj.peak_sum(plan, problem, 5.0)
    assert out["quarters_above_limit"] == 1
    assert out["import_limit_hint"] is None
    assert sj.peak_sum(plan, problem, 4.0)["quarters_above_limit"] == 3


def test_peak_sum_without_ev_counts_battery_and_house_only():
    plan, problem = _peak_fixture((0.25, 0.5, 1.0))
    plan.intents = {}
    problem.load_kwh = (0.25, 0.25, 1.0)  # battery 2,4,0 + house 1,1,4 = 3,5,4
    assert sj.peak_sum(plan, problem, None)["peak_sum_max_kw"] == pytest.approx(5.0)


def test_runner_reports_peak_sum_and_hint(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    problem = next(p for p in calls if _has_ev(p))
    assert res.import_limit_source == "unknown"
    assert res.import_limit_hint == "set_ev_grid_import_limit_kw"
    assert res.quarters_above_limit is None
    assert res.peak_sum_max_kw >= max(problem.load_kwh) / problem.step_h - 1e-6
    coord, _ = _coord({**ON, "ev_grid_import_limit_kw": 7.5})
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.import_limit_source == "option" and res.import_limit_hint is None
    assert isinstance(res.quarters_above_limit, int)


def test_phase_limit_from_amps_is_amps_times_voltage_for_three_phases():
    assert ems_bridge.phase_limit_from_amps(25) == pytest.approx((5.75,) * 3)
    assert ems_bridge.phase_limit_from_amps("16.0") == pytest.approx((3.68,) * 3)
    for bad in (None, "", 0, -3, True, float("nan"), "abc"):
        assert ems_bridge.phase_limit_from_amps(bad) is None


def test_shadow_joint_problem_carries_the_phase_limit_only_when_given():
    from .test_shadow_evidence import _snap

    base = ems_bridge.build_problem_inputs(_snap()).inputs.problem
    ev = EvCharger(
        steps=base.steps,
        plugged_in=True,
        departure_step=base.steps,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )
    limit = ems_bridge.phase_limit_from_amps(25)
    assert ems_bridge.shadow_joint_problem(base, ev, (0,), None).phase_limit_kw is None
    out = ems_bridge.shadow_joint_problem(base, ev, (0,), None, limit)
    assert out.phase_limit_kw == pytest.approx((5.75, 5.75, 5.75))
    # boiler and airco load_phases stay None (explicit assumption)
    assert all(name == "ev" for name in (out.load_phases or {}))
    assert base.phase_limit_kw is None


def test_runner_passes_the_connection_option_to_the_joint_problem_only(monkeypatch):
    calls = _spy(monkeypatch)
    coord, solved = _coord({**ON, "grid_connection_a_per_phase": 25})
    _run(coord)
    joint = [p for p in calls if _has_ev(p)]
    assert len(joint) == 1
    assert joint[0].phase_limit_kw == pytest.approx((5.75, 5.75, 5.75))
    assert all(p.phase_limit_kw is None for p in calls if not _has_ev(p))
    assert all(p.phase_limit_kw is None for p in solved)
    assert coord.ems_shadow.shadow_joint.status == "ok"
    assert isinstance(coord.ems_shadow.shadow_joint.phase_limit_binding_quarters, int)


def test_unset_connection_option_leaves_plan_and_limit_unchanged(monkeypatch):
    calls = _spy(monkeypatch)
    ref, solved_ref = _coord(ON)
    _run(ref)
    coord, solved = _coord({**ON, "grid_connection_a_per_phase": None})
    _run(coord)
    joint = [p for p in calls if _has_ev(p)]
    assert [p.phase_limit_kw for p in joint] == [None, None]
    assert solved == solved_ref
    assert coord.ems_shadow.shadow_joint == ref.ems_shadow.shadow_joint
    assert coord.ems_shadow.shadow_joint.phase_limit_binding_quarters is None


def test_executed_run_is_identical_with_the_connection_option_set():
    off, solved_off = _coord(ON)
    on, solved_on = _coord({**ON, "grid_connection_a_per_phase": 25})
    _run(off)
    _run(on)
    # The connection limit now caps the executed problem (P-2143): only that
    # field differs, and no write happens.
    assert len(solved_on) == len(solved_off) == 1
    assert solved_on[0].max_import_kw is not None
    assert replace(solved_on[0], max_import_kw=None) == solved_off[0]
    assert on.ems_shadow.shadow_evidence == off.ems_shadow.shadow_evidence
    on.hass.services.async_call.assert_not_called()


def test_a_low_connection_value_caps_the_shadow_ev_plan(monkeypatch):
    calls = _spy(monkeypatch)
    free, _ = _coord(ON)
    _run(free)
    capped, _ = _coord({**ON, "grid_connection_a_per_phase": 8})  # 1.84 kW
    _run(capped)
    problem = [p for p in calls if _has_ev(p)][-1]
    assert problem.phase_limit_kw == pytest.approx((1.84,) * 3)
    res = capped.ems_shadow.shadow_joint
    assert res.status == "ok"
    assert res.ev_kwh <= free.ems_shadow.shadow_joint.ev_kwh + 1e-6
    assert res.phase_limit_binding_quarters >= 1


def _binding_fixture(loads, limits, load_kwh, load_phases=None, base=None):
    from types import SimpleNamespace as NS

    n = len(load_kwh)
    plan = NS(steps=[NS()] * n, loads=loads)
    problem = NS(
        step_h=0.25,
        load_kwh=load_kwh,
        phase_limit_kw=limits,
        load_phases=load_phases,
        phase_base_kw=base,
    )
    return plan, problem


def test_phase_limit_binding_counts_quarters_where_a_phase_row_is_tight():
    # house 1 kW; ev 4.75 binds a 5.75 limit in q0 only; q1 is loose
    plan, problem = _binding_fixture(
        {"ev": (4.75, 2.0, 0.0)}, (5.75,) * 3, (0.25, 0.25, 0.25)
    )
    out = sj.phase_limit_binding(plan, problem)
    assert out == {"phase_limit_binding_quarters": 1}


def test_phase_limit_binding_is_none_without_a_limit_and_ignores_house_only():
    plan, problem = _binding_fixture({"ev": (1.0,)}, None, (0.25,))
    assert sj.phase_limit_binding(plan, problem) == {
        "phase_limit_binding_quarters": None
    }
    # house load alone above the limit, no flexible load drawing: not binding
    plan, problem = _binding_fixture({"ev": (0.0,)}, (1.0,) * 3, (1.0,))
    assert sj.phase_limit_binding(plan, problem) == {"phase_limit_binding_quarters": 0}


def test_phase_limit_binding_splits_a_load_over_its_phases():
    plan, problem = _binding_fixture(
        {"ev": (6.0,)}, (3.0, 3.0, 3.0), (0.0,), load_phases={"ev": (0, 1)}
    )
    assert sj.phase_limit_binding(plan, problem) == {"phase_limit_binding_quarters": 1}


# --- executed plan vs the import limit (``executed_import``) ---------------


def _exec_coord(options, state="on", writes=None):
    """Runner whose executed solve returns a plan with a known import series."""
    from .test_ems_ev_bridge import _coordinator

    solved = []

    def solver(problem, seconds):
        solved.append(problem)
        steps = tuple(
            SimpleNamespace(import_kwh=0.25 * (i % 4), export_kwh=0.0)
            for i in range(problem.steps)
        )
        return SimpleNamespace(steps=steps)

    coord = _coordinator(solver, writes)
    states = MagicMock()
    states.get.return_value = SimpleNamespace(state=state)
    coord.hass.states = states
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.ems_shadow.recognition_ok = True
    return coord, solved


def _series(coord):
    plan = coord.ems_shadow.last_outcome.plan
    return [s.import_kwh / 0.25 for s in plan.steps]  # 0, 1, 2, 3 kW repeating


def test_runner_reports_cap_dropped_when_the_planner_drops_the_cap():
    """Through the real runner and loop: an infeasible capped solve is retried."""
    from custom_components.alpha_ems_manager.ems.optimizer.model import SolveError

    from .test_ems_ev_bridge import _coordinator

    seen = []

    def solver(problem, seconds):
        seen.append(problem.max_import_kw)
        if problem.max_import_kw is not None:
            raise SolveError("capped problem is infeasible")
        steps = tuple(
            SimpleNamespace(import_kwh=0.25, export_kwh=0.0)
            for _ in range(problem.steps)
        )
        return SimpleNamespace(steps=steps)

    coord = _coordinator(solver)
    states = MagicMock()
    states.get.return_value = SimpleNamespace(state="on")
    coord.hass.states = states
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(
        data={}, options={**ON, "ev_grid_import_limit_kw": 2.5}
    )
    coord.ems_shadow.recognition_ok = True
    _run(coord)
    out = coord.ems_shadow.executed_import
    assert seen[0] == 2.5 and seen[-1] is None
    assert (out["cap_applied"], out["cap_dropped"]) == (True, True)
    assert coord.ems_shadow.last_outcome.dropped_devices[-1] == "import_limit"
    coord.hass.services.async_call.assert_not_called()


def _battery_rows(plan):
    return [
        (
            round(st.charge_ac_kwh, 9),
            round(st.discharge_ac_kwh, 9),
            round(st.soc_kwh, 9),
        )
        for st in plan.steps
    ]


@pytest.mark.parametrize("options", [OPTS, ON])
def test_default_config_keeps_the_executed_battery_plan(monkeypatch, options):
    """No limit configured: the wrapper changes nothing (rule 73043559).

    The same round is solved for real with the wrapper and with the stage body
    alone (the behaviour before the cap); the battery rows and the problem the
    solver sees must be identical.
    """
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    from .test_ems_ev_bridge import _coordinator

    def round_plan():
        solved = []

        def solver(problem, seconds):
            solved.append(problem)
            return solve_plan(problem, time_limit_s=seconds)

        coord = _coordinator(solver)
        states = MagicMock()
        states.get.return_value = SimpleNamespace(state="on")
        coord.hass.states = states
        coord.hass.services = MagicMock()
        coord.entry = SimpleNamespace(data={}, options=options)
        coord.ems_shadow.recognition_ok = True
        _run(coord)
        return coord.ems_shadow.last_outcome, solved

    with_wrapper, solved_new = round_plan()
    monkeypatch.setattr(
        ems_runner.ShadowRunner,
        "_with_ev",
        lambda self, c, n, i: self._with_ev_stage(c, n, i),
    )
    before, solved_old = round_plan()
    assert with_wrapper.status == before.status == "ok"
    assert solved_new[0].max_import_kw is None
    assert solved_new == solved_old
    assert _battery_rows(with_wrapper.plan) == _battery_rows(before.plan)
    assert any(c or d for c, d, _soc in _battery_rows(with_wrapper.plan))


def test_runner_reports_cap_applied_without_a_drop():
    coord, _ = _exec_coord({**ON, "ev_grid_import_limit_kw": 2.5})
    _run(coord)
    out = coord.ems_shadow.executed_import
    assert (out["cap_applied"], out["cap_dropped"]) == (True, False)


def test_executed_import_check_cap_flags():
    from types import SimpleNamespace as NS

    plan = NS(steps=[NS(import_kwh=0.25)])
    done = sj.ShadowJointResult(status="ok")
    capped = NS(step_h=0.25, max_import_kw=3.0)
    out = sj.executed_import_check(plan, capped, 3.0, done, None)
    assert (out["cap_applied"], out["cap_dropped"]) == (True, False)
    out = sj.executed_import_check(plan, capped, 3.0, done, None, cap_dropped=True)
    assert (out["cap_applied"], out["cap_dropped"]) == (True, True)
    out = sj.executed_import_check(plan, NS(step_h=0.25), 3.0, done, None)
    assert out["cap_applied"] is False
    assert out["status"] == "ok"


def test_executed_import_check_pure_statuses():
    from types import SimpleNamespace as NS

    plan = NS(steps=[NS(import_kwh=0.25), NS(import_kwh=1.0), NS(import_kwh=0.5)])
    problem = NS(step_h=0.25)  # 1, 4, 2 kW
    ok = sj.skipped("x")
    done = sj.ShadowJointResult(status="ok")
    out = sj.executed_import_check(plan, problem, 3.0, done, None)
    assert out["status"] == "binding" and out["quarters_over"] == 1
    assert out["max_excess_kw"] == pytest.approx(1.0)
    assert out["series"] == [1.0, 4.0, 2.0]
    assert out["series_unit"] == "kW per quarter-step"
    assert out["source"] == "executed_plan"
    assert sj.executed_import_check(plan, problem, 4.0, done, None)["status"] == "ok"
    out = sj.executed_import_check(plan, problem, None, done, None)
    assert out["status"] == "no_limit" and out["quarters_over"] == 0
    out = sj.executed_import_check(plan, problem, 3.0, ok, "option_off")
    assert (out["status"], out["cause"], out["quarters_over"]) == (
        "no_shadow",
        "option_off",
        1,
    )
    assert sj.executed_import_check(plan, problem, 3.0, None, "x")["status"] == (
        "no_shadow"
    )
    out = sj.executed_import_check(plan, problem, 3.0, sj.failed(ValueError()), None)
    assert (out["status"], out["reason"]) == ("infeasible", "ValueError")


def test_runner_executed_import_binding(monkeypatch):
    limit = 2.5
    coord, _ = _exec_coord({**ON, "ev_grid_import_limit_kw": limit})
    _run(coord)
    out = coord.ems_shadow.executed_import
    series = _series(coord)
    over = [v - limit for v in series if v > limit + 1e-6]
    assert over
    assert out["status"] == "binding"
    assert out["quarters_over"] == len(over)
    assert out["max_excess_kw"] == pytest.approx(max(over))
    assert out["limit_kw"] == pytest.approx(limit)
    assert out["series"] == pytest.approx(series)


def test_runner_executed_import_ok_above_the_peak():
    limit = 3.0 + 1.0
    coord, _ = _exec_coord({**ON, "ev_grid_import_limit_kw": limit})
    _run(coord)
    out = coord.ems_shadow.executed_import
    assert out["status"] == "ok"
    assert out["quarters_over"] == 0 and out["max_excess_kw"] == 0


def test_runner_executed_import_no_limit():
    coord, _ = _exec_coord(ON)
    _run(coord)
    assert coord.ems_shadow.executed_import["status"] == "no_limit"


def test_runner_executed_import_causes_without_shadow():
    limit = 3.0 - 0.5
    lim = {"ev_grid_import_limit_kw": limit}
    off, _ = _exec_coord({**OPTS, **lim})
    _run(off)
    out = off.ems_shadow.executed_import
    assert (out["status"], out["cause"]) == ("no_shadow", "option_off")
    assert out["quarters_over"] >= 1 and out["max_excess_kw"] > 0
    rec, _ = _exec_coord({**ON, **lim})
    rec.ems_shadow.recognition_ok = False
    _run(rec)
    out = rec.ems_shadow.executed_import
    assert (out["status"], out["cause"]) == ("no_shadow", "recognition_not_ok")
    nospec, _ = _exec_coord({**ON, **lim}, state="off")
    _run(nospec)
    out = nospec.ems_shadow.executed_import
    assert (out["status"], out["cause"]) == ("no_shadow", "no_ev_spec")


def test_runner_executed_import_infeasible_when_the_shadow_solve_fails(monkeypatch):
    limit = 3.0 - 0.5

    def boom(problem, *, time_limit_s=None):
        raise RuntimeError("infeasible")

    coord, _ = _exec_coord({**ON, "ev_grid_import_limit_kw": limit})
    monkeypatch.setattr(ems_runner, "solve_joint", boom)
    _run(coord)
    assert coord.ems_shadow.executed_import["status"] == "infeasible"


def _capture_step_inputs(coord):
    """Record the ``inputs`` the runner hands to ``loop.step`` (real call)."""
    seen = []
    real = coord.ems_shadow.loop.step

    def step(now, inputs, *rest):
        seen.append(inputs)
        return real(now, inputs, *rest)

    coord.ems_shadow.loop.step = step
    return seen


def _shadow_only_round(monkeypatch, limit, mutate=None):
    """One binding round; returns (runner, step inputs, writes mock, coord)."""
    writes = MagicMock()
    coord, _ = _exec_coord({**ON, "ev_grid_import_limit_kw": limit}, writes=writes)
    seen = _capture_step_inputs(coord)
    real_build = ems_runner.build_problem_inputs

    def with_fallback(snapshot):
        # a real round only has a fallback on the extended horizon; give it one so
        # the neutrality check compares a non-empty object
        res = real_build(snapshot)
        if res.inputs is None:
            return res
        inputs = replace(res.inputs, fallback_problem=replace(res.inputs.problem))
        return replace(res, inputs=inputs)

    monkeypatch.setattr(ems_runner, "build_problem_inputs", with_fallback)
    if mutate is not None:
        monkeypatch.setattr(ems_runner.ShadowRunner, "_note_executed_import", mutate)
    _run(coord)
    return coord, seen, writes


def test_runner_executed_import_is_shadow_only(monkeypatch):
    limit = 3.0 - 0.5
    ref_coord, ref_seen, _ = _shadow_only_round(
        monkeypatch,
        limit,
        lambda self, *a: setattr(self, "executed_import", None),
    )
    monkeypatch.undo()
    coord, seen, writes = _shadow_only_round(monkeypatch, limit)
    assert ref_coord.ems_shadow.executed_import is None
    assert coord.ems_shadow.executed_import["status"] == "binding"
    assert len(seen) == len(ref_seen) == 1
    # dataclass equality of both named objects against the run without the diagnostic
    assert seen[0].problem == ref_seen[0].problem
    assert seen[0].fallback_problem is not None
    assert seen[0].fallback_problem == ref_seen[0].fallback_problem
    assert seen[0].problem.max_import_kw == ref_seen[0].problem.max_import_kw
    # The effective limit now caps the executed problems (P-2143).
    assert seen[0].problem.max_import_kw == limit
    assert seen[0].fallback_problem.max_import_kw == limit
    # no EV was added to the executed problem and nothing was written
    assert not _has_ev(seen[0].problem)
    coord.hass.services.async_call.assert_not_called()
    assert writes.mock_calls == []


def test_shadow_only_test_goes_red_when_the_diagnostic_steers(monkeypatch):
    """Counter-proof: a diagnostic that rewrites the inputs is caught."""
    limit = 3.0 - 0.5
    _, ref_seen, _ = _shadow_only_round(monkeypatch, limit)
    monkeypatch.undo()

    def leaky(self, coordinator, inputs, outcome):
        object.__setattr__(
            inputs, "problem", replace(inputs.problem, max_import_kw=1.0)
        )

    _, seen, _ = _shadow_only_round(monkeypatch, limit, leaky)
    assert seen[0].problem != ref_seen[0].problem


def test_joint_solve_runs_while_awaiting_authorization(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(
        {**ON, "ev_control_stage": "shadow"}, state="awaiting_authorization"
    )
    _run(coord)
    assert coord.ems_shadow.shadow_joint.status != "skipped"
    assert [p for p in calls if _has_ev(p)]


def _counter_session(plan=None):
    from datetime import UTC, datetime

    start = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    session = SimpleNamespace(
        kwh=61.0,
        start=start,
        charging_min=30.0,
        run_end=None,
        quarter_kwh=(40.0, 21.0),
        plan=plan,
    )
    return start, session


def _with_counter(monkeypatch, kwh, health="ok"):
    real_read = ems_runner.read_ev_state

    def _read(*args, **kwargs):
        return replace(real_read(*args, **kwargs), energy_kwh=kwh, power_health=health)

    monkeypatch.setattr(ems_runner, "read_ev_state", _read)


@pytest.mark.parametrize("recognition", [True, False])
def test_skipped_joint_reports_the_measured_counter_charge(monkeypatch, recognition):
    calls = _spy(monkeypatch)
    _with_counter(monkeypatch, 61.5)
    coord, _ = _coord(ON, state="off")
    coord.ems_shadow.recognition_ok = recognition
    start, session = _counter_session()
    coord.ev_sessions = [session]
    coord.price_history = {start: 0.2, start.replace(minute=15): 0.4}
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.status == "skipped"
    assert res.reason == ("no_ev_spec" if recognition else "recognition_not_ok")
    assert res.actual["kwh"] == 61.5
    assert res.actual["cost_eur"] is not None
    assert not [p for p in calls if _has_ev(p)]


def test_skipped_joint_without_counter_names_the_reason(monkeypatch):
    _spy(monkeypatch)
    coord, _ = _coord(ON, state="off")
    _, session = _counter_session()
    coord.ev_sessions = [session]
    _run(coord)
    actual = coord.ems_shadow.shadow_joint.actual
    assert actual["kwh"] is None
    assert actual["unknown_reason"] in {"no_energy_counter", "power_sensor_stale"}


@pytest.mark.parametrize(
    ("recognition", "reason"),
    [(True, "no_ev_spec"), (False, "recognition_not_ok")],
)
def test_skipped_joint_actual_failure_names_the_skip_reason(
    monkeypatch, recognition, reason
):
    _spy(monkeypatch)
    coord, _ = _coord(ON, state="off")
    coord.ems_shadow.recognition_ok = recognition
    monkeypatch.setattr(
        ems_runner.ShadowRunner, "_shadow_actual", staticmethod(lambda c, n: {})
    )
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.reason == reason
    assert res.actual == {"unknown_reason": reason}


def test_executed_import_check_reports_the_deducted_ev_load():
    from types import SimpleNamespace as NS

    plan = NS(steps=[NS(import_kwh=0.25)])
    problem = NS(step_h=0.25, max_import_kw=5.125)
    done = sj.ShadowJointResult(status="ok")
    assert (
        sj.executed_import_check(plan, problem, 15.5, done, None)["ev_load_deducted_kw"]
        == 0.0
    )
    out = sj.executed_import_check(
        plan, problem, 15.5, done, None, ev_load_deducted_kw=10.4
    )
    assert out["ev_load_deducted_kw"] == 10.4
    assert out["cap_applied"] is True


class _EveryQuarter(dict):
    """Price lookup that answers every quarter start with the same pair."""

    def get(self, key, default=None):
        return (0.77, 0.0)


def test_shadow_solve_gets_the_all_in_prices_of_the_price_service(monkeypatch):
    calls = _spy(monkeypatch)
    monkeypatch.setattr(
        ems_runner.ShadowRunner,
        "_quarter_prices",
        staticmethod(lambda coordinator: _EveryQuarter()),
    )
    coord, _ = _coord(ON)
    _run(coord)
    problem = next(p for p in calls if _has_ev(p))
    assert problem.all_in_import_price == (0.77,) * problem.steps


def test_shadow_solve_falls_back_to_the_problem_import_price(monkeypatch):
    calls = _spy(monkeypatch)
    monkeypatch.setattr(
        ems_runner.ShadowRunner, "_quarter_prices", staticmethod(lambda c: {})
    )
    coord, _ = _coord(ON)
    _run(coord)
    problem = next(p for p in calls if _has_ev(p))
    assert problem.all_in_import_price == tuple(problem.import_price)


def test_executed_problem_never_carries_the_exclusivity_field(monkeypatch):
    # The executed path (``_with_ev``) is untouched: the field stays None there.
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON)
    _run(coord)
    others = [p for p in calls if not _has_ev(p)]
    assert all(p.all_in_import_price is None for p in others)


def _negative_price_rows(first, bare, all_in):
    from datetime import timedelta

    return [
        (first + timedelta(minutes=15 * i), bare(i), all_in(i), 0.0) for i in range(400)
    ]


def test_runner_counts_negative_bare_and_all_in_quarters(monkeypatch):
    # Through the real call site: bare -0.05 (positive all-in) on quarters 0-3,
    # all-in negative on quarters 2-5, so the two counters differ.
    first = ems_runner._quarter_floor(NOW)
    _spy(monkeypatch)
    coord, _ = _coord(ON)
    coord.priced_quarters = lambda: _negative_price_rows(
        first,
        lambda i: -0.05 if i < 4 else 0.1,
        lambda i: -0.01 if 2 <= i < 6 else 0.2,
    )
    monkeypatch.setattr(
        ems_runner.ShadowRunner,
        "_quarter_prices",
        staticmethod(lambda c: {r[0]: (r[2], r[3]) for r in coord.priced_quarters()}),
    )
    _run(coord)
    block = coord.ems_shadow.shadow_joint.negative_price
    assert block["negative_bare_quarters"] == 4
    assert block["negative_all_in_quarters"] == 4
    assert block["exception_quarters_used"] >= 0


def test_negative_price_counters_stay_none_without_a_price_service():
    coord, _ = _coord(ON)
    _run(coord)
    block = coord.ems_shadow.shadow_joint.negative_price
    assert block is None or block.get("negative_bare_quarters") is None


def test_runner_reports_the_boiler_ordering_extra_cost_of_two_explicit_solves(
    monkeypatch,
):
    # Through the real call site: the extra cost is the ordered plan's cost minus
    # the same problem solved with the ordering off.
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    calls = _spy(monkeypatch)
    coord = _boiler_coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    joint = [p for p in calls if _has_ev(p)]
    assert res.status == "ok"
    assert len(joint) == 2  # ordered solve plus one counterfactual solve
    ordered, free = joint
    assert ordered.boiler_before_ev is True and free.boiler_before_ev is False
    expected = solve_plan(ordered).objective_eur - solve_plan(free).objective_eur
    assert res.boiler_ordering_extra_eur == pytest.approx(expected, abs=1e-6)
    assert res.boiler_ordering_extra_eur >= -1e-9
    assert isinstance(res.boiler_ordering_relaxed, bool)


def test_a_failing_counterfactual_solve_leaves_the_key_none(monkeypatch):
    real = ems_runner.solve_joint

    def flaky(problem, *, time_limit_s=None):
        if _has_ev(problem) and not problem.boiler_before_ev:
            raise RuntimeError("counterfactual down")
        return real(problem, time_limit_s=time_limit_s)

    monkeypatch.setattr(ems_runner, "solve_joint", flaky)
    coord = _boiler_coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    assert res.status == "ok"
    assert res.boiler_ordering_extra_eur is None


def test_without_a_boiler_there_is_no_ordering_and_no_counterfactual(monkeypatch):
    calls = _spy(monkeypatch)
    coord, _ = _coord(ON)
    _run(coord)
    res = coord.ems_shadow.shadow_joint
    joint = [p for p in calls if _has_ev(p)]
    assert len(joint) == 1 and joint[0].boiler_before_ev is False
    assert res.boiler_ordering_extra_eur is None
    assert res.boiler_ordering_relaxed is None


def test_default_02_30_stop_and_the_ordering_hold_through_the_runner(monkeypatch):
    # The default stop (``ev_charge_stop_enabled`` on, time unset = 02:30 NL):
    # no EV quarter at or after 02:30 and the boiler stays before the first EV
    # quarter, through the real shadow call site.
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    from .test_ems_shadow_runner import TZ

    calls = _spy(monkeypatch)
    coord = _boiler_coord({**ON, "ev_charge_stop_enabled": True})
    _run(coord)
    assert coord.ems_shadow.shadow_joint.stop_time_local == "02:30"
    ordered = next(p for p in calls if _has_ev(p) and p.boiler_before_ev)
    first = ems_runner._quarter_floor(NOW)
    stop = datetime(2027, 1, 6, 2, 30, tzinfo=TZ)
    stop_step = int((stop - first) / timedelta(minutes=15))
    plan = solve_plan(ordered)
    ev = plan.loads["ev"]
    boiler = next(v for k, v in plan.loads.items() if k != "ev")
    ev_steps = [t for t, v in enumerate(ev) if v > 1e-6]
    assert ev_steps and all(t < stop_step for t in ev_steps)
    heating = [t for t, v in enumerate(boiler) if v > 1e-6]
    if plan.raw is not None and not plan.raw.ordering_relaxed:
        assert all(t < ev_steps[0] for t in heating)


def test_default_flag_leaves_the_solve_and_the_executed_problem_unchanged(
    monkeypatch,
):
    # Default (flag off): the joint solve equals a solve with the ordering code
    # switched off, and the executed problem never carries the flag.
    import numpy as np

    from custom_components.alpha_ems_manager.ems.optimizer import model

    from .test_ems_bridge_boiler import _night

    problem, _ = _night(ordered=False)
    assert problem.boiler_before_ev is False
    default = model.build_and_solve(problem)
    monkeypatch.setattr(model, "ordering_active", lambda p: False)
    reference = model.build_and_solve(problem)
    monkeypatch.undo()
    assert default.objective == pytest.approx(reference.objective)
    assert default.ordering_relaxed is False
    for field in ("charge_ac_kwh", "discharge_ac_kwh", "import_kwh", "soc_kwh"):
        assert np.allclose(getattr(default, field), getattr(reference, field))
    # the same night with the flag on does change the plan (mutation check)
    ordered, _ = _night(ordered=True)
    assert model.build_and_solve(ordered).objective > default.objective

    seen = []
    coord = _boiler_coord(ON)
    orig = coord.ems_shadow.loop.step

    def step(now, inputs, *a):
        seen.append(inputs.problem)
        return orig(now, inputs, *a)

    coord.ems_shadow.loop.step = step
    _run(coord)
    assert seen and all(p.boiler_before_ev is False for p in seen)
