"""Campaign terminal wording and the withdrawal reason, on the surviving paths.

Ported from the deleted ``test_beta56_campaign_completion.py`` (issue #744): the
decide-level carry verdict, and the Activity line a person reads when a campaign
closes. Both paths are shared by the LP steering, so the tests are unchanged in
substance; only the helpers that lived in deleted modules are local here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager import execution as execution_module
from custom_components.alpha_ems_manager.activity import (
    ActivityState,
    ExecutionView,
    PlannedRun,
    RunContent,
    RunIdentity,
    TerminalView,
    next_activity,
)
from custom_components.alpha_ems_manager.const import (
    ACTIVITY_CATEGORY_ECONOMIC_SELL,
    ECONOMIC_DIRECTION_DISCHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_STOP_NO_BATTERY_PLAN,
    EXECUTION_STOP_PLAN_REPLACED,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_STOP_STALE_PLAN,
    EXECUTION_STOP_WINDOW_ENDED,
    OUTCOME_PARTIAL,
    OUTCOME_SUPERSEDED,
)
from custom_components.alpha_ems_manager.execution import (
    CarriedRun,
    decide,
    parse_target,
)

from .test_stage_b_controller import (
    CLOSES,
    OPENS,
    owned_evidence,
    progress_of,
    raw_target,
)

NOW = datetime(2026, 8, 28, 17, 30, tzinfo=UTC)
QUARTER = timedelta(minutes=15)
CAMPAIGN_END = NOW + 13 * QUARTER
CAMPAIGN_METER_KWH = 2.648

#: The frozen objective, its realised total and the pack's uncapped intake.
LIVE_TARGET_KWH = 15.630
LIVE_REALIZED_KWH = 14.217
LIVE_MEASURED_KWH = 15.648


def sell_run(*, end: datetime = CAMPAIGN_END, meter: float = CAMPAIGN_METER_KWH):
    """Return the campaign as Activity sees it: one run, at the meter boundary."""
    return PlannedRun(
        identity=RunIdentity(direction=ECONOMIC_DIRECTION_DISCHARGE, start_utc=NOW),
        content=RunContent(
            category=ACTIVITY_CATEGORY_ECONOMIC_SELL,
            energy_kwh=meter,
            end_utc=end,
            window="17:30-20:45",
            executable=True,
        ),
    )


def view(
    *,
    realized: float = 0.0,
    running: bool = True,
    activation_confirmed: bool = False,
    terminal: TerminalView | None = None,
) -> ExecutionView:
    """Return Stage B's narrow view of the campaign."""
    return ExecutionView(
        identity=RunIdentity(direction=ECONOMIC_DIRECTION_DISCHARGE, start_utc=NOW),
        end_utc=CAMPAIGN_END,
        running=running,
        executed=True,
        objective_target_kwh=CAMPAIGN_METER_KWH,
        objective_realized_kwh=realized,
        intent=EXECUTION_INTENT_NET_EXPORT,
        stop_reason=None,
        run_id="run-1",
        activation_confirmed=activation_confirmed,
        terminal=terminal,
        campaign_open=terminal is None,
    )


def feed(steps) -> list[tuple[str, str]]:
    """Drive the lifecycle through a sequence, returning the lines it filed."""
    state: ActivityState | None = None
    lines: list[tuple[str, str]] = []
    for moment, runs, execution in steps:
        entry = next_activity(
            previous=state, runs=runs, now=moment, execution=execution
        )
        if entry is not None:
            lines.append((entry.kind, entry.message))
            state = entry.state
        elif state is None:
            state = ActivityState()
    return lines


#: Mid-window on the controller suite's own time base, so ownership evidence and
#: the published target agree without a second set of constants to keep in step.
_ENDING = OPENS + timedelta(minutes=30)


