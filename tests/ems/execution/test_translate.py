from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.dispatch import mode_for
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.execution import admit_plan, parse_target

NOW = datetime(2026, 12, 9, 10, 7, tzinfo=UTC)


def step(i, imp=0.0, exp=0.0, ch=0.0, dis=0.0, curt=0.0):
    return StepPlan(i, imp, exp, ch, dis, 0.0, curt, 0.0, 5.0, 0.0)


def plan(*steps):
    return PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        tuple(steps),
        5.0,
        0.0,
        0.0,
    )


def test_charge_row_admitted_and_mode_two():
    rows = t.plan_to_quarter_rows(plan(step(0, imp=1.0, ch=0.9)), NOW)
    assert rows[0].start == datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    assert rows[0].not_executable is None
    d = b.rows_to_target_dict(rows, plan_id="p1", issued_at=NOW)
    target = parse_target(d)
    assert target is not None
    admitted = admit_plan(target, run=None, now=NOW)
    assert admitted is not None and admitted.rows[0].executable
    assert admitted.rows[0].battery_kwh == 0.9
    choice = mode_for(rows[0].action, signed_power_kw=-admitted.rows[0].desired_grid_kw)
    assert choice.mode == 2 and choice.executable is True


def test_unsupported_and_sub_minimum_rows():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, dis=1.0),
            step(1, exp=1.0),
            step(2, curt=0.5),
            step(3, imp=0.02, ch=0.02),
            step(4),
            step(5, dis=1.0, exp=0.8),
        ),
        NOW,
    )
    assert [r.action for r in rows] == [
        t.ACTION_SELF_CONSUME,
        t.ACTION_HOLD,
        t.ACTION_CURTAIL,
        t.ACTION_CHARGE,
        t.ACTION_HOLD,
        t.ACTION_EXPORT,
    ]
    assert [r.not_executable for r in rows] == [
        t.SELF_CONSUME,
        t.PV_EXPORT,
        t.NOT_SUPPORTED,
        t.BELOW_MINIMUM,
        t.NO_CHARGE,
        None,
    ]
    assert rows[1].start == rows[0].start + timedelta(minutes=15)
    assert all(
        mode_for(r.action, signed_power_kw=-1.0).executable is False
        for r in rows
        if r.action != t.ACTION_CHARGE
    )
    export = [r for r in rows if r.action == t.ACTION_EXPORT]
    assert all(
        mode_for(r.action, signed_power_kw=-1.0).executable is False for r in export
    )
    assert b.rows_to_target_dict((), plan_id="x", issued_at=NOW) is None
    d = b.rows_to_target_dict(rows, plan_id="p", issued_at=NOW)
    assert d["battery_target_kwh"] == 0.0
    # Only the executable export row (step 5) is left once parsed back.
    assert not any(r.executable for r in parse_target(d).quarter_schedule[:5])


BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)
N = 8


def _solved_rows(**kw):
    base = {
        "steps": N,
        "step_h": 0.25,
        "import_price": [0.1] * 4 + [0.5] * 4,
        "export_price": [0.05] * N,
        "load_kwh": [0.2] * N,
        "pv_kwh": [0.0] * N,
        "battery": BAT,
        "inverter": InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        "soc0_kwh": 2.0,
    }
    base.update(kw)
    result = solve_plan(Problem(**base))
    assert result.status == "Optimal"
    return t.plan_to_quarter_rows(result, NOW)


def test_translate_classifies_each_action_from_a_solved_plan():
    # Grid charge on a cheap night, then self-consumption with no export price.
    rows = _solved_rows(
        soc0_kwh=0.0, import_price=[0.1] * 4 + [0.6] * 4, load_kwh=[0.5] * N
    )
    assert any(r.action == t.ACTION_CHARGE for r in rows[:4])
    assert any(r.action == t.ACTION_SELF_CONSUME for r in rows[4:])
    # PV-only charge: no grid charging, PV surplus fills the battery.
    rows = _solved_rows(
        allow_grid_charging=False,
        import_price=[0.3] * N,
        pv_kwh=[1.0] * 4 + [0.0] * 4,
        soc0_kwh=0.0,
    )
    pv_charge = [r for r in rows if r.action == t.ACTION_CHARGE]
    assert pv_charge and all(r.grid_authorised_kwh == 0.0 for r in pv_charge)
    # Evening export at a high export price.
    rows = _solved_rows(
        import_price=[0.9] * N, export_price=[0.05] * 4 + [0.8] * 4, soc0_kwh=8.0
    )
    export = [r for r in rows if r.action == t.ACTION_EXPORT]
    assert export, [r.action for r in rows]
    assert all(r.battery_kwh > 0 and r.grid_export_target_kwh > 0 for r in export)
    # Flat prices: nothing to do.
    rows = _solved_rows(import_price=[0.2] * N, soc0_kwh=0.0)
    assert {r.action for r in rows} == {t.ACTION_HOLD}
    assert {r.not_executable for r in rows} == {t.NO_CHARGE}


