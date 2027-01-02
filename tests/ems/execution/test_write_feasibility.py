"""Write-budget feasibility of the planned holds (#4150)."""

from __future__ import annotations

import ast
import itertools
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.execution import write_feasibility as wf
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    ActiveRaise,
    AssessConfig,
    PlannedHold,
    assess,
    holds_from_rows,
)
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView, lp_series_rows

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


def _charge_row(kw, import_kw=None, load=None, pv=None):
    row = {
        "start": (START + timedelta(hours=20)).isoformat(),
        "action": "charge",
        "battery_kw": kw,
    }
    if import_kw is not None:
        row.update(import_kw=import_kw, house_load_kw=load, pv_kw=pv)
    return row


def _release_reasons(rows, option=True, day_hold=False):
    """Verdict of a not-worthy hold (3 quarters) on the last plan slot."""
    _h, charges = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None, grid_fed_only=option
    )
    cfg = AssessConfig(
        now_ts=T0,
        release_last_slot_without_night_charge=option,
        day_hold_planned=day_hold,
    )
    # A charge ahead leaves two plan slots, else three: the last one is next.
    used = 1 if charges else 2
    out = assess([_hold(benefit=0.5, quarters=3)], charges, used, cfg)
    return [v.reason for v in out.verdicts]


def test_release_option_off_keeps_the_last_slot_back() -> None:
    assert _release_reasons([], option=False) == [wf.REASON_LAST_SLOT_RESERVED]
    assert _reasons([_hold(quarters=3)], used=2) == [wf.REASON_LAST_SLOT_RESERVED]


def test_release_on_without_a_charge_releases_the_last_slot() -> None:
    assert _release_reasons([]) == [None]


def test_release_on_grid_fed_charge_keeps_the_slot() -> None:
    rows = [_charge_row(5.0, import_kw=5.0, load=0.5, pv=0.0)]
    assert _release_reasons(rows) == [wf.REASON_LAST_SLOT_RESERVED]


def test_release_on_unknown_row_keeps_the_slot() -> None:
    assert _release_reasons([_charge_row(5.0)]) == [wf.REASON_LAST_SLOT_RESERVED]


def test_release_on_pv_fed_charge_releases() -> None:
    rows = [_charge_row(5.0, import_kw=0.0, load=0.5, pv=6.0)]
    assert _release_reasons(rows) == [None]
    # Option off: the same PV-fed charge still counts as a charge ahead.
    assert _release_reasons(rows, option=False) == [wf.REASON_LAST_SLOT_RESERVED]


def test_release_on_day_hold_planned_keeps_the_slot() -> None:
    assert _release_reasons([], day_hold=True) == [wf.REASON_LAST_SLOT_RESERVED]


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


def _real_gate(monkeypatch, rows, used, benefit, value, worthy_opt):
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = used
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
        _record_hold_gate_decision=lambda *a, **k: None,
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: 50.0,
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


def test_gate_constants_are_unchanged(default_budget) -> None:
    # Regression pin of the budget the shadow reads (AC-4): no change here.
    assert br.MAX_WRITES_PER_DAY == 6
    assert br.FINANCIAL_MAX_WRITES_PER_DAY == 16
    assert br.MIN_WRITE_INTERVAL_S == 15 * 60.0
    assert br.write_gate_rules().min_quarters == 2
    assert br.financial_plan_slots(False, False) == 15
    assert br.financial_plan_slots(True, False) == 14
    assert br.financial_plan_slots(True, True) == 15


# -- a hold the active raise already covers costs no write (#4395) ----------

SPENT = 4  # the financial daily cap: no slot is left
RAISE_END = T0 + 6 * 3600.0


def _raise(level=50, remembered=None, until=RAISE_END):
    return ActiveRaise(level, until, remembered)


def _soc_hold(soc, i=0, **kw):
    return PlannedHold(
        T0 + i * 3600.0,
        4 * Q,
        0.5,
        None,
        soc_pct=soc,
        until_ts=T0 + 8 * 3600.0,
        **kw,
    )


