"""Pure splice_plan: a newer publication replaces the schedule from the boundary."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.alpha_ems_manager.const import EXECUTION_INTENT_GRID_CHARGE
from custom_components.alpha_ems_manager.ems.execution.translate import (
    NO_CHARGE,
    OTHER_INTENT,
)
from custom_components.alpha_ems_manager.execution import (
    AdmittedPlan,
    QuarterRow,
    splice_plan,
)

T0 = datetime(2027, 1, 5, 16, 45, tzinfo=UTC)  # 17:45 CET


def q(i: int, kwh: float = 1.0, reason: str | None = None) -> QuarterRow:
    start = T0 + timedelta(minutes=15 * i)
    return QuarterRow(
        start=start,
        end=start + timedelta(minutes=15),
        battery_kwh=kwh,
        grid_authorised_kwh=kwh,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=kwh * 4,
        not_executable=reason,
    )


def plan(rows, plan_id="old", run_id="run-1") -> AdmittedPlan:
    return AdmittedPlan(
        plan_id=plan_id,
        revision=1,
        run_id=run_id,
        intent=EXECUTION_INTENT_GRID_CHARGE,
        purpose=EXECUTION_INTENT_GRID_CHARGE,
        admitted_at=T0 - timedelta(minutes=15),
        rows=tuple(rows),
    )


NOW = T0 + timedelta(minutes=20)  # inside quarter 1


def test_open_and_past_rows_frozen_later_rows_replaced_any_plan_id() -> None:
    carried = plan([q(0, 1.0), q(1, 1.0), q(2, 1.0), q(3, 1.0)])
    for pid in ("old", "new"):
        newer = plan([q(1, 9.0), q(2, 5.0), q(3, 6.0), q(4, 7.0)], plan_id=pid)
        out = splice_plan(carried, newer, NOW)
        assert out.rows[:2] == carried.rows[:2]
        assert [r.battery_kwh for r in out.rows[2:]] == [5.0, 6.0, 7.0]
        assert out.rows[1].battery_kwh == 1.0  # open quarter not replaced
        assert out.ends_at == out.rows[-1].end == q(4).end


def test_identity_preserved() -> None:
    carried = plan([q(0), q(1), q(2)])
    out = splice_plan(carried, plan([q(2, 3.0)], plan_id="new", run_id="run-2"), NOW)
    assert (out.run_id, out.plan_id) == ("run-1", "old")
    assert out.admission_key == carried.admission_key


def test_other_intent_and_gaps_become_explicit_hold() -> None:
    carried = plan([q(0), q(1), q(2)])
    pub = [q(2, 0.0, OTHER_INTENT), q(4, 2.0)]  # quarter 3 is a gap
    out = splice_plan(carried, pub, NOW)
    tail = out.rows[2:]
    assert [r.start for r in tail] == [q(2).start, q(3).start, q(4).start]
    assert all(r.not_executable != OTHER_INTENT for r in out.rows)
    assert tail[0].not_executable == NO_CHARGE and tail[1].not_executable == NO_CHARGE
    assert tail[2].executable


def test_same_direction_quarters_no_stop_at_boundary() -> None:
    # 18:30 CET boundary rebuilt: quarters 1 and 2 both charge.
    carried = plan([q(0), q(1)])
    out = splice_plan(carried, plan([q(2, 2.0), q(3, 2.0)]), NOW)
    boundary = q(2).start
    before = out.executing_quarter(boundary - timedelta(seconds=1))
    after = out.executing_quarter(boundary)
    assert before is not None and after is not None
    assert before.quarter_end == after.quarter_start


def test_replacement_in_middle_of_quarter_keeps_open_row() -> None:
    carried = plan([q(0), q(1, 1.0), q(2, 1.0)])
    out = splice_plan(carried, plan([q(1, 8.0), q(2, 8.0)]), NOW)
    assert out.rows[1].battery_kwh == 1.0
    assert out.rows[2].battery_kwh == 8.0


def test_empty_or_earlier_publication_leaves_carried_unchanged() -> None:
    carried = plan([q(0), q(1), q(2)])
    assert splice_plan(carried, [], NOW) is carried
    assert splice_plan(carried, plan([q(0), q(1)]), NOW) is carried


def test_splice_plan_not_called_from_live_code() -> None:
    root = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
    hits = [
        str(p)
        for p in root.rglob("*.py")
        if "splice_plan" in p.read_text(encoding="utf-8") and p.name != "execution.py"
    ]
    assert hits == []
    text = (root / "execution.py").read_text(encoding="utf-8")
    # The definition and its one caller, ``splice_affirmed_plan`` (wired in #4582
    # behind the default-off option ``execution_single_authority``).
    assert text.count("splice_plan(") == 2
    caller = text[text.index("def splice_affirmed_plan(") :]
    assert "spliced = splice_plan(" in caller.split("\n@dataclass")[0]