def test_only_charge_and_export_rows_are_executable():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, imp=1.0, ch=0.9),
            step(1),
            step(2),
            step(3, dis=1.0, exp=0.8),
            step(4, dis=1.0, exp=0.01),
            step(5, dis=1.0),
            step(6, exp=0.5),
            step(7, curt=0.5),
            step(8),
        ),
        NOW,
    )
    assert [r.not_executable is None for r in rows] == (
        [True, False, False, True] + [False] * 5
    )
    assert rows[4].not_executable == t.BELOW_MINIMUM


def test_mixed_discharge_and_export_row_is_export():
    rows = t.plan_to_quarter_rows(
        plan(step(0, dis=1.0, exp=0.8), step(1, dis=1.0)), NOW
    )
    assert rows[0].action == t.ACTION_EXPORT
    assert rows[0].battery_kwh == 1.0
    assert rows[0].grid_export_target_kwh == 0.8
    assert rows[1].action == t.ACTION_SELF_CONSUME
    assert rows[1].battery_kwh == 0.0 and rows[1].grid_export_target_kwh == 0.0


def test_rows_for_intent_marks_other_actions():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, imp=1.0, ch=0.9),
            step(1),
            step(2),
            step(3, dis=1.0, exp=0.8),
        ),
        NOW,
    )
    grid = t.rows_for_intent(rows, "grid_charge")
    assert grid[0] == rows[0] and grid[3].not_executable == t.OTHER_INTENT
    net = t.rows_for_intent(rows, "net_export")
    assert net[0].not_executable == t.OTHER_INTENT and net[3] == rows[3]


def test_grid_authorised_kwh_with_house_load_does_not_raise_charge_power():
    """Spike: does the whole-quarter ``grid_authorised_kwh`` loosen the power cap?

    Code and docstring disagree. ``translate.plan_to_quarter_rows`` sets
    ``grid_authorised_kwh`` to the quarter's *total* grid import, house load
    included, while ``execution.QuarterRow`` describes it as the *marginal* import
    the charge causes. With a 2.0 kWh house load per quarter and a charge of about
    0.3 kWh the two differ by a factor of seven or so, so the question is whether
    ``decide_for_intent`` can then command more than the row's battery energy.

    Finding (observed): the row has ``battery_kwh`` 0.316 and ``grid_authorised_kwh``
    2.316 (the whole quarter's import), yet ``decide_for_intent`` commands
    ``applied_kw`` -1.2, i.e. 0.30 kWh over the quarter, below the battery energy.
    The battery-side rate is the binding bound; the grid ceiling only covers what the
    house load already imports. No over-charge, so no follow-up fix issue. The
    docstring/code mismatch on the field remains, but is harmless for power.
    """
    from custom_components.alpha_ems_manager.dispatch import (
        ChargeLimits,
        QuarterProgress,
        decide_for_intent,
    )

    rows = _solved_rows(
        soc0_kwh=0.0,
        import_price=[0.1] + [0.6] * (N - 1),
        load_kwh=[2.0] * N,
        battery=BatterySpec(
            capacity_kwh=0.3,
            min_soc_frac=0.0,
            max_soc_frac=1.0,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
            wear_eur_per_dc_kwh=0.02,
        ),
    )
    d = b.rows_to_target_dict(rows, plan_id="p1", issued_at=NOW)
    admitted = admit_plan(parse_target(d), run=None, now=NOW)
    assert admitted is not None
    row = admitted.rows[0]
    # Not vacuous: a real, executable charge row above the minimum delivery.
    assert rows[0].action == t.ACTION_CHARGE and row.executable
    assert row.battery_kwh > t.MIN_DELIVERY_KWH
    # Only the grid-charged part is authorised, not the house load import.
    assert row.grid_authorised_kwh == pytest.approx(row.battery_kwh, rel=0.05)

    # Progress at quarter start, as ``coordinator._quarter_progress`` derives it.
    progress = QuarterProgress(
        seconds_remaining=900.0,
        battery_remaining_kwh=row.battery_kwh,
        grid_remaining_kwh=row.grid_authorised_kwh,
    )
    decision = decide_for_intent(
        intent="grid_charge",
        progress=progress,
        house_load_kw=2.0 / 0.25,
        pv_kw=0.0,
        limits=ChargeLimits(inverter_kw=5.0),
        last_applied_kw=None,
    )
    assert decision is not None
    energy_kwh = abs(decision.applied_kw) * 0.25
    assert energy_kwh <= row.battery_kwh + 0.025, (
        f"OBSERVED applied_kw={decision.applied_kw}, energy={energy_kwh:.3f} kWh, "
        f"battery_kwh={row.battery_kwh}, grid_authorised_kwh={row.grid_authorised_kwh}"
    )