def _decide_at_the_ending_refresh(**overrides):
    """Return the decision for a refresh where a run ended and a target is live.

    The live shape: the charge's admitted window has just closed, the carry
    machine has ended the run and named ``window_ended``, and Stage A's next
    publication is actionable -- so the state machine selects a target and takes
    the branch that used to assert ``plan_replaced``. Ownership is genuinely
    established, because that branch is guarded on it and a decision taken with
    ownership unproven would prove nothing about this fix.
    """
    params = {
        "mode_executes": True,
        "mode_off": False,
        "targets": [raw_target(plan_id="charge-next-window")],
        "now": _ENDING,
        "evidence": owned_evidence(),
        "progress": progress_of(LIVE_REALIZED_KWH),
        # A minted run id: intent, window start *and* admission instant. It can
        # never equal a publication id, which is built from the first two.
        "running_run_id": "9f2c11ab",
        "carried": None,
        "carry_ended": EXECUTION_STOP_WINDOW_ENDED,
    }
    params.update(overrides)
    return decide(**params)


def test_the_branch_under_test_is_actually_reached() -> None:
    """**The guard on the guard.** With ownership unproven this proves nothing.

    The ``plan_replaced`` branch is gated on ``owned``, and every assertion below
    depends on entering it. If the evidence ever stopped establishing ownership,
    the reason would be filled in by ``decide``'s shell instead and the tests
    would pass for the wrong reason -- which is exactly the shape of the two
    hand-built green tests beta.31 shipped.
    """
    from custom_components.alpha_ems_manager.const import OWNERSHIP_OWNED

    assert _decide_at_the_ending_refresh().ownership == OWNERSHIP_OWNED
    # And the machine itself, not the shell, is what names the reason now.
    machine = execution_module._decide(
        mode_executes=True,
        mode_off=False,
        targets=[raw_target(plan_id="charge-next-window")],
        now=_ENDING,
        evidence=owned_evidence(),
        progress=progress_of(LIVE_REALIZED_KWH),
        running_run_id="9f2c11ab",
        carried=None,
        carry_ended=EXECUTION_STOP_WINDOW_ENDED,
    )
    assert machine.stop_reason == EXECUTION_STOP_WINDOW_ENDED


def test_a_run_whose_window_ended_is_not_reported_as_replaced() -> None:
    """**The live misattribution, in one assertion.**

    ``running_run_id`` is a minted run id and ``target.plan_id`` is a publication
    id, so their inequality carries no information at all -- and it was published
    as the reason a five-and-a-half-hour campaign ended. The carry machine
    watched the run end; its verdict is the one that describes the event.

    *Mutation: restore ``stop_reason=EXECUTION_STOP_PLAN_REPLACED``
    unconditionally in that branch and this fails.*
    """
    decision = _decide_at_the_ending_refresh()

    assert decision.stop_reason == EXECUTION_STOP_WINDOW_ENDED
    assert decision.stop_reason != EXECUTION_STOP_PLAN_REPLACED


def test_the_stop_and_the_reset_are_exactly_what_they_were() -> None:
    """**Only the reported string changed. Nothing about the dispatch did.**

    This is the guard that keeps beta.56 out of beta.54's execution fidelity: the
    old dispatch must still be stopped before a new intent starts, and the
    teardown must still be requested. A fix that quietly stopped stopping would
    leave an inverter armed under a superseded intent.
    """
    decision = _decide_at_the_ending_refresh()

    assert decision.reset_required is True
    assert decision.state == execution_module.EXECUTION_STATE_STOPPING
    assert decision.target is not None
    assert decision.target.plan_id == "charge-next-window"


