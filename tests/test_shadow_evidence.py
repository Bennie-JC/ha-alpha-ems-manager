"""Shadow evidence for the mode-1 flag: a second LP solve, a counter, no actuator."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager import shadow_evidence as se
from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_ACTIVE,
    CONTROL_MODE_SHADOW,
    CONTROL_MODE_TRIAL,
    SHADOW_EVIDENCE_MIN_REFRESHES,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.storage import LearningStore
from tests.test_dispatch_surface import _gate_snapshot, _recognised
from tests.test_ems_bridge import _snap

N = SHADOW_EVIDENCE_MIN_REFRESHES


def _step(i, charge=0.0, grid=0.0, soc=5.0, discharge=0.0, curtailed=0.0):
    return SimpleNamespace(
        step=i,
        charge_ac_kwh=charge,
        grid_charge_kwh=grid,
        discharge_ac_kwh=discharge,
        curtailed_kwh=curtailed,
        soc_kwh=soc,
    )


def _plan(*steps, simultaneous=()):
    return SimpleNamespace(steps=steps, simultaneous_steps=simultaneous)


def _judge(plan, floor=2.0, max_charge_kw=5.0):
    return se.judge_shadow_plan(
        plan, max_charge_kw=max_charge_kw, floor_kwh_value=floor
    )


# --- judging one shadow plan -------------------------------------------------


def test_in_limit_pv_only_row_is_evidence():
    assert _judge(_plan(_step(0, charge=0.5, soc=3.0))) == se.VERDICT_IN_LIMITS


def test_plan_without_pv_only_rows_is_neutral():
    plan = _plan(_step(0), _step(1, charge=0.5, grid=0.5))  # grid charge: not ours
    assert _judge(plan) == se.VERDICT_NO_ROWS


@pytest.mark.parametrize(
    "bad",
    [
        _step(0, charge=0.01, soc=3.0),  # 0.04 kW: below the minimum command
        _step(0, charge=2.0, soc=3.0),  # 8 kW: above the battery charge limit
        _step(0, charge=0.5, soc=1.0),  # SoC below the floor
        _step(0, charge=0.5, soc=3.0, curtailed=0.1),  # PV switch would be off
        _step(0, charge=0.5, soc=3.0, discharge=0.2),  # not a clean charge
    ],
)
def test_any_out_of_limit_row_makes_the_plan_out_of_limits(bad):
    plan = _plan(_step(5, charge=0.5, soc=3.0), bad)
    assert _judge(plan) == se.VERDICT_OUT_OF_LIMITS


def test_simultaneous_step_is_out_of_limits():
    plan = _plan(_step(0, charge=0.5, soc=3.0), simultaneous=(0,))
    assert _judge(plan) == se.VERDICT_OUT_OF_LIMITS


def test_unreadable_floor_is_no_evidence_even_with_a_clean_row():
    plan = _plan(_step(0, charge=0.5, soc=3.0))
    assert _judge(plan, floor=None) == se.VERDICT_FLOOR_UNREADABLE


def test_floor_kwh_unknown_inputs():
    assert se.floor_kwh(None, 10.0) is None
    assert se.floor_kwh(30.0, 0.0) is None
    assert se.floor_kwh(30.0, 10.0) == pytest.approx(3.0)


# --- the counter -------------------------------------------------------------


def test_counter_is_true_only_at_the_minimum():
    ev = se.ShadowEvidence()
    for k in range(1, N + 1):
        ev.observe(se.VERDICT_IN_LIMITS)
        assert ev.ok is (k >= N)
    ev.observe(se.VERDICT_IN_LIMITS)
    assert ev.refreshes == N  # saturates


@pytest.mark.parametrize(
    "verdict",
    [se.VERDICT_OUT_OF_LIMITS, se.VERDICT_NOT_RECOGNISED, se.VERDICT_FLOOR_UNREADABLE],
)
def test_out_of_limit_failed_recognition_or_unreadable_floor_reset(verdict):
    ev = se.ShadowEvidence()
    for _ in range(N):
        ev.observe(se.VERDICT_IN_LIMITS)
    assert ev.ok
    ev.observe(verdict)
    assert (ev.refreshes, ev.ok) == (0, False)


def test_a_refresh_without_rows_neither_rises_nor_resets():
    ev = se.ShadowEvidence()
    ev.observe(se.VERDICT_IN_LIMITS)
    ev.observe(se.VERDICT_NO_ROWS)
    assert ev.refreshes == 1


@pytest.mark.parametrize("value", [None, -1, N + 1, True, "2", 1.5])
def test_restore_reads_unusable_values_as_zero(value):
    ev = se.ShadowEvidence()
    ev.restore(value)
    assert ev.refreshes == 0
    ev.restore(2)
    assert ev.refreshes == 2


def test_as_dict_shows_counter_and_flag():
    ev = se.ShadowEvidence()
    ev.observe(se.VERDICT_IN_LIMITS)
    assert ev.as_dict() == {
        "refreshes": 1,
        "required": N,
        "shadow_evidence_ok": False,
        "last_verdict": se.VERDICT_IN_LIMITS,
    }


def test_minimum_is_not_an_owner_value():
    from custom_components.alpha_ems_manager import const

    assert not [
        n for n in dir(const) if n.startswith("CONF_") and "SHADOW_EVIDENCE" in n
    ]
    assert N >= 2


# --- the two problems --------------------------------------------------------


def test_live_problem_keeps_pv_only_charge_off_and_shadow_forces_it_on():
    live = b.build_problem_inputs(_snap()).inputs.problem
    assert live.pv_only_charge is None  # AC-1, flag closed
    shadow = b.shadow_pv_only_problem(live)
    assert shadow.pv_only_charge == (True,) * live.steps
    assert live.pv_only_charge is None  # the live problem is untouched
    assert replace(shadow, pv_only_charge=None) == live  # nothing else differs
    assert solve_plan(shadow).status == "Optimal"


# --- the runner: second solve, never executed --------------------------------


class _Hass:
    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


def _coord(floor_pct):
    return SimpleNamespace(
        hass=_Hass(), shadow_evidence_floor_percent=lambda: floor_pct
    )


def _runner(recognised=True, open_=False):
    r = ems_runner.ShadowRunner()
    r.recognition_ok = recognised
    r.extended_dispatch_open = open_
    return r


def _run(runner, coordinator, problem):
    asyncio.run(runner._async_shadow_pv_only(coordinator, problem))


def test_runner_solves_the_forced_problem_and_counts_only_the_counter():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    solved = []
    real_solve = ems_runner.solve_joint

    def spy(p, *, time_limit_s=None):
        solved.append(p)
        return real_solve(p, time_limit_s=time_limit_s)

    runner = _runner()
    before = dict(vars(runner))
    with patch.object(ems_runner, "solve_joint", spy):
        _run(runner, _coord(floor_pct=0.0), problem)
    assert [p.pv_only_charge for p in solved] == [(True,) * problem.steps]
    assert problem.pv_only_charge is None
    after = dict(vars(runner))
    # Only the counter changed: no plan view, outcome or actuator state.
    changed = {k for k in after if after[k] is not before[k] and after[k] != before[k]}
    assert changed <= {"shadow_evidence"}
    assert runner.shadow_evidence.last_verdict is not None


def test_runner_skips_the_solve_without_recognition():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    runner = _runner(recognised=False)
    runner.shadow_evidence.refreshes = 2
    with patch.object(ems_runner, "solve_joint", side_effect=AssertionError):
        _run(runner, _coord(0.0), problem)
    assert runner.shadow_evidence.last_verdict is None
    assert runner.shadow_evidence.refreshes == 2


def test_runner_notes_a_skipped_solve_with_the_flag_open_and_keeps_refreshes():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    runner = _runner(open_=True)
    runner.shadow_evidence.refreshes = 2
    runner.shadow_evidence.last_verdict = "not_recognised"
    with patch.object(ems_runner, "solve_joint", side_effect=AssertionError):
        _run(runner, _coord(0.0), problem)
    assert runner.shadow_evidence.last_verdict == "skipped_gate_open"
    assert runner.shadow_evidence.refreshes == 2
    assert not runner.shadow_evidence.ok


def test_runner_unreadable_cutoff_gives_no_evidence():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    runner = _runner()
    runner.shadow_evidence.refreshes = N - 1
    _run(runner, _coord(floor_pct=None), problem)
    assert runner.shadow_evidence.refreshes == 0
    assert not runner.shadow_evidence.ok


def test_runner_failed_solve_leaves_the_counter_alone():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    runner = _runner()
    runner.shadow_evidence.refreshes = 1
    with patch.object(ems_runner, "solve_joint", side_effect=RuntimeError("x")):
        _run(runner, _coord(0.0), problem)
    assert runner.shadow_evidence.refreshes == 1


def test_shadow_solve_reaches_no_actuator_or_service():
    import ast
    import textwrap

    tree = ast.parse(
        textwrap.dedent(
            inspect.getsource(ems_runner.ShadowRunner._async_shadow_pv_only)
        )
    )
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    assert not {c for c in called if "write" in c or c == "async_call"}
    assert called >= {"shadow_pv_only_problem", "judge_shadow_plan", "observe"}
    # Failed recognition resets through the runner's entry, before any solve.
    assert "VERDICT_NOT_RECOGNISED" in inspect.getsource(
        ems_runner.ShadowRunner.async_run
    )


# --- floor: write floor combined with the read-back cutoff -------------------

# (reserve state, policy floor, real rounded write floor): policy and real differ.
RESERVE_STATES = [
    ("off", 15.0, 12),
    ("on_not_raised", 15.0, 12),
    ("on_raised", 15.0, 35),
]


@pytest.mark.parametrize(("state", "policy", "real"), RESERVE_STATES)
@pytest.mark.parametrize(("cutoff", "expected_cut"), [(10.0, 10.0), (20.2, 21.0)])
def test_floor_is_the_real_write_floor_combined_with_the_cutoff(
    state, policy, real, cutoff, expected_cut
):
    reserve = SimpleNamespace(
        effective_min_soc_percent=policy, rounded_write_floor_percent=real
    )
    me = SimpleNamespace(
        hass=None, data={"battery_plan": SimpleNamespace(reserve=reserve)}
    )
    fn = coord_mod.AlphaEmsCoordinator.shadow_evidence_floor_percent
    with patch.object(coord_mod, "read_discharge_cutoff_percent", return_value=cutoff):
        got = fn.__wrapped__(me) if hasattr(fn, "__wrapped__") else fn(me)
    assert got == max(float(real), expected_cut)
    assert got != policy or real == policy


@pytest.mark.parametrize(("state", "policy", "real"), RESERVE_STATES)
def test_unreadable_cutoff_or_missing_plan_means_no_floor(state, policy, real):
    reserve = SimpleNamespace(
        effective_min_soc_percent=policy, rounded_write_floor_percent=real
    )
    fn = coord_mod.AlphaEmsCoordinator.shadow_evidence_floor_percent
    with patch.object(coord_mod, "read_discharge_cutoff_percent", return_value=None):
        me = SimpleNamespace(
            hass=None, data={"battery_plan": SimpleNamespace(reserve=reserve)}
        )
        assert fn(me) is None
    with patch.object(coord_mod, "read_discharge_cutoff_percent", return_value=10.0):
        assert fn(SimpleNamespace(hass=None, data={})) is None


# --- the flag: true only at the minimum, with recognition --------------------


def _gate(refreshes, mode=None):
    runner = ems_runner.ShadowRunner()
    runner.shadow_evidence.refreshes = refreshes
    me = SimpleNamespace(hass=None, ems_shadow=runner, control_mode=mode)
    with (
        patch.object(coord_mod, "read_recognition_inputs", return_value=None),
        patch.object(coord_mod, "recognise", return_value=_recognised(True)),
    ):
        return coord_mod.AlphaEmsCoordinator._mode1_gate(me, _gate_snapshot())


def test_shadow_evidence_ok_is_true_only_at_the_minimum():
    for k in range(N):
        gate = _gate(k)
        assert (gate.open, gate.reason) == (False, "shadow_evidence_missing")
    assert _gate(N).open is True


def test_active_mode_opens_the_flag_without_shadow_evidence():
    gate = _gate(0, CONTROL_MODE_ACTIVE)
    assert (gate.open, gate.reason) == (True, "open")


@pytest.mark.parametrize("mode", [CONTROL_MODE_SHADOW, CONTROL_MODE_TRIAL, None])
def test_non_active_modes_still_need_shadow_evidence(mode):
    gate = _gate(0, mode)
    assert (gate.open, gate.reason) == (False, "shadow_evidence_missing")
    assert _gate(N, mode).open is True


def test_active_mode_reports_agree_and_the_pv_switch_follows():
    runner = ems_runner.ShadowRunner()
    me = SimpleNamespace(
        hass=None,
        ems_shadow=runner,
        control_mode=CONTROL_MODE_ACTIVE,
        _last_pv_command=None,
    )
    me._mode1_gate = lambda snap: coord_mod.AlphaEmsCoordinator._mode1_gate(me, snap)
    me._pv_switch_gate = lambda snap, m1: coord_mod.AlphaEmsCoordinator._pv_switch_gate(
        me, snap, m1
    )
    with (
        patch.object(coord_mod, "read_recognition_inputs", return_value=None),
        patch.object(coord_mod, "recognise", return_value=_recognised(True)),
    ):
        gate = me._mode1_gate(_gate_snapshot())
        report = coord_mod.AlphaEmsCoordinator._extended_dispatch_gate_report(
            me, _gate_snapshot()
        )
        pv_report = coord_mod.AlphaEmsCoordinator._pv_switch_gate_report(
            me, _gate_snapshot()
        )
    assert gate.open is True
    assert report == {"open": True, "reason": "open"}
    assert pv_report["reason"] != "mode1_closed"


def test_sync_hands_recognition_to_the_runner_and_saves_the_count():
    runner = ems_runner.ShadowRunner()
    saved = []
    store = SimpleNamespace(
        shadow_evidence_refreshes=2,
        note_shadow_evidence=lambda n: saved.append(n),
    )
    me = SimpleNamespace(
        ems_shadow=runner, store=store, _shadow_evidence_restored=False
    )
    sync = coord_mod.AlphaEmsCoordinator._sync_shadow_evidence
    sync(me, "shadow_evidence_missing")
    assert runner.recognition_ok is True
    assert runner.shadow_evidence.refreshes == 2  # restored once
    assert saved == [2]
    sync(me, "not_recognised")
    assert runner.recognition_ok is False
    sync(me, None)
    assert runner.recognition_ok is False


# --- persistence through the existing learning store -------------------------


def test_store_round_trips_the_count_through_the_existing_save():
    store = LearningStore.__new__(LearningStore)
    store.shadow_evidence_refreshes = 0
    calls = []
    store.schedule_save = lambda: calls.append(1)
    assert store.note_shadow_evidence(2) is True
    assert store.note_shadow_evidence(2) is False  # unchanged: no save
    assert calls == [1]


def test_diagnostics_show_the_counter_and_the_evidence_flag():
    runner = ems_runner.ShadowRunner()
    runner.last_outcome = SimpleNamespace(status="ok")
    for _ in range(N):
        runner.shadow_evidence.observe(se.VERDICT_IN_LIMITS)
    block = runner.diagnostics()["shadow_evidence"]
    assert block["refreshes"] == N
    assert block["shadow_evidence_ok"] is True


def test_a_real_solve_replaces_a_skipped_verdict_and_counts_refreshes():
    problem = b.build_problem_inputs(_snap()).inputs.problem
    runner = _runner()
    runner.shadow_evidence.note_skipped("skipped_gate_open")
    _run(runner, _coord(floor_pct=0.0), problem)
    assert runner.shadow_evidence.last_verdict in {
        "in_limits",
        "out_of_limits",
        "no_would_be_rows",
        "floor_unreadable",
    }