def _charge_step(imp, ch, pv):
    return StepPlan(0, imp, 0.0, ch, 0.0, pv, 0.0, 0.0, 5.0, 0.0)


def test_step_grid_charge_is_charge_not_covered_by_pv():
    assert _charge_step(1.0, 1.0, 0.4).grid_charge_kwh == pytest.approx(0.6)
    assert _charge_step(0.8, 0.5, 1.0).grid_charge_kwh == 0.0


def test_pv_sourced_charge_row_is_not_steerable_and_holds():
    p = plan(_charge_step(0.8, 0.5, 1.0))
    (row,) = t.plan_to_quarter_rows(p, NOW)
    assert row.action == t.ACTION_CHARGE
    assert row.not_executable == t.PV_CHARGE_NOT_STEERABLE == "pv_charge_not_steerable"
    assert row.grid_authorised_kwh == 0.0
    assert t.row_battery_state(row) == t.BATTERY_STATE_HOLD
    assert t.plan_battery_states(p) == [t.BATTERY_STATE_HOLD]


def test_mixed_charge_row_authorises_only_the_grid_part():
    (row,) = t.plan_to_quarter_rows(plan(_charge_step(2.0, 1.0, 0.4)), NOW)
    assert row.not_executable is None
    assert row.grid_authorised_kwh == pytest.approx(0.6)
    assert t.row_battery_state(row) == t.BATTERY_STATE_CHARGE


def test_pure_grid_charge_row_is_unchanged():
    (row,) = t.plan_to_quarter_rows(plan(_charge_step(1.0, 0.9, 0.0)), NOW)
    assert row.not_executable is None
    assert row.grid_authorised_kwh == pytest.approx(0.9)


def test_grid_authorised_never_exceeds_import():
    (row,) = t.plan_to_quarter_rows(plan(_charge_step(0.5, 0.9, 0.0)), NOW)
    assert row.grid_authorised_kwh == pytest.approx(0.5)


def test_pv_charge_executable_flag_keeps_the_row_executable():
    (row,) = t.plan_to_quarter_rows(
        plan(_charge_step(0.8, 0.5, 1.0)), NOW, pv_charge_executable=True
    )
    assert row.not_executable is None
    assert row.grid_authorised_kwh == 0.0


def test_existing_reasons_keep_precedence_over_pv_charge():
    (row,) = t.plan_to_quarter_rows(plan(_charge_step(0.8, 0.5, 1.0)), NOW, False)
    assert row.not_executable == t.GRID_CHARGING_DISABLED
    (row,) = t.plan_to_quarter_rows(plan(_charge_step(0.1, 0.001, 1.0)), NOW)
    assert row.not_executable == t.BELOW_MINIMUM


def test_simultaneous_reason_from_steps_and_from_the_flag():
    assert (
        t.simultaneous_battery_reason(plan(step(0, ch=1.0), step(1, dis=1.0))) is None
    )
    both = plan(step(0, ch=1.0), step(1, imp=0.5, ch=0.6, dis=0.4))
    assert t.simultaneous_battery_reason(both) == "lp_simultaneous_battery"
    # below the tolerance on one side is not simultaneous
    assert t.simultaneous_battery_reason(plan(step(0, ch=1.0, dis=1e-9))) is None
    flagged = replace(plan(step(0, ch=1.0)), simultaneous_steps=(0,))
    assert t.simultaneous_battery_reason(flagged) == t.SIMULTANEOUS_BATTERY


