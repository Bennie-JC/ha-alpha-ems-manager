"""A charge run whose first row is the current quarter is re-anchored, not refused.

After a restart, a fallback recovery or a late first solve the LP can take over more
than ``PLAN_ADMISSION_LOOKBACK_SECONDS`` into a quarter with its first charge row on
that quarter. Admission used to refuse it as ``opened_too_long_ago`` and every later
publication re-affirmed the carried run on its old window, so the charge stayed
unadmitted. The rule under test: such a run is admitted again from the next quarter
boundary, with no pro-rata admission in the current quarter.

The clock is frozen: every instant here is an explicit argument.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    PLAN_ADMISSION_LOOKBACK_SECONDS,
)
from custom_components.alpha_ems_manager.execution import (
    ADMISSION_REANCHORED_NEXT_QUARTER,
    ADMISSION_REFUSALS,
    ADMISSION_REFUSED_OPENED_TOO_LONG_AGO,
    QuarterRow,
    admission_key_of,
    admit,
    affirm,
    affirms,
    carry_forward,
    carry_plan_verbose,
    parse_target,
    reanchored_target,
    run_opened_too_long_ago,
)

from .test_stage_b_controller import raw_target

QUARTER = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
ROWS = 4
ROW_KWH = 0.75
CHARGE = frozenset({EXECUTION_INTENT_GRID_CHARGE})


def row(index: int) -> QuarterRow:
    start = QUARTER + timedelta(minutes=15 * index)
    return QuarterRow(
        start=start,
        end=start + timedelta(minutes=15),
        battery_kwh=ROW_KWH,
        grid_authorised_kwh=ROW_KWH,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=3.0,
    )


def publication(first: int = 0, plan_id: str = "pub-1") -> dict:
    """Return a charge publication whose rows start at quarter ``first``."""
    rows = [row(i) for i in range(first, ROWS)]
    return raw_target(
        plan_id=plan_id,
        window_start=rows[0].start.isoformat(),
        window_end=rows[-1].end.isoformat(),
        issued_at=(QUARTER - timedelta(minutes=1)).isoformat(),
        stale_after=(QUARTER + timedelta(hours=8)).isoformat(),
        quarter_schedule=[r.as_dict() for r in rows],
    )


def target_of(first: int = 0, plan_id: str = "pub-1"):
    parsed = parse_target(publication(first, plan_id))
    assert parsed is not None
    assert parsed.quarter_schedule
    return parsed


def carry(now: datetime, *, current=None, run=None, first: int = 0, frozen=None):
    run = run or admit(target_of(first), now)
    return run, carry_plan_verbose(
        current,
        [publication(first)],
        now,
        run=run,
        frozen_remaining_kwh=frozen,
        executable_intents=CHARGE,
    )


# == AC-1: re-anchored when opened 121 s, 345 s or 880 s ago ==================


@pytest.mark.parametrize("late", [121, 345, 880])
def test_a_row_opened_too_long_ago_is_admitted_from_the_next_boundary(late) -> None:
    now = QUARTER + timedelta(seconds=late)
    _, (plan, refusal) = carry(now)

    assert refusal is None
    assert plan is not None
    assert plan.reanchored is True
    assert plan.starts_at == QUARTER + timedelta(minutes=15)
    assert not plan.has_opened(now)
    assert plan.has_opened(plan.starts_at)
    # Nothing is asked of the current quarter, and the rest is unchanged.
    assert plan.executing_quarter(now) is None
    assert [r.battery_kwh for r in plan.rows] == [ROW_KWH] * (ROWS - 1)
    first = plan.executing_quarter(plan.starts_at)
    assert first is not None
    assert first.battery_target_kwh == pytest.approx(ROW_KWH)
    assert first.quarter_start == QUARTER + timedelta(minutes=15)


@pytest.mark.parametrize("late", [0, 60, 119, PLAN_ADMISSION_LOOKBACK_SECONDS])
def test_a_row_opened_within_the_lookback_is_admitted_as_before(late) -> None:
    now = QUARTER + timedelta(seconds=late)
    _, (plan, refusal) = carry(now)

    assert refusal is None
    assert plan is not None
    assert plan.reanchored is False
    assert plan.starts_at == QUARTER
    assert len(plan.rows) == ROWS


def test_a_schedule_with_nothing_after_the_open_row_is_still_refused() -> None:
    now = QUARTER + timedelta(seconds=345 + 15 * 60 * (ROWS - 1))
    _, (plan, refusal) = carry(now)
    # Every row is spent or open: there is nothing to re-anchor.
    assert plan is None
    assert refusal is not None


def test_a_gap_after_the_open_row_is_not_stretched_across() -> None:
    gap = [row(0), row(2), row(3)]
    parsed = parse_target(
        raw_target(
            quarter_schedule=[r.as_dict() for r in gap],
            window_start=gap[0].start.isoformat(),
            window_end=gap[-1].end.isoformat(),
        )
    )
    assert parsed is not None
    assert reanchored_target(parsed, QUARTER + timedelta(seconds=345)) is None


def test_the_reanchored_target_keeps_intent_and_energy() -> None:
    target = target_of()
    moved = reanchored_target(target, QUARTER + timedelta(seconds=345))
    assert moved is not None
    assert moved.intent == target.intent
    assert moved.battery_target_kwh == target.battery_target_kwh
    assert moved.window_start == QUARTER + timedelta(minutes=15)
    assert moved.window_end == target.window_end


# == AC-2: the carried run is not re-affirmed on its old window ================


def test_a_run_admitted_too_late_is_not_re_affirmed() -> None:
    late = QUARTER + timedelta(seconds=345)
    run = admit(target_of(), late)
    assert run_opened_too_long_ago(run)
    # The next publication rolls forward and overlaps the old window.
    published = parse_target(publication(first=1, plan_id="pub-2"))
    assert published is not None
    assert affirms(run, published) is False

    outcome = carry_forward(
        run, [publication(first=1, plan_id="pub-2")], late + timedelta(minutes=1)
    )
    assert outcome.affirmed is False
    assert outcome.carried is None


def test_the_next_publication_replaces_it_and_a_write_follows_within_a_quarter() -> (
    None
):
    late = QUARTER + timedelta(seconds=345)
    old = admit(target_of(), late)
    refresh = late + timedelta(minutes=1)
    outcome = carry_forward(
        old, [publication(first=1, plan_id="pub-2")], refresh, executable_intents=CHARGE
    )
    assert outcome.carried is None

    # The following refresh admits the replacement one interval ahead.
    next_refresh = refresh + timedelta(minutes=1)
    replacement = carry_forward(
        None,
        [publication(first=1, plan_id="pub-2")],
        next_refresh,
        executable_intents=CHARGE,
    )
    assert replacement.carried is not None
    assert not run_opened_too_long_ago(replacement.carried)
    plan, refusal = carry_plan_verbose(
        None,
        [publication(first=1, plan_id="pub-2")],
        next_refresh,
        run=replacement.carried,
        executable_intents=CHARGE,
    )
    assert refusal is None and plan is not None
    assert plan.starts_at - late <= timedelta(minutes=15)


def test_a_normally_admitted_run_is_still_affirmed() -> None:
    run = admit(target_of(first=1), QUARTER + timedelta(minutes=10))
    assert not run_opened_too_long_ago(run)
    published = parse_target(publication(first=1))
    assert published is not None
    assert affirms(run, published) is True


def test_a_run_survives_a_restart_with_the_same_verdict() -> None:
    from custom_components.alpha_ems_manager.execution import (
        carried_from_record,
        target_as_published,
    )

    run = admit(target_of(), QUARTER + timedelta(seconds=345))
    record = {
        "run_id": run.run_id,
        "plan_id": run.plan_id,
        "revision": run.revision,
        "target": target_as_published(run.target),
        "admitted_at": run.admitted_at.isoformat(),
        "affirmed_at": run.affirmed_at.isoformat(),
        "stale_after": run.stale_after.isoformat(),
    }
    restored = carried_from_record(record)
    assert restored is not None
    assert run_opened_too_long_ago(restored)


def test_affirming_never_extends_the_old_window() -> None:
    run = admit(target_of(), QUARTER + timedelta(seconds=345))
    published = parse_target(publication(first=1, plan_id="pub-2"))
    assert published is not None
    again = affirm(run, published, QUARTER + timedelta(seconds=400))
    assert again.target.window_start == QUARTER
    assert again.admitted_at == run.admitted_at


# == AC-3: a restart just before, and inside, a planned-charge quarter =========


@pytest.mark.parametrize("seconds_into", [-300, -30, 60, 345, 880])
def test_a_restart_around_a_planned_charge_gets_a_write_quarter(seconds_into) -> None:
    planned = QUARTER + timedelta(minutes=15)
    restart = planned + timedelta(seconds=seconds_into)
    first = 1
    run = admit(target_of(first), restart)
    plan, refusal = carry_plan_verbose(
        None,
        [publication(first)],
        restart,
        run=run,
        executable_intents=CHARGE,
    )
    assert refusal is None and plan is not None
    if seconds_into <= PLAN_ADMISSION_LOOKBACK_SECONDS:
        assert plan.starts_at == planned
        assert not plan.reanchored
    else:
        assert plan.reanchored
        assert plan.starts_at == planned + timedelta(minutes=15)
    # The first admissible quarter is never more than one interval away.
    assert plan.starts_at - restart <= timedelta(minutes=15) + timedelta(
        seconds=PLAN_ADMISSION_LOOKBACK_SECONDS
    )


# == AC-4: one write per quarter, delivered energy is not asked for again ======


def test_the_admission_key_latch_is_per_quarter() -> None:
    now = QUARTER + timedelta(seconds=345)
    run, (plan, _) = carry(now)
    assert plan is not None
    assert plan.admission_key == admission_key_of(plan.plan_id, now)

    # The same publication re-derived keeps the admitted instant, hence the key.
    later = now + timedelta(minutes=2)
    _, (again, refusal) = carry(later, current=plan, run=run)
    assert refusal is None
    assert again is plan
    assert again.admission_key == plan.admission_key

    # An abandoned attempt (the latch) names this key and nothing else.
    other = admission_key_of(plan.plan_id, now + timedelta(minutes=15))
    assert other != plan.admission_key


def test_the_open_quarter_never_executes_before_the_boundary() -> None:
    now = QUARTER + timedelta(seconds=345)
    _, (plan, _) = carry(now)
    assert plan is not None
    for second in (0, 345, 899):
        assert plan.executing_quarter(QUARTER + timedelta(seconds=second)) is None
    assert plan.executing_quarter(QUARTER + timedelta(seconds=900)) is not None


def test_delivered_energy_is_frozen_into_the_reanchored_plan() -> None:
    now = QUARTER + timedelta(seconds=345)
    _, (plan, _) = carry(now, frozen=0.5)
    assert plan is not None
    assert plan.frozen_remaining_at_admission_kwh == pytest.approx(0.5)
    first = plan.executing_quarter(plan.starts_at)
    assert first is not None
    # Never more than what is left of the run's budget.
    assert first.battery_allowance_kwh() <= 0.5 + 1e-9
    assert plan.remaining_battery_authority_kwh(plan.starts_at) <= 0.5 * (ROWS - 1)


# == AC-5: the outcome is a diagnostics word, not a refusal ====================


def test_the_outcome_is_not_a_refusal() -> None:
    assert ADMISSION_REANCHORED_NEXT_QUARTER == "reanchored_next_quarter"
    assert ADMISSION_REANCHORED_NEXT_QUARTER not in ADMISSION_REFUSALS
    assert ADMISSION_REFUSED_OPENED_TOO_LONG_AGO in ADMISSION_REFUSALS


def test_the_reanchored_plan_publishes_its_flag() -> None:
    _, (plan, _) = carry(QUARTER + timedelta(seconds=345))
    assert plan is not None
    assert plan.as_dict()["reanchored"] is True
    _, (normal, _) = carry(QUARTER)
    assert normal is not None
    assert normal.as_dict()["reanchored"] is False


# == AC-6: an unchanged refusal for the other clauses ==========================


def test_a_spent_schedule_is_still_refused_as_spent() -> None:
    now = QUARTER + timedelta(hours=2)
    _, (plan, refusal) = carry(now)
    assert plan is None
    assert refusal == "schedule_already_spent"