def test_a_genuinely_different_carried_run_still_reports_plan_replaced() -> None:
    """The real case is untouched, and it is the one comparing **like** identities.

    A carried run has its own minted id, so ``running_run_id != carried.run_id``
    is a genuine statement that a different run is running. That must still stop
    and still say so -- the beta.56 change narrows the claim, it does not remove
    it.
    """
    parsed = parse_target(raw_target(plan_id="charge-next-window"))
    assert parsed is not None
    carried = CarriedRun(
        run_id="aaaa1111",
        plan_id="charge-previous-window",
        target=parsed,
        revision=1,
        admitted_at=OPENS - timedelta(minutes=15),
        affirmed_at=OPENS - timedelta(minutes=15),
        stale_after=CLOSES + timedelta(hours=8),
    )
    decision = _decide_at_the_ending_refresh(
        carried=carried,
        carry_ended=None,
        running_run_id="bbbb2222",
    )

    assert decision.stop_reason == EXECUTION_STOP_PLAN_REPLACED
    assert decision.reset_required is True


def test_a_foreign_run_with_nothing_ended_still_reports_plan_replaced() -> None:
    """Nothing ended, we own a dispatch, and the id does not match the plan.

    On the direct path the identity the caller holds *is* a publication id, so the
    comparison is like-for-like and the conclusion is sound. With no carry verdict
    to prefer, there is nothing better to say and ``plan_replaced`` stands.
    """
    decision = _decide_at_the_ending_refresh(
        carried=None,
        carry_ended=None,
        running_run_id="not-the-published-plan",
    )

    assert decision.stop_reason == EXECUTION_STOP_PLAN_REPLACED


def test_the_carry_verdict_is_preferred_for_every_withdrawal_reason() -> None:
    """Not special-cased to ``window_ended``. Whatever the carry machine saw.

    ``stale_plan``, ``stage_a_hold`` and ``no_battery_plan`` are the other
    withdrawal reasons, and each is a statement about what Stage A now intends.
    Overwriting any of them with ``plan_replaced`` would report a cause the
    controller had not established.
    """
    for reason in (
        EXECUTION_STOP_WINDOW_ENDED,
        EXECUTION_STOP_STALE_PLAN,
        EXECUTION_STOP_STAGE_A_HOLD,
        EXECUTION_STOP_NO_BATTERY_PLAN,
    ):
        decision = _decide_at_the_ending_refresh(carry_ended=reason)
        assert decision.stop_reason == reason, reason


# ===========================================================================


# ===========================================================================


def _terminal_view(**overrides):
    from custom_components.alpha_ems_manager.activity import TerminalView

    payload = {
        "campaign_id": "c" * 16,
        "outcome": OUTCOME_PARTIAL,
        "objective_target_kwh": LIVE_TARGET_KWH,
        "objective_realized_kwh": LIVE_REALIZED_KWH,
        "reason": EXECUTION_STOP_WINDOW_ENDED,
        "battery_measured_total_kwh": LIVE_MEASURED_KWH,
        "absorbed_extra_kwh": LIVE_MEASURED_KWH - LIVE_REALIZED_KWH,
        "battery_full_at_close": True,
    }
    payload.update(overrides)
    return TerminalView(**payload)


def test_a_physically_finished_campaign_is_recognised_as_such() -> None:
    """The reading Activity makes, and the three facts it needs to make it."""
    assert _terminal_view().filled_from_production is True
    # Not full: a shortfall with the same arithmetic means something else.
    assert _terminal_view(battery_full_at_close=False).filled_from_production is False
    # Full but nothing absorbed: the pack was already there when it started.
    assert _terminal_view(absorbed_extra_kwh=0.0).filled_from_production is False
    # Full, absorbed, and no target to be short of: nothing to explain.
    assert _terminal_view(objective_target_kwh=None).filled_from_production is False
    # Full and absorbing, but the objective was met -- there is no shortfall.
    assert (
        _terminal_view(objective_realized_kwh=LIVE_TARGET_KWH).filled_from_production
        is False
    )


def test_an_absent_pack_reading_never_reads_as_finished() -> None:
    """``None`` grants nothing, exactly as it does at the coordinator."""
    assert _terminal_view(battery_full_at_close=None).filled_from_production is False
    assert _terminal_view(absorbed_extra_kwh=None).filled_from_production is False