def test_simultaneous_quarter_is_never_an_executable_row():
    # discharge with export would otherwise read as an executable export row
    sim = step(1, imp=0.0, exp=0.8, ch=0.5, dis=1.0)
    rows = t.plan_to_quarter_rows(plan(step(0, imp=1.0, ch=0.9), sim), NOW)
    assert rows[0].not_executable is None
    assert rows[1].not_executable == t.SIMULTANEOUS_BATTERY
    d = b.rows_to_target_dict(rows, plan_id="p1", issued_at=NOW)
    target = parse_target(d)
    assert target is not None
    admitted = admit_plan(target, run=None, now=NOW)
    assert admitted is not None
    assert [r.executable for r in admitted.rows] == [True, False]
    # a flagged quarter is marked even when its own flows look harmless
    flagged = replace(plan(step(0, imp=1.0, ch=0.9)), simultaneous_steps=(0,))
    rows = t.plan_to_quarter_rows(flagged, NOW)
    assert rows[0].not_executable == t.SIMULTANEOUS_BATTERY


def _kinds(rows):
    return [(r.action, r.not_executable) for r in rows]


def test_dwell_and_cooldown_are_tied():
    from custom_components.alpha_ems_manager.const import (
        CONTROL_COOLDOWN_SECONDS,
        CONTROL_MIN_DWELL_STEPS,
        QUARTER_SECONDS,
    )

    assert CONTROL_MIN_DWELL_STEPS * QUARTER_SECONDS >= CONTROL_COOLDOWN_SECONDS


def test_move_inside_hold_dwell_is_smoothed_with_a_reason():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, imp=1.0, ch=0.5),
            step(1, imp=1.0, ch=0.5),
            step(2),
            step(3, imp=1.0, ch=0.5),
            step(4, imp=1.0, ch=0.5),
        ),
        NOW,
    )
    assert _kinds(rows) == [
        ("charge", None),
        ("charge", None),
        ("hold", "lp_no_charge"),
        ("hold", t.DWELL_SMOOTHED),
        ("charge", None),
    ]
    assert rows[3].battery_kwh == 0.0 and rows[3].grid_authorised_kwh == 0.0


def test_direct_charge_to_export_passes_through_hold():
    rows = t.plan_to_quarter_rows(
        plan(
            step(0, imp=1.0, ch=0.5),
            step(1, imp=1.0, ch=0.5),
            step(2, exp=1.0, dis=1.0),
            step(3, exp=1.0, dis=1.0),
            step(4, exp=1.0, dis=1.0),
        ),
        NOW,
    )
    assert [r.action for r in rows] == ["charge", "charge", "hold", "hold", "export"]
    assert rows[2].not_executable == t.DWELL_SMOOTHED


def test_plan_without_state_changes_is_untouched():
    p = plan(
        step(0, imp=1.0, ch=0.5), step(1, imp=1.0, ch=0.5), step(2, imp=1.0, ch=0.5)
    )
    assert all(r.not_executable is None for r in t.plan_to_quarter_rows(p, NOW))


def test_transition_table_drives_the_check():
    table = {"a": frozenset({"b"}), "b": frozenset({"a"}), "c": frozenset()}
    assert t.battery_transition_issues(["a", "a", "b", "b"], 2, table) == []
    assert t.battery_transition_issues(["a", "a", "c"], 2, table) == [
        (2, t.ISSUE_DIRECT)
    ]
    assert t.battery_transition_issues(["a", "b", "a"], 2, table) == [
        (2, t.ISSUE_DWELL)
    ]


# --- step_has_no_battery_command (#2481) ---


@pytest.mark.parametrize(
    ("st", "expected"),
    [
        (step(0), True),  # plain hold
        (step(0, exp=0.3), True),  # PV export without battery: hold
        (step(0, imp=0.2, dis=0.4), True),  # natural discharge: self_consume
        (_charge_step(0.8, 0.5, 1.0), True),  # PV-sourced charge: not executable
        (_charge_step(0.05, 0.01, 0.2), True),  # below the minimum: not executable
        (_charge_step(1.0, 1.0, 0.4), False),  # grid charge: a command
        (step(0, exp=0.8, dis=1.0), False),  # export row
        (step(0, curt=0.4), False),  # curtail row
    ],
    ids=[
        "hold",
        "pv_export_hold",
        "self_consume",
        "pv_charge",
        "below_minimum_charge",
        "grid_charge",
        "export",
        "curtail",
    ],
)
def test_step_has_no_battery_command(st, expected):
    assert t.step_has_no_battery_command(st, NOW) is expected


def test_grid_charge_without_grid_charging_allowed_has_no_command():
    st = _charge_step(1.0, 1.0, 0.4)
    assert t.step_has_no_battery_command(st, NOW, allow_grid_charging=False) is True