def _assess_raise(holds, raise_, used=SPENT, charges=(), between_charges=False):
    # ``between_charges`` is the #5058 option; the helper defaults it off so the
    # remembered-level rule of these cases (AC-4/AC-5) is exercised unchanged.
    return assess(
        holds,
        list(charges),
        used,
        AssessConfig(
            now_ts=T0, active_raise=raise_, hold_between_charges=between_charges
        ),
    )


def test_covered_hold_is_feasible_and_needs_no_write_with_a_spent_budget() -> None:
    # AC-2: level 50 in place, hold at 51 % (inside the hysteresis band).
    out = _assess_raise([_soc_hold(51.0)], _raise())
    assert out.feasible and out.writes_needed == 0
    assert out.verdicts[0].reason is None
    # The same hold without the raise is refused: the budget is spent.
    bare = _assess_raise([_soc_hold(51.0)], None)
    assert [v.reason for v in bare.verdicts] == [wf.REASON_BUDGET_SPENT]
    assert bare.writes_needed == 0


def test_covered_hold_does_not_move_the_write_counters() -> None:
    out = _assess_raise([_soc_hold(51.0), _soc_hold(50.0, 1)], _raise(), used=2)
    assert out.writes_needed == 0 and out.writes_used_today == 2


def test_hold_after_the_end_of_the_raise_is_a_new_write() -> None:
    # AC-3: the raise ends before the hold starts.
    late = _soc_hold(51.0, 7)
    out = _assess_raise([late], _raise())
    assert [v.reason for v in out.verdicts] == [wf.REASON_BUDGET_SPENT]
    # Starting exactly at the end of the raise is not covered either.
    edge = replace(_soc_hold(51.0), start_ts=RAISE_END)
    assert not _assess_raise([edge], _raise()).feasible


def test_hold_after_a_value_discharge_is_a_new_write() -> None:
    # AC-3
    held = _soc_hold(51.0, 2, discharge_before=True)
    out = _assess_raise([held], _raise())
    assert [v.reason for v in out.verdicts] == [wf.REASON_BUDGET_SPENT]


@pytest.mark.parametrize(
    ("raised", "soc", "needs_write"),
    [
        (50, 51.0, False),  # inside the hysteresis band
        (50, 52.0, True),  # at the band: a change
        (50, 49.0, True),  # the SoC cap (49) lowers the level
        (50, 60.0, True),  # a raise above the band
        (50, 44.0, True),  # the SoC cap lowers the level
        (50, 40.0, True),  # a large drop
    ],
)
def test_level_rule_decides_whether_a_hold_needs_a_write(
    raised, soc, needs_write
) -> None:
    # AC-4: the writer's rule, no remembered level involved.
    out = _assess_raise([_soc_hold(soc)], _raise(raised))
    assert out.feasible is (not needs_write)
    assert br.financial_level_needs_write(raised, int(soc), soc) is needs_write


def test_unknown_soc_or_level_needs_a_write() -> None:
    # The risk case: never too optimistic.
    assert not _assess_raise([_soc_hold(None)], _raise()).feasible
    assert not _assess_raise([_soc_hold(float("nan"))], _raise()).feasible
    assert not _assess_raise([_soc_hold(51.0)], None).feasible


def test_remembered_level_covers_a_higher_target_while_a_charge_follows() -> None:
    # AC-5: target 70 > remembered 50, another charge follows: no write.
    covered = _soc_hold(70.0, charge_follows=True)
    assert _assess_raise([covered], _raise(50, 50.0)).feasible
    # No charge follows: the higher target is a new write.
    plain = _soc_hold(70.0, charge_follows=False)
    assert not _assess_raise([plain], _raise(50, 50.0)).feasible
    # A remembered target below the level: a small lowering inside the SoC cap
    # is ignored by the writer, so it is no write either.
    assert _assess_raise([covered], _raise(50, 48.0)).feasible
    assert not _assess_raise([covered], _raise(50, 40.0)).feasible
    # Without a remembered target the rule does not apply.
    assert not _assess_raise([covered], _raise(50, None)).feasible


