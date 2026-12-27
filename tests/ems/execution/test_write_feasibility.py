"""Write-budget feasibility of the planned holds (#4150)."""

from __future__ import annotations

import ast
import itertools
import math
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.execution import write_feasibility as wf
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    AssessConfig,
    PlannedHold,
    assess,
    holds_from_rows,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_series_rows,
)

from ..test_hold_quarter_end_to_end import START

Q = 900.0
T0 = START.timestamp()
CHARGE = [T0 + 20 * 3600]  # a charge ahead, within the day


def _hold(i=0, quarters=4, benefit=0.5, protects=False, value=None):
    return PlannedHold(
        T0 + i * 3 * 3600, quarters * Q, benefit, value, protects_charge=protects
    )


def _reasons(holds, charges=(), used=0, **cfg):
    out = assess(holds, list(charges), used, AssessConfig(now_ts=T0, **cfg))
    return [v.reason for v in out.verdicts]


def test_five_raises_in_one_day_the_fifth_is_not_feasible() -> None:
    holds = [_hold(i) for i in range(5)]
    result = assess(holds, [], 0, AssessConfig(now_ts=T0))
    # 4-write budget minus the restore slot: three plan slots.
    assert [v.feasible for v in result.verdicts] == [True, True, True, False, False]
    assert result.verdicts[4].reason == wf.REASON_BUDGET_SPENT
    assert not result.feasible
    assert result.writes_needed == 3


def test_charge_ahead_keeps_a_slot_back_for_the_charge() -> None:
    holds = [_hold(i) for i in range(4)]
    out = _reasons(holds, CHARGE)
    assert out[:2] == [None, None]
    assert out[2] == wf.REASON_BUDGET_SPENT


def test_minimum_quarters() -> None:
    assert _reasons([_hold(quarters=1)]) == [wf.REASON_TOO_SHORT]
    assert _reasons([_hold(quarters=2)]) == [None]


def test_minimum_benefit() -> None:
    assert _reasons([_hold(benefit=0.01)]) == [wf.REASON_BELOW_MIN_BENEFIT]
    assert _reasons([_hold(benefit=0.02)]) == [None]
    # Fail closed like the writer's gate: an unknown benefit never writes, but
    # the holding figure stands in when the plan benefit is missing.
    assert _reasons([_hold(benefit=None)]) == [wf.REASON_BENEFIT_UNKNOWN]
    assert _reasons([_hold(benefit=None, value=0.15)]) == [None]
    assert _reasons([_hold(benefit=None, value=0.01)]) == [wf.REASON_BELOW_MIN_BENEFIT]
    # Gate order: a too-short window is reported before an unknown benefit.
    assert _reasons([_hold(benefit=None, quarters=1)]) == [wf.REASON_TOO_SHORT]


def test_last_slot_needs_a_worthy_hold() -> None:
    weak = _hold(benefit=0.05)
    assert _reasons([weak], used=2) == [wf.REASON_LAST_SLOT_RESERVED]
    assert _reasons([_hold(benefit=0.10, quarters=4)], used=2) == [None]
    assert _reasons([_hold(benefit=0.10, quarters=3)], used=2) == [
        wf.REASON_LAST_SLOT_RESERVED
    ]
    protecting = _hold(benefit=0.05, protects=True)
    assert _reasons([protecting], CHARGE, used=2) == [None]


def test_last_slot_hold_value_path_needs_the_option() -> None:
    h = _hold(benefit=0.05, value=0.15)
    assert _reasons([h], used=2) == [wf.REASON_LAST_SLOT_RESERVED]
    assert _reasons([h], used=2, hold_value_worthy=True) == [None]
    short = _hold(benefit=0.05, quarters=3, value=0.15)
    assert _reasons([short], used=2, hold_value_worthy=True) == [
        wf.REASON_LAST_SLOT_RESERVED
    ]