# --- dwell gap fill: a one-quarter hold gap keeps the second charge's energy --------


def _gap_plan(*extra):
    return plan(
        step(0, imp=1.0, ch=0.5),
        step(1),
        step(2, imp=1.0, ch=0.5),
        *extra,
    )


def _executable_charge_kwh(rows):
    return sum(r.battery_kwh for r in rows if row_exec_charge(r))


def row_exec_charge(r):
    return r.action == "charge" and r.not_executable is None


def test_gap_fill_keeps_lp_charge_total():
    p = _gap_plan(step(3), step(4))
    rows = t.plan_to_quarter_rows(p, NOW)
    lp_total = sum(s.charge_ac_kwh for s in p.steps)
    assert _executable_charge_kwh(rows) == pytest.approx(lp_total, abs=0.001)
    assert t.battery_transition_issues([t.row_battery_state(r) for r in rows]) == []
    assert [r.gap_filled for r in rows] == [False, True, False, False, False]
    assert rows[1].not_executable is None and rows[1].action == "charge"
    assert rows[1].grid_authorised_kwh == pytest.approx(0.5)
    assert rows[2].not_executable == t.DWELL_SMOOTHED
    assert "gap_filled" not in rows[1].as_dict()


def test_gap_not_filled_when_grid_charging_off():
    p = _gap_plan(step(3), step(4))
    rows = t.plan_to_quarter_rows(p, NOW, allow_grid_charging=False)
    # Every LP charge imports, so none is executable and nothing is filled.
    assert not any(r.gap_filled for r in rows)
    assert rows[1].not_executable == t.NO_CHARGE
    # Executable first charge (no import), second charge refused for its import.
    p2 = plan(step(0, ch=0.5), step(1), step(2, imp=1.0, ch=0.5), step(3), step(4))
    rows2 = t.plan_to_quarter_rows(
        p2, NOW, allow_grid_charging=False, pv_charge_executable=True
    )
    assert not any(r.gap_filled for r in rows2)
    assert rows2[1].not_executable == t.NO_CHARGE
    assert rows2[2].not_executable == t.GRID_CHARGING_DISABLED


def test_gap_not_filled_when_gap_is_not_a_plain_hold():
    p = plan(
        step(0, imp=1.0, ch=0.5),
        step(1, exp=0.3),
        step(2, imp=1.0, ch=0.5),
        step(3),
    )
    rows = t.plan_to_quarter_rows(p, NOW)
    assert not any(r.gap_filled for r in rows)
    assert rows[1].not_executable == t.PV_EXPORT
    assert rows[2].not_executable == t.DWELL_SMOOTHED


def test_gap_not_filled_when_transition_check_fails():
    # Filling row 1 would put a charge row one quarter after the held gap.
    p = plan(
        step(0, imp=1.0, ch=0.5),
        step(1),
        step(2, imp=1.0, ch=0.5),
        step(3, imp=1.0, ch=0.5),
    )
    rows = t.plan_to_quarter_rows(p, NOW)
    assert not any(r.gap_filled for r in rows)
    assert _kinds(rows)[:3] == [
        ("charge", None),
        ("hold", "lp_no_charge"),
        ("hold", t.DWELL_SMOOTHED),
    ]


def test_gap_fill_rows_identical_for_every_call_form_and_reanchored_first_row():
    p = _gap_plan(step(3), step(4))
    first = t.plan_to_quarter_rows(p, NOW)
    assert t.plan_to_quarter_rows(p, NOW) == first
    assert t.plan_to_quarter_rows(p, NOW, True) == first
    assert t.plan_to_quarter_rows(p, NOW, True, True, False) == first
    assert first[0].gap_filled is False and first[0].action == "charge"
    # Re-anchored one quarter later: the plan starts on the gap quarter.
    later = plan(step(0), step(1, imp=1.0, ch=0.5), step(2), step(3))
    rows = t.plan_to_quarter_rows(later, NOW + timedelta(minutes=15))
    assert rows[1].action == "charge" and rows[1].not_executable is None
    assert rows[1].battery_kwh == first[1].battery_kwh


def test_plan_without_gap_is_unchanged():
    p = plan(
        step(0, imp=1.0, ch=0.5),
        step(1, imp=1.0, ch=0.5),
        step(2),
        step(3),
        step(4, imp=1.0, ch=0.5),
    )
    rows = t.plan_to_quarter_rows(p, NOW)
    assert not any(r.gap_filled for r in rows)
    assert rows == t._smooth_battery_states(t.plan_to_quarter_rows(p, NOW, True, False))