def test_hold_between_charges_writes_the_held_soc_like_the_live_gate() -> None:
    # #5058 (option on, default): a hold of two quarters or more above the
    # remembered level is a write; a single quarter keeps the remembered level.
    long_hold = _soc_hold(70.0, charge_follows=True)  # four quarters
    assert not _assess_raise(
        [long_hold], _raise(50, 50.0), between_charges=True
    ).feasible
    short = PlannedHold(
        T0, Q, 0.5, None, soc_pct=70.0, until_ts=T0 + 8 * 3600.0, charge_follows=True
    )
    assert _assess_raise([short], _raise(50, 50.0), between_charges=True).feasible


def test_remembered_level_still_meets_the_soc_cap() -> None:
    # AC-4/AC-5: remembered 50 kept, but the SoC fell to 44: the cap needs a write.
    held = _soc_hold(44.0, charge_follows=True)
    assert not _assess_raise([held], _raise(50, 50.0)).feasible


def test_an_accepted_write_becomes_the_raised_level_of_later_holds() -> None:
    # No raise in place: the first hold writes level 60, the second one (inside
    # the new raise, same level) is covered.
    first = _soc_hold(60.0)
    second = _soc_hold(61.0, 1)
    out = _assess_raise([first, second], None, used=0)
    assert out.writes_needed == 1 and out.feasible


def test_a_refused_hold_leaves_the_raise_in_place() -> None:
    refused = _soc_hold(80.0)  # needs a write, budget spent
    covered = _soc_hold(50.0, 1)
    out = _assess_raise([refused, covered], _raise(50))
    assert [v.reason for v in out.verdicts] == [wf.REASON_BUDGET_SPENT, None]


# -- equivalence with the real gate while a raise is active ------------------


def _raised_gate(monkeypatch, rows, soc, level, remembered):
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = SPENT
    writer._fin_raised = True
    writer._fin_level = level
    writer._fin_target = float(level)
    writer._fin_until_utc = T0 + 6 * 3600.0
    monkeypatch.setattr(mod, "lp_series_rows", lambda *a, **k: rows)
    coord = SimpleNamespace(
        control_mode=CONTROL_MODE_ACTIVE,
        config=SimpleNamespace(
            control_execution_enabled=True,
            hold_value_worthy=False,
            allow_grid_charging=True,
            battery_capacity_kwh=10.0,
        ),
        _outage_gate_open=lambda: False,
        _record_hold_gate_decision=lambda *a, **k: None,
        lp_plan_view=lambda: None,
        _read_soc_percent=lambda: soc,
        _reserve_percent_now=lambda: 10.0,
        backup_reserve=writer,
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
        _dispatch_gap_records=[],
        _financial_anchor=START,
        _financial_last=(
            None if remembered is None else (remembered, START + timedelta(hours=6))
        ),
    )
    mod.AlphaEmsCoordinator._financial_reserve_handover.__get__(coord)(START)
    return coord, writer


RAISED_GRID = list(
    itertools.product(
        [40, 50, 60],  # raised level
        [38.0, 44.0, 49.0, 50.0, 51.0, 52.0, 55.0, 62.0, 75.0],  # SoC
        [None, 40.0, 48.0, 50.0, 60.0],  # remembered target
        ["protects", "charge_ahead", "none"],
    )
)


def test_assess_equals_the_real_gate_with_an_active_raise(monkeypatch) -> None:
    covered = needed = 0
    for level, soc, remembered, shape in RAISED_GRID:
        rows = _rows(4, shape)
        for row in rows:  # rows as the coordinator gets them: no percentage
            row["soc_start_kwh"] = soc / 10.0
        coord, writer = _raised_gate(monkeypatch, rows, soc, level, remembered)
        real = dict(writer._real.hold_skips_today)
        shadow = coord.write_feasibility_shadow
        case = (level, soc, remembered, shape)
        assert shadow is not None, case
        assert shadow["infeasible_by_reason"] == real, case
        assert shadow["feasible"] is (not real), case
        covered += not real
        needed += bool(real)
    # Both outcomes are exercised, including the remembered-level case.
    assert covered > 20 and needed > 20


# -- rows exactly as the coordinator builds them (limits=None) (AC-8) --------


