"""Write-budget feasibility of the planned holds (#4150)."""

from __future__ import annotations

import ast
import itertools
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


def test_gate_constants_are_unchanged() -> None:
    # Regression pin of the budget the shadow reads (AC-4): no change here.
    assert br.MAX_WRITES_PER_DAY == 6
    assert br.FINANCIAL_MAX_WRITES_PER_DAY == 4
    assert br.MIN_WRITE_INTERVAL_S == 15 * 60.0
    assert br.write_gate_rules().min_quarters == 2
    assert br.financial_plan_slots(False, False) == 3
    assert br.financial_plan_slots(True, False) == 2
    assert br.financial_plan_slots(True, True) == 3