# --- dwell run shift: a charge run after a hold gap keeps its LP energy (opt-in) ----


def _shift_plan(n_run, *tail):
    return plan(
        step(0, imp=1.0, ch=0.5),
        step(1),
        *[step(2 + k, imp=1.0, ch=0.5 + 0.1 * k) for k in range(n_run)],
        *tail,
    )


def test_run_shift_off_equals_default_and_baseline():
    p = _shift_plan(2, step(4), step(5))
    base = t.plan_to_quarter_rows(p, NOW)
    assert t.plan_to_quarter_rows(p, NOW, dwell_run_shift=False) == base
    assert not any(r.gap_filled for r in base)
    assert _kinds(base)[:4] == [
        ("charge", None),
        ("hold", "lp_no_charge"),
        ("hold", t.DWELL_SMOOTHED),
        ("charge", None),
    ]


@pytest.mark.parametrize("n_run", [2, 3, 4])
def test_run_shift_keeps_lp_energy(n_run):
    p = _shift_plan(n_run, step(2 + n_run), step(3 + n_run))
    lp = t.plan_to_quarter_rows(p, NOW, smooth_battery_states=False)
    rows = t.plan_to_quarter_rows(p, NOW, dwell_run_shift=True)
    assert _executable_charge_kwh(rows) == pytest.approx(
        _executable_charge_kwh(lp), abs=1e-9
    )
    assert t.battery_transition_issues([t.row_battery_state(r) for r in rows]) == []
    last = 1 + n_run
    assert [r.gap_filled for r in rows] == [False] + [True] * (n_run) + [False] * 3
    assert all(r.action == "charge" and r.not_executable is None for r in rows[:last])
    assert (rows[last].action, rows[last].not_executable) == ("hold", t.NO_CHARGE)
    assert rows[last].battery_kwh == 0.0 and rows[last].grid_authorised_kwh == 0.0
    cap = max(r.battery_kwh for r in lp[2:])
    assert max(r.battery_kwh for r in rows[1:]) <= cap + 1e-9
    # Shifted rows carry exactly the LP energy of the next quarter.
    for k in range(1, last):
        assert rows[k].battery_kwh == lp[k + 1].battery_kwh
    # Price effect measured: one quarter earlier, with distinct prices per quarter.
    prices = [0.130 + 0.002 * k for k in range(9)]
    cost = lambda rs: sum(r.battery_kwh * prices[i] for i, r in enumerate(rs))  # noqa: E731
    assert abs(cost(rows) - cost(lp)) <= 0.002 * n_run


def test_run_shift_rejected_when_new_issue_and_equals_unshifted():
    # The run's last quarter becomes a hold of 1 before an executable discharge.
    p = plan(
        step(0, imp=1.0, ch=0.5),
        step(1),
        step(2, imp=1.0, ch=0.5),
        step(3, imp=1.0, ch=0.5),
        step(4, exp=1.0, dis=1.0),
        step(5, exp=1.0, dis=1.0),
        step(6),
        step(7),
    )
    lp = t.plan_to_quarter_rows(p, NOW, smooth_battery_states=False)
    assert t.row_battery_state(lp[4]) == "discharge"
    rows = (lp[0], lp[1], t._held(lp[2]), t._held(lp[3]), lp[4], lp[5], lp[6], lp[7])
    assert t.battery_transition_issues([t.row_battery_state(r) for r in rows]) == []
    assert t._shift_charge_runs(lp, rows) == rows
    # The same shape with a quiet quarter after the run is shifted.
    q = plan(*p.steps[:4], step(4), step(5), step(6))
    lq = t.plan_to_quarter_rows(q, NOW, smooth_battery_states=False)
    unshifted = t.plan_to_quarter_rows(q, NOW)
    shifted = t.plan_to_quarter_rows(q, NOW, dwell_run_shift=True)
    assert shifted != unshifted and any(r.gap_filled for r in shifted)
    assert _executable_charge_kwh(shifted) == _executable_charge_kwh(lq)


def test_run_shift_needs_plain_hold_gap():
    p = plan(
        step(0, imp=1.0, ch=0.5),
        step(1, exp=0.3),
        step(2, imp=1.0, ch=0.5),
        step(3, imp=1.0, ch=0.5),
        step(4),
        step(5),
    )
    assert t.plan_to_quarter_rows(p, NOW, dwell_run_shift=True) == (
        t.plan_to_quarter_rows(p, NOW)
    )