def test_minimum_interval() -> None:
    # A write just made: the hold's own write waits 15 min and still fits.
    assert _reasons([_hold(quarters=2)], seconds_since_last_write=0.0) == [None]
    # Two holds starting together: the second write would fall after its window.
    pair = [PlannedHold(T0, 2 * Q, 0.5), PlannedHold(T0, 2 * Q, 0.5)]
    assert _reasons(pair, seconds_since_last_write=0.0) == [
        None,
        wf.REASON_INTERVAL_BLOCKED,
    ]
    spaced = [PlannedHold(T0, 2 * Q, 0.5), PlannedHold(T0 + 2 * Q, 2 * Q, 0.5)]
    assert _reasons(spaced) == [None, None]


def test_reasserts_share_the_raise_cap() -> None:
    assert _reasons([_hold()], used=0, reasserts_used_today=6) == [
        wf.REASON_BUDGET_SPENT
    ]


def test_holds_from_rows_builds_windows_and_charges() -> None:
    def row(m, action, kw):
        return {
            "start": (START + timedelta(minutes=m)).isoformat(),
            "action": action,
            "battery_kw": kw,
        }

    rows = [
        row(0, "hold", 0.0),
        row(15, "hold", 0.0),
        row(30, "charge", 5.0),
        row(45, "discharge", -3.0),
        row(60, "hold", 0.0),
        row(75, "discharge", -3.0),
    ]
    holds, charges = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.3, None
    )
    assert [(h.start_ts - T0, h.window_s, h.protects_charge) for h in holds] == [
        (0.0, 2 * Q, True),
        (3600.0, Q, False),
    ]
    assert charges == [T0 + 1800.0]
    assert holds[0].benefit_eur == 0.3


def test_constants_come_from_backup_reserve_not_copied() -> None:
    names = {
        n
        for n in dir(br)
        if n.isupper() and (n.startswith(("FINANCIAL_", "RAISE_")) or "WRITES" in n)
    } | {"MIN_WRITE_INTERVAL_S", "MAX_WRITES_PER_DAY"}
    tree = ast.parse(Path(wf.__file__).read_text())
    defined = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            defined |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
    assert not (defined & names)
    gate_values = {
        float(getattr(br, n))
        for n in names
        if isinstance(getattr(br, n), (int, float))
        and float(getattr(br, n)) not in (0.0, 1.0)
    }
    literals = {
        float(n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, (int, float))
        and not isinstance(n.value, bool)
    }
    assert not (literals & gate_values), literals & gate_values


# -- the real gate against assess -------------------------------------------


def _rows(quarters, shape):
    def row(m, action, kw):
        return {
            "start": (START + timedelta(minutes=m)).isoformat(),
            "action": action,
            "battery_kw": kw,
        }

    rows = [row(15 * i, "hold", 0.0) for i in range(quarters)]
    end = 15 * quarters
    if shape == "protects":
        rows += [row(end, "charge", 5.0), row(end + 15, "discharge", -3.0)]
    elif shape == "charge_ahead":
        rows += [row(end, "discharge", -3.0), row(end + 15, "charge", 5.0)]
    else:
        rows += [row(end, "discharge", -3.0)]
    return rows


def _real_gate(
    monkeypatch, rows, used, benefit, value, worthy_opt, *, soc=50.0, raised=None
):
    """Run one live handover; ``raised`` is ``(level, remembered target, hours)``."""
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = used
    anchor = last = None
    if raised is not None:
        level, target, hours = raised
        until = START + timedelta(hours=hours)
        writer._fin_raised = True
        writer._fin_level = level
        writer._fin_until_utc = until.timestamp()
        anchor, last = START, (target, until)
    monkeypatch.setattr(mod, "lp_series_rows", lambda *a, **k: rows)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=worthy_opt,
            allow_grid_charging=True,
            battery_capacity_kwh=10.0,
        ),
        _outage_gate_open=lambda: False,
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: soc,
        _financial_anchor=anchor,
        _financial_last=last,
        _reserve_percent_now=lambda: 20.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=benefit),
        holding_benefit=None if value is None else {"benefit_eur": value},
        _dispatch_gap_records=[],
    )
    run = mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)
    run(START)
    return coord, writer


GRID = list(
    itertools.product(
        range(5),
        [None, 0.01, 0.05, 0.15],
        [1, 2, 3, 4],
        ["protects", "charge_ahead", "none"],
        [False, True],
        [None, 0.15],
    )
)