def test_the_default_terminal_view_claims_nothing() -> None:
    """A caller that supplies no physical context gets no physical claim.

    Every existing test in the suite builds a ``TerminalView`` without these three
    fields, and each must keep rendering exactly the line it did.
    """
    from custom_components.alpha_ems_manager.activity import TerminalView

    bare = TerminalView(campaign_id="c" * 16, outcome=OUTCOME_PARTIAL)
    assert bare.battery_measured_total_kwh is None
    assert bare.absorbed_extra_kwh is None
    assert bare.battery_full_at_close is None
    assert bare.filled_from_production is False


def test_the_partial_line_explains_a_pack_that_filled_from_the_sun() -> None:
    """**The sentence the user actually reads, and the one that started this.**

    Driven through ``next_activity`` rather than through the renderer directly,
    because a rendering test on a hand-built input is exactly what beta.31 shipped
    green twice: it proves the wording and says nothing about whether the pipeline
    can produce the state. Here the lifecycle is announced, started and then
    closed, and the terminal is the only thing supplied.
    """
    run = sell_run()
    lines = feed(
        [
            (NOW - QUARTER, (run,), None),
            (NOW, (run,), view(activation_confirmed=True)),
            (
                NOW + QUARTER,
                (run,),
                view(
                    realized=LIVE_REALIZED_KWH,
                    running=False,
                    terminal=_terminal_view(
                        objective_target_kwh=CAMPAIGN_METER_KWH,
                        objective_realized_kwh=CAMPAIGN_METER_KWH - 0.4,
                        absorbed_extra_kwh=0.9,
                    ),
                ),
            ),
        ]
    )

    assert "Partial" in lines[-1][1]
    assert "Battery Full" in lines[-1][1]
    assert "Extra Solar Absorbed" in lines[-1][1]
    assert "Canceled" not in lines[-1][1]


def test_an_ordinary_partial_line_gains_no_clause() -> None:
    """**Additive, and only where the evidence supports it.**

    A campaign that ran out of time on a pack that was not full says exactly what
    it said in beta.55. A clause that appeared on every partial would be
    decoration, and on this surface decoration is a claim.
    """
    run = sell_run()
    lines = feed(
        [
            (NOW - QUARTER, (run,), None),
            (NOW, (run,), view(activation_confirmed=True)),
            (
                NOW + QUARTER,
                (run,),
                view(
                    realized=0.4,
                    running=False,
                    terminal=_terminal_view(
                        objective_realized_kwh=0.4,
                        objective_target_kwh=CAMPAIGN_METER_KWH,
                        battery_full_at_close=False,
                        absorbed_extra_kwh=0.0,
                    ),
                ),
            ),
        ]
    )

    assert "Partial" in lines[-1][1]
    assert "Battery Full" not in lines[-1][1]


def test_a_replaced_campaign_no_longer_prints_canceled() -> None:
    """``superseded`` had no branch, so beta.42's word printed as a cancellation.

    Stage A revising the future and something happening *to* the dispatch are
    different events, and filing both under one word is what made a replan look
    like an incident in a history view.
    """
    run = sell_run()
    lines = feed(
        [
            (NOW - QUARTER, (run,), None),
            (NOW, (run,), view(activation_confirmed=True)),
            (
                NOW + QUARTER,
                (run,),
                view(
                    realized=0.4,
                    running=False,
                    terminal=_terminal_view(
                        outcome=OUTCOME_SUPERSEDED,
                        reason=EXECUTION_STOP_PLAN_REPLACED,
                        objective_target_kwh=CAMPAIGN_METER_KWH,
                        objective_realized_kwh=0.4,
                        battery_full_at_close=None,
                        absorbed_extra_kwh=None,
                    ),
                ),
            ),
        ]
    )

    assert "Superseded" in lines[-1][1]
    assert "Replaced By A Newer Plan" in lines[-1][1]
    assert "Canceled" not in lines[-1][1]