def _plan_view(soc_kwh):
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=soc_kwh,
            stored_energy_value_eur_kwh=0.1,
        )
        for i in range(8)
    )
    return LpPlanView(
        anchor=START,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * 8,
        pv_kwh=[0.0] * 8,
        import_price=[0.25] * 8,
        export_price=[0.05] * 8,
        soc0_kwh=soc_kwh,
    )


def test_covered_hold_is_recognised_in_real_lp_series_rows_without_limits() -> None:
    rows = lp_series_rows(_plan_view(5.1), None)  # as the coordinator calls it
    assert rows[0]["soc_start_pct"] is None and rows[0]["soc_start_kwh"] == 5.1
    assert rows[0]["action"] == "hold"
    holds, charges = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None, 10.0
    )
    assert holds and holds[0].soc_pct == pytest.approx(51.0)
    out = assess(
        holds,
        charges,
        SPENT,
        AssessConfig(now_ts=T0, active_raise=_raise(50, 50.0)),
    )
    assert out.feasible and out.writes_needed == 0
    # Without the battery capacity the SoC is unknown: a write is needed.
    blind, _ = holds_from_rows(rows, START, START + timedelta(hours=24), 0.5, None)
    assert blind[0].soc_pct is None
    assert not assess(
        blind,
        charges,
        SPENT,
        AssessConfig(now_ts=T0, active_raise=_raise(50, 50.0)),
    ).feasible


def test_shadow_uses_the_raise_and_the_capacity_of_the_coordinator() -> None:
    rows = lp_series_rows(_plan_view(5.1), None)
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = SPENT
    writer._fin_raised, writer._fin_level = True, 50
    writer._fin_until_utc = RAISE_END
    coord = SimpleNamespace(
        backup_reserve=writer,
        config=SimpleNamespace(hold_value_worthy=False, battery_capacity_kwh=10.0),
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
        _financial_last=(50, START + timedelta(hours=6)),
    )
    mod._shadow_write_feasibility(coord, rows, START)
    assert coord.write_feasibility_shadow["feasible"] is True
    assert coord.write_feasibility_shadow["writes_needed"] == 0
    # Mutation guard: without the raise the same plan is refused.
    writer._fin_raised = False
    mod._shadow_write_feasibility(coord, rows, START)
    assert coord.write_feasibility_shadow["infeasible_by_reason"] == {
        wf.REASON_BUDGET_SPENT: 1
    }


def test_pre_pass_rows_with_start_energy_do_not_forbid_a_covered_hold() -> None:
    rows = [
        {
            "start": (START + timedelta(minutes=15 * i)).isoformat(),
            "action": "hold",
            "battery_kw": 0.0,
            "soc_start_kwh": 5.1,
        }
        for i in range(4)
    ]
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = SPENT
    writer._fin_raised, writer._fin_level = True, 50
    writer._fin_until_utc = RAISE_END
    coord = SimpleNamespace(
        backup_reserve=writer,
        config=SimpleNamespace(hold_value_worthy=False, battery_capacity_kwh=10.0),
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
        _financial_last=(50, START + timedelta(hours=6)),
    )
    assert mod.write_budget_infeasible_steps(coord, rows, START) == frozenset()
    writer._fin_raised = False
    assert mod.write_budget_infeasible_steps(coord, rows, START) == {0, 1, 2, 3}


def test_the_level_rule_lives_in_backup_reserve_and_the_writer_uses_it() -> None:
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._fin_raised, writer._fin_level = True, 50
    for target, soc in [(51, 51.0), (60, 60.0), (44, 44.0), (70, 52.0)]:
        assert writer.financial_target_needs_write(
            target, soc
        ) is br.financial_level_needs_write(50, target, soc)
    assert writer.financial_raised_until_ts is None
    writer._fin_until_utc = RAISE_END
    assert writer.financial_raised_until_ts == RAISE_END
    writer._fin_raised = False
    assert writer.financial_raised_until_ts is None