@pytest.mark.parametrize("worthy_opt", [False, True])
def test_assess_equals_the_real_gate_over_a_generated_grid(
    monkeypatch, worthy_opt
) -> None:
    checked = 0
    for used, benefit, quarters, shape, _flag, value in GRID:
        if _flag != worthy_opt:
            continue
        rows = _rows(quarters, shape)
        coord, writer = _real_gate(monkeypatch, rows, used, benefit, value, worthy_opt)
        real = dict(writer._real.hold_skips_today)
        shadow = coord.write_feasibility_shadow
        assert shadow is not None
        case = (used, benefit, quarters, shape, worthy_opt, value)
        assert shadow["infeasible_by_reason"] == real, case
        assert shadow["feasible"] is (not real), case
        checked += 1
    assert checked == len(GRID) // 2


def test_shadow_is_pure_it_changes_no_writer_state(monkeypatch) -> None:
    rows = _rows(4, "protects")
    _, writer = _real_gate(monkeypatch, rows, 1, 0.5, None, False)
    before = (
        writer._real.financial_today,
        writer._real.today,
        dict(writer._real.hold_skips_today),
        writer._real.last_at,
    )
    coord = SimpleNamespace(
        backup_reserve=writer,
        config=SimpleNamespace(hold_value_worthy=False),
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
    )
    mod._shadow_write_feasibility(coord, rows, START)
    assert coord.write_feasibility_shadow["holds_planned"] == 1
    after = (
        writer._real.financial_today,
        writer._real.today,
        dict(writer._real.hold_skips_today),
        writer._real.last_at,
    )
    assert before == after


def test_shadow_failure_never_raises_and_defaults_to_none() -> None:
    coord = SimpleNamespace(backup_reserve=object(), config=None)
    mod._shadow_write_feasibility(coord, [{"start": "x"}], START)
    assert coord.write_feasibility_shadow is None


def test_gate_constants_are_unchanged() -> None:
    # Regression pin of the budget the shadow reads (AC-4): no change here.
    assert br.MAX_WRITES_PER_DAY == 6
    assert br.FINANCIAL_MAX_WRITES_PER_DAY == 4
    assert br.MIN_WRITE_INTERVAL_S == 15 * 60.0
    assert br.write_gate_rules().min_quarters == 2
    assert br.financial_plan_slots(False, False) == 3
    assert br.financial_plan_slots(True, False) == 2
    assert br.financial_plan_slots(True, True) == 3


def test_active_raise_covers_the_hold_on_a_spent_budget(monkeypatch) -> None:
    # Evidence for #4395: the live gate needs no write for this hold, so it
    # records no skip; the shadow must not report one either.
    rows = _with_soc(_rows(4, "none"), 50.0)
    coord, writer = _real_gate(
        monkeypatch, rows, 3, 0.5, None, False, raised=(50, 50, 2)
    )
    assert writer._real.hold_skips_today == {}
    assert coord.write_feasibility_shadow["writes_needed"] == 0
    assert coord.write_feasibility_shadow["infeasible_by_reason"] == {}


def _with_soc(rows, soc):
    """Start energy of every row at ``soc`` percent of the 10 kWh battery."""
    return [{**r, "soc_start_kwh": soc / 10.0} for r in rows]


def test_active_raise_grid_equals_the_real_gate(monkeypatch) -> None:
    # SoC 50.9/53 around a level of 50: inside and outside the hysteresis band;
    # SoC 45: the SoC cap lowers the level; SoC 60 before a charge: the
    # remembered level is kept.
    seen = set()
    grid = itertools.product(
        [0, 3],
        [(50, 50), (60, 50), (50, 70)],
        [45.0, 50.0, 50.9, 53.0, 60.0],
        ["protects", "charge_ahead", "none"],
    )
    for used, (level, target), soc, shape in grid:
        rows = _with_soc(_rows(4, shape), soc)
        coord, writer = _real_gate(
            monkeypatch,
            rows,
            used,
            0.5,
            None,
            False,
            soc=soc,
            raised=(level, target, 2),
        )
        real = dict(writer._real.hold_skips_today)
        shadow = coord.write_feasibility_shadow
        case = (used, level, target, soc, shape)
        assert shadow["infeasible_by_reason"] == real, case
        live_soc = coord._read_soc_percent()
        live_target = math.floor(live_soc)
        if live_target > target and mod.charge_before_discharge(rows, START):
            live_target = target
        needs = br.financial_level_needs_write(level, live_target, live_soc)
        assert shadow["writes_needed"] == int(needs and not real), case
        seen.add((needs, bool(real), live_target != math.floor(live_soc)))
    # Covered, written, refused and remembered-level cases all occur.
    assert {(False, False, False), (True, False, False)} <= seen
    assert {(True, True, False), (False, False, True)} <= seen


def _plan_hold(hours=0.0, soc=50.0, **kw):
    return PlannedHold(T0 + hours * 3600, 4 * Q, 0.5, None, start_soc_pct=soc, **kw)


def _assess(holds, raised, used=3):
    return assess(holds, [], used, AssessConfig(now_ts=T0, active_raise=raised))


def test_covered_hold_is_feasible_on_a_spent_budget() -> None:
    out = _assess([_plan_hold()], wf.ActiveRaise(50, T0 + 3600, 50), used=4)
    assert (out.feasible, out.writes_needed) == (True, 0)


@pytest.mark.parametrize(
    ("hold", "raised"),
    [
        # At the end of the raise, after it, or without one.
        (_plan_hold(1.0), wf.ActiveRaise(50, T0 + 3600, 50)),
        (_plan_hold(2.0), wf.ActiveRaise(50, T0 + 3600, 50)),
        (_plan_hold(), None),
        # Unknown SoC never counts as covered.
        (_plan_hold(soc=None), wf.ActiveRaise(50, T0 + 3600, 50)),
        # The level rule asks for a write: higher without a charge, or capped.
        (_plan_hold(soc=60.0), wf.ActiveRaise(50, T0 + 3600, 50)),
        (_plan_hold(soc=40.0), wf.ActiveRaise(50, T0 + 3600, 50)),
        (_plan_hold(soc=40.0, charge_follows=True), wf.ActiveRaise(50, T0 + 3600, 50)),
    ],
)
def test_uncovered_hold_is_a_new_write(hold, raised) -> None:
    out = _assess([hold], raised, used=0)
    assert (out.feasible, out.writes_needed) == (True, 1)
    assert _assess([hold], raised).verdicts[0].reason == wf.REASON_BUDGET_SPENT


def test_higher_target_before_a_charge_needs_no_write() -> None:
    raised = wf.ActiveRaise(50, T0 + 6 * 3600, 50)
    holds = [_plan_hold(h, soc=60.0 + h, charge_follows=True) for h in (1.0, 3.0)]
    out = _assess(holds, raised, used=4)
    assert (out.feasible, out.writes_needed) == (True, 0)


def test_accepted_write_becomes_the_raise_until_the_discharge() -> None:
    first = _plan_hold(0.0, discharge_ts=T0 + 4 * 3600)
    covered = _plan_hold(2.0, discharge_ts=T0 + 4 * 3600)
    after = _plan_hold(5.0)
    out = _assess([first, covered, after], None, used=0)
    assert (out.feasible, out.writes_needed) == (True, 2)


def test_new_raise_ends_at_the_writers_maximum() -> None:
    cap_h = br.FINANCIAL_MAX_RAISE_S / 3600
    holds = [_plan_hold(0.0), _plan_hold(cap_h - 0.25), _plan_hold(cap_h)]
    assert _assess(holds, None, used=0).writes_needed == 2


def test_refused_hold_releases_the_raise() -> None:
    raised = wf.ActiveRaise(50, T0 + 6 * 3600, 50)
    holds = [_plan_hold(1.0, soc=60.0), _plan_hold(3.0)]
    out = _assess(holds, raised)
    assert [v.reason for v in out.verdicts] == [wf.REASON_BUDGET_SPENT] * 2


def _row(m, action, kw):
    return {
        "start": (START + timedelta(minutes=m)).isoformat(),
        "action": action,
        "battery_kw": kw,
    }