def test_pessimistic_count_is_reproduced_without_the_raise(monkeypatch) -> None:
    # AC-1: the live gate records no skip for a covered hold (level 50 in place,
    # SoC 51, budget spent), while a replay that does not know the raise counted
    # a write and refused it as ``hold_budget_spent``.
    rows = _rows(4, "none")
    for row in rows:
        row["soc_start_kwh"] = 5.1
    coord, writer = _raised_gate(monkeypatch, rows, 51.0, 50, 50.0)
    assert dict(writer._real.hold_skips_today) == {}
    assert coord.write_feasibility_shadow["feasible"] is True
    holds, charges = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None, 10.0
    )
    blind = assess(holds, charges, SPENT, AssessConfig(now_ts=T0))
    assert [v.reason for v in blind.verdicts] == [wf.REASON_BUDGET_SPENT]


# -- estimated lost value per unprotected hold (#4688, #4689) ------------------


def _nine_hold_view():
    """Nine cycles of 3 hold quarters and 1 value discharge, different spreads."""
    steps = []
    soc = 20.0
    for i in range(36):
        discharge = 0.5 if i % 4 == 3 else 0.0
        soc -= discharge
        steps.append(
            SimpleNamespace(
                step=i,
                import_kwh=0.0,
                export_kwh=0.0,
                charge_ac_kwh=0.0,
                discharge_ac_kwh=discharge,
                pv_used_kwh=0.0,
                grid_charge_kwh=0.0,
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=soc,
                stored_energy_value_eur_kwh=0.1,
            )
        )
    load = [0.3 + 0.1 * (i // 4) for i in range(36)]  # kWh per quarter
    price = [0.30 + 0.02 * (i // 4) if i % 4 == 3 else 0.10 for i in range(36)]
    return LpPlanView(
        anchor=START,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        load_kwh=load,
        pv_kwh=[0.0] * 36,
        import_price=price,
        export_price=[0.05] * 36,
        soc0_kwh=20.0,
    )


def _expected_lost(k: int) -> float:
    energy = 3 * (0.3 + 0.1 * k)  # kWh over the three hold quarters
    # SoC at the hold start minus the plan floor (SoC start of the last row).
    headroom = (20.0 - 0.5 * k) - (20.0 - 4.0)
    spread = (0.30 + 0.02 * k) - 0.10
    return round(min(energy, headroom) * spread, 4)


def test_nine_holds_with_two_writes_left_flag_each_unprotected_hold() -> None:
    rows = lp_series_rows(_nine_hold_view(), None)  # real lp_series_rows output
    holds, charges = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None
    )
    assert len(holds) == 9
    # Hand-computed per-hold figures, each different from the last.
    expected = [_expected_lost(k) for k in range(9)]
    assert [h.lost_value_eur for h in holds] == pytest.approx(expected)
    assert len(set(expected)) > 3
    # 3 plan slots a day (4 minus the restore slot): one used leaves two.
    out = assess(holds, charges, 1, AssessConfig(now_ts=T0)).to_dict()
    assert out["holds_planned"] == 9
    infeasible = out["infeasible"]
    assert out["infeasible_total"] == len(infeasible)
    # The first hold takes the write; the last slot stays reserved for a worthy
    # hold, so the other eight are flagged.
    assert len(infeasible) == 8
    assert out["infeasible_total"] == 8
    assert {e["reason"] for e in infeasible} == {wf.REASON_LAST_SLOT_RESERVED}
    assert [e["start_ts"] for e in infeasible] == [h.start_ts for h in holds[1:]]
    by_start = {h.start_ts: e for h, e in zip(holds, expected, strict=True)}
    for entry in infeasible:
        assert isinstance(entry["lost_value_eur"], float)
        assert entry["lost_value_eur"] == pytest.approx(by_start[entry["start_ts"]])
        assert entry["estimate_basis"] == wf.ESTIMATE_BASIS
    assert len({e["lost_value_eur"] for e in infeasible}) >= 2
    assert out["lost_value_eur_total"] == pytest.approx(
        sum(e["lost_value_eur"] for e in infeasible), abs=1e-4
    )
    assert out["writes_needed"] == 1


def test_plan_without_holds_has_an_empty_result_and_zero_total() -> None:
    out = assess([], [], 0, AssessConfig(now_ts=T0)).to_dict()
    assert out["holds_planned"] == 0
    assert out["infeasible"] == []
    assert out["infeasible_total"] == 0
    assert out["lost_value_eur_total"] == 0.0
    assert out["feasible"] is True


def _row(i, action, kw, soc, load=1.0, price=0.1):
    return {
        "start": (START + timedelta(minutes=15 * i)).isoformat(),
        "action": action,
        "battery_kw": kw,
        "soc_start_kwh": soc,
        "house_load_kw": load,
        "import_price": price,
    }


def _lost(rows, eta=None):
    holds, _ = holds_from_rows(
        rows, START, START + timedelta(hours=24), 0.5, None, None, eta
    )
    return holds[0].lost_value_eur


def test_lost_value_formula_and_missing_inputs() -> None:
    def plan():
        return [
            _row(0, "hold", 0.0, 5.0, load=2.0),
            _row(1, "hold", 0.0, 5.0, load=2.0),
            _row(2, "self_consume", -4.0, 5.0, price=0.30),
            _row(3, "self_consume", -4.0, 3.0, price=0.30),
        ]

    # energy 1.0 kWh, headroom 5 - 3 = 2: 1.0 * (0.30 * 0.9 - 0.1)
    assert _lost(plan(), 0.9) == pytest.approx(0.17)
    assert _lost(plan()) == pytest.approx(0.2)
    # Not above the price now: 0.0, not None.
    assert _lost(plan(), 0.3) == 0.0
    for key, row in (
        ("soc_start_kwh", 0),
        ("house_load_kw", 1),
        ("import_price", 0),
    ):
        rows = plan()
        rows[row][key] = None
        assert _lost(rows) is None, key
    assert _lost(plan()[:2]) is None  # no later value discharge


def _reserve_plan():
    # Awkward values: floor 3.1 kWh (last row), hold start 5.3 kWh.
    return [
        _row(0, "hold", 0.0, 5.3, load=2.0, price=0.1049),
        _row(1, "hold", 0.0, 5.3, load=2.0, price=0.1049),
        _row(2, "self_consume", -4.0, 5.3, price=0.3137),
        _row(3, "self_consume", -4.0, 3.1, price=0.3137),
    ]


def _holds(rows, **kw):
    return holds_from_rows(rows, START, START + timedelta(hours=24), 0.5, None, **kw)


def test_lost_value_capped_at_reserve() -> None:
    spread = 0.3137 - 0.1049
    # Plan floor 3.1: headroom 2.2 exceeds the 1.0 kWh house load.
    assert _holds(_reserve_plan())[0][0].lost_value_eur == pytest.approx(
        round(1.0 * spread, 4), abs=1e-9
    )
    # Reserve 4.37 kWh lies above the plan floor: headroom 0.93 kWh.
    capped = _holds(_reserve_plan(), reserve_kwh=4.37)[0][0].lost_value_eur
    assert capped == pytest.approx(round(0.93 * spread, 4), abs=1e-9)
    assert capped < _holds(_reserve_plan())[0][0].lost_value_eur
    # A reserve below the plan floor changes nothing (max of the two).
    assert _holds(_reserve_plan(), reserve_kwh=1.7)[0][0].lost_value_eur == (
        _holds(_reserve_plan())[0][0].lost_value_eur
    )


def test_lost_value_unchanged_without_reserve() -> None:
    assert _holds(_reserve_plan(), reserve_kwh=None) == _holds(_reserve_plan())
    holds, charges = _holds(_reserve_plan(), reserve_kwh=None)
    assert [h.lost_value_eur for h in holds] == [0.2088]
    assert charges == []


def test_lost_value_zero_at_reserve() -> None:
    for reserve in (5.3, 5.31, 7.77):
        holds, _ = _holds(_reserve_plan(), reserve_kwh=reserve)
        assert holds[0].lost_value_eur == 0.0, reserve


def test_reserve_energy_kwh() -> None:
    assert wf.reserve_energy_kwh(13.37, 17) == pytest.approx(13.37 * 17 / 100.0)
    assert wf.reserve_energy_kwh(10.0, 0) == 0.0
    for cap in (None, 0, -5.0, "x", True):
        assert wf.reserve_energy_kwh(cap, 17) is None, cap
    assert wf.reserve_energy_kwh(13.37, None) is None


def _shadow_coord(pct):
    writer = br.BackupReserveWriter(read=None, write=None, settle_s=0)
    writer._real.day = START.date().isoformat()
    writer._real.financial_today = SPENT
    return SimpleNamespace(
        backup_reserve=writer,
        config=SimpleNamespace(hold_value_worthy=False, battery_capacity_kwh=13.37),
        decision_explanation=SimpleNamespace(benefit_eur=0.5),
        holding_benefit=None,
        _reserve_floor_percent=lambda: pct,
    )


def test_shadow_passes_the_reserve_energy_to_holds_from_rows(monkeypatch) -> None:
    seen = []
    real = mod.holds_from_rows

    def spy(*args, **kwargs):
        seen.append(kwargs.get("reserve_kwh", "absent"))
        return real(*args, **kwargs)

    monkeypatch.setattr(mod, "holds_from_rows", spy)
    rows = _reserve_plan()
    coord = _shadow_coord(33)
    mod._shadow_write_feasibility(coord, rows, START)
    assert seen == [pytest.approx(13.37 * 33 / 100.0)]
    # The floor reaches the emitted figure: 4.4121 kWh reserve, 0.8879 headroom.
    spread = 0.3137 - 0.1049
    entry = coord.write_feasibility_shadow["infeasible"][0]
    assert entry["lost_value_eur"] == pytest.approx(
        round((5.3 - 13.37 * 0.33) * spread, 4), abs=1e-9
    )
    # No reserve known (feature off / outage): None, the plan floor stays.
    seen.clear()
    coord = _shadow_coord(None)
    mod._shadow_write_feasibility(coord, rows, START)
    assert seen == [None]
    assert coord.write_feasibility_shadow["infeasible"][0]["lost_value_eur"] == (0.2088)


def test_planner_caller_does_not_pass_the_reserve() -> None:
    src = (
        Path(mod.__file__).parent / "ems" / "planner" / "write_budget.py"
    ).read_text()
    assert "holds_from_rows(" in src
    assert "reserve_kwh" not in src


def _at_risk_holds(*pairs):
    return [
        PlannedHold(
            start_ts=T0 + 3600.0 * k,
            window_s=2 * Q,
            benefit_eur=0.5,
            lost_value_eur=lost,
            at_risk_kwh=kwh,
        )
        for k, (kwh, lost) in enumerate(pairs)
    ]


def _total(holds, budget):
    out = assess(holds, [], SPENT, AssessConfig(now_ts=T0, budget_kwh=budget))
    assert len(out.infeasible) == len(holds)
    return out.to_dict()["lost_value_eur_total"]


def test_lost_value_total_shares_budget() -> None:
    holds = _at_risk_holds((0.2, 0.04), (0.2, 0.04), (0.2, 0.04))
    assert _total(holds, 0.2) == 0.04
    assert _total(holds, None) == pytest.approx(0.12)


def test_lost_value_total_unchanged_without_budget() -> None:
    holds = _at_risk_holds((0.2137, 0.0412), (0.2, 0.0601), (None, 0.0333))
    holds.append(PlannedHold(T0 + 9999.0, 2 * Q, benefit_eur=0.5))  # no estimate
    out = assess(holds, [], SPENT, AssessConfig(now_ts=T0))
    assert out.budget_kwh is None
    assert out.to_dict()["lost_value_eur_total"] == pytest.approx(0.1346, abs=1e-9)
    # Per-hold figures are untouched by a budget.
    budgeted = assess(holds, [], SPENT, AssessConfig(now_ts=T0, budget_kwh=0.01))
    assert [e["lost_value_eur"] for e in budgeted.to_dict()["infeasible"]] == [
        e["lost_value_eur"] for e in out.to_dict()["infeasible"]
    ]


def test_lost_value_total_numeric_budget() -> None:
    holds = _at_risk_holds((0.2, 0.04), (0.2, 0.06))
    assert _total(holds, 0.1) == pytest.approx(0.02, abs=1e-9)
    assert _total(holds, 0.3) == pytest.approx(0.07, abs=1e-9)
    assert _total(holds, 0.0) == 0.0
    # Awkward values: 0.137 kWh at 0.1 EUR/kWh, rest of 0.2531 at 0.3 EUR/kWh.
    awkward = _at_risk_holds((0.137, 0.0137), (0.4, 0.12))
    assert _total(awkward, 0.2531) == pytest.approx(
        round((0.137 * 0.1 + (0.2531 - 0.137) * 0.3) * 1e4) / 1e4, abs=1e-9
    )
    # Start order decides: the later hold is judged after the earlier one.
    assert _total(list(reversed(holds)), 0.1) == pytest.approx(0.02, abs=1e-9)


def test_assess_verdicts_carry_at_risk_only_when_infeasible() -> None:
    holds = _at_risk_holds((0.2, 0.04))
    blocked = assess(holds, [], SPENT, AssessConfig(now_ts=T0)).verdicts[0]
    assert blocked.at_risk_kwh == 0.2
    fits = assess(holds, [], 0, AssessConfig(now_ts=T0)).verdicts[0]
    assert fits.feasible and fits.at_risk_kwh is None


def test_holds_from_rows_sets_at_risk_kwh() -> None:
    holds, _ = _holds(_reserve_plan(), reserve_kwh=4.37)
    assert holds[0].at_risk_kwh == pytest.approx(0.93)
    assert holds[0].lost_value_eur == pytest.approx(0.93 * (0.3137 - 0.1049), abs=1e-4)


def test_energy_above_reserve_kwh() -> None:
    rows = _reserve_plan()
    assert wf.energy_above_reserve_kwh(rows, START, 4.37) == pytest.approx(0.93)
    assert wf.energy_above_reserve_kwh(rows, START, 9.1) == 0.0
    later = START + timedelta(minutes=45)  # covered by the row with 3.1 kWh
    assert wf.energy_above_reserve_kwh(rows, later, 1.1) == pytest.approx(2.0)
    assert wf.energy_above_reserve_kwh(rows, START, None) is None
    assert wf.energy_above_reserve_kwh(rows, START - timedelta(hours=1), 1.0) is None
    blank = _reserve_plan()
    blank[0]["soc_start_kwh"] = None
    assert wf.energy_above_reserve_kwh(blank, START, 1.0) is None
    assert wf.energy_above_reserve_kwh([], START, 1.0) is None


def test_shadow_total_uses_the_energy_above_the_reserve() -> None:
    # Two infeasible holds, 0.5 kWh at risk each; only 0.27 kWh sits above the
    # reserve (13.37 kWh * 33 % = 4.4121 kWh against 4.6821 kWh planned).
    rows = [
        _row(0, "hold", 0.0, 4.6821, load=2.0, price=0.1),
        _row(1, "hold", 0.0, 4.6821, load=0.0, price=0.1),
        _row(2, "self_consume", -4.0, 4.6821, price=0.3),
        _row(3, "hold", 0.0, 4.6821, load=2.0, price=0.1),
        _row(4, "hold", 0.0, 4.6821, load=0.0, price=0.1),
        _row(5, "self_consume", -4.0, 2.0, price=0.3),
    ]
    coord = _shadow_coord(33)
    mod._shadow_write_feasibility(coord, rows, START)
    out = coord.write_feasibility_shadow
    assert out["infeasible_total"] == 2
    plain = sum(e["lost_value_eur"] for e in out["infeasible"])
    above = 4.6821 - 13.37 * 0.33
    assert out["lost_value_eur_total"] == pytest.approx(
        round(above * 0.2 * 1e4) / 1e4, abs=1e-9
    )
    assert out["lost_value_eur_total"] < plain
    # Reserve unknown: no budget, the plain sum stays.
    coord = _shadow_coord(None)
    mod._shadow_write_feasibility(coord, rows, START)
    out = coord.write_feasibility_shadow
    assert out["lost_value_eur_total"] == pytest.approx(
        sum(e["lost_value_eur"] for e in out["infeasible"]), abs=1e-4
    )


@pytest.fixture
def default_budget() -> None:
    """Marker fixture: a test that requests it runs on the shipped budget."""


@pytest.fixture(autouse=True)
def _small_budget(request, monkeypatch) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    if "default_budget" in request.fixturenames:
        return
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