def test_active_raise_ends_at_the_first_value_discharge() -> None:
    rows = [_row(0, "hold", 0.0), _row(15, "discharge", -3.0), _row(30, "hold", 0.0)]
    until = T0 + 3600
    assert wf.active_raise(rows, START, 50, 50, until).until_ts == T0 + 900
    assert wf.active_raise(rows[:1], START, 50, 50, until).until_ts == until
    # A discharge running now ends it; a finished one does not.
    later = START + timedelta(minutes=20)
    assert wf.active_raise(rows, later, 50, 50, until) is None
    done = START + timedelta(minutes=30)
    assert wf.active_raise(rows, done, 50, 50, until).until_ts == until
    # No level, no end or an end in the past: no raise.
    assert wf.active_raise(rows, START, None, 50, until) is None
    assert wf.active_raise(rows, START, 50, 50, None) is None
    assert wf.active_raise(rows[:1], START, 50, 50, T0) is None


def test_hold_after_a_value_discharge_is_a_new_write() -> None:
    rows = _with_soc(
        [
            _row(0, "hold", 0.0),
            _row(15, "discharge", -3.0),
            _row(30, "hold", 0.0),
            _row(45, "hold", 0.0),
        ],
        50.0,
    )
    holds, charges = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None, 10.0
    )
    raised = wf.active_raise(rows, START, 50, 50, T0 + 6 * 3600)
    out = assess(holds, charges, 4, AssessConfig(now_ts=T0, active_raise=raised))
    assert [v.feasible for v in out.verdicts] == [True, False]


@pytest.mark.parametrize("capacity", [None, 0.0, -1.0])
def test_unknown_capacity_needs_a_write(capacity) -> None:
    rows = _with_soc(_rows(4, "none"), 50.0)
    holds, _ = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None, capacity
    )
    assert [h.start_soc_pct for h in holds] == [None]


def test_start_soc_is_that_of_the_row_covering_now() -> None:
    rows = _rows(4, "none")
    rows = [{**r, "soc_start_kwh": 4.0 + i} for i, r in enumerate(rows)]
    now = START + timedelta(minutes=20)
    holds, _ = holds_from_rows(rows, now, START + timedelta(hours=24), 0.5, None, 10.0)
    assert holds[0].start_soc_pct == 50.0


def _view(actions, soc0):
    """A real plan view: flat hold quarters and grid charge quarters."""
    steps, soc = [], soc0
    for i, action in enumerate(actions):
        charge = 1.0 if action == "charge" else 0.0
        soc += charge
        steps.append(
            SimpleNamespace(
                step=i,
                import_kwh=charge,
                export_kwh=0.0,
                charge_ac_kwh=charge,
                discharge_ac_kwh=0.0,
                pv_used_kwh=0.0,
                grid_charge_kwh=charge,
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=soc,
                stored_energy_value_eur_kwh=0.1,
            )
        )
    n = len(actions)
    return LpPlanView(
        anchor=START,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        import_price=(0.25,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.0,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=soc0,
    )


@pytest.mark.parametrize("remembered", [True, False])
def test_shadow_covers_a_hold_with_coordinator_series_rows(remembered) -> None:
    # Rows exactly as the handover builds them: no limits, so no SoC percent.
    view = _view(["hold"] * 4 + ["charge"], soc0=6.0)
    rows = lp_series_rows(view, None, True)
    assert rows[0]["soc_start_pct"] is None
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = 4
    writer._fin_raised = True
    writer._fin_level = 50
    writer._fin_until_utc = T0 + 2 * 3600
    coord = SimpleNamespace(
        backup_reserve=writer,
        config=SimpleNamespace(hold_value_worthy=False, battery_capacity_kwh=10.0),
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
        _financial_anchor=START if remembered else None,
        _financial_last=(50, START + timedelta(hours=2)),
    )
    mod._shadow_write_feasibility(coord, rows, START)
    out = coord.write_feasibility_shadow
    # SoC 60 above the level of 50: covered only through the remembered level.
    assert out["writes_needed"] == 0
    assert out["feasible"] is remembered
    assert mod.write_budget_infeasible_steps(coord, rows, START) == (
        frozenset() if remembered else frozenset(range(4))
    )
