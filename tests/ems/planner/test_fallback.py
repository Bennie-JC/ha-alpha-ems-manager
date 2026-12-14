"""Fallback chain decision table and recovery hysteresis (LP -> native mode)."""

from __future__ import annotations

import itertools

import pytest

from custom_components.alpha_ems_manager.ems.execution.steering import Steering
from custom_components.alpha_ems_manager.ems.planner.fallback import (
    Choice,
    FallbackChain,
    choose,
)
from custom_components.alpha_ems_manager.ems.planner.fallback import (
    FallbackReason as R,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome


def _lp(status: str) -> PlannerOutcome:
    return PlannerOutcome(None, status, 1.0, "quarter")


FAIL = {
    "timeout": R.LP_TIMEOUT,
    "infeasible": R.LP_INFEASIBLE,
    "error": R.LP_ERROR,
    "no_solver": R.NO_SOLVER,
}

OWN = "alphaess_own"


def _expected(steering, status, streak):
    if steering == "alphaess_own":
        return Choice(OWN, R.STEERING_OWN)
    if status == "ok" and streak >= 3:
        return Choice("lp", R.LP_OK)
    if status == "ok":
        return Choice(OWN, R.LP_RECOVERING)
    if status is None:
        return Choice(OWN, R.LP_MISSING)
    return Choice(OWN, FAIL[status])


CASES = list(
    itertools.product(["ems_lp", "alphaess_own"], [None, "ok", *FAIL], [0, 2, 3])
)


@pytest.mark.parametrize(("steering", "status", "streak"), CASES)
def test_decision_table(steering, status, streak):
    lp = None if status is None else _lp(status)
    assert choose(Steering(steering), lp, streak) == _expected(steering, status, streak)


def test_every_failure_has_a_distinct_reason_and_never_a_dp_source():
    reasons = {choose("ems_lp", _lp(s), 3).reason for s in FAIL}
    reasons.add(choose("ems_lp", None, 3).reason)
    assert len(reasons) == len(FAIL) + 1
    assert all(choose("ems_lp", _lp(s), 3).source == OWN for s in FAIL)
    assert not hasattr(Steering, "LEGACY_DP")
    assert not hasattr(R, "DP_UNAVAILABLE")


def test_no_solver_gives_native_mode_in_same_call():
    chain = FallbackChain()
    assert chain.update(Steering.EMS_LP, _lp("no_solver")) == Choice(OWN, R.NO_SOLVER)


def test_recovery_hysteresis():
    chain = FallbackChain()
    assert chain.update(Steering.EMS_LP, _lp("ok")).source == "lp"
    assert chain.update(Steering.EMS_LP, _lp("timeout")).source == OWN
    recovering = Choice(OWN, R.LP_RECOVERING)
    assert chain.update(Steering.EMS_LP, _lp("ok")) == recovering
    assert chain.update(Steering.EMS_LP, _lp("ok")) == recovering
    assert chain.update(Steering.EMS_LP, _lp("ok")) == Choice("lp", R.LP_OK)


def test_none_resets_streak():
    chain = FallbackChain()
    chain.update(Steering.EMS_LP, _lp("ok"))
    chain.update(Steering.EMS_LP, None)
    assert chain.ok_streak == 0


def test_resumed_first_round_without_plan_keeps_the_streak():
    chain = FallbackChain(resumed=True)
    assert chain.update(Steering.EMS_LP, None) == Choice(OWN, R.LP_MISSING)
    assert chain.ok_streak == 3
    assert chain.update(Steering.EMS_LP, _lp("ok")) == Choice("lp", R.LP_OK)


def test_cold_chain_none_rounds_do_not_advance_the_streak():
    chain = FallbackChain(resumed=False)
    for _ in range(3):
        assert chain.update(Steering.EMS_LP, None) == Choice(OWN, R.LP_MISSING)
    assert chain.ok_streak == 0
    sources = [chain.update(Steering.EMS_LP, _lp("ok")).source for _ in range(3)]
    assert sources == [OWN, OWN, "lp"]


@pytest.mark.parametrize("status", [*FAIL, "weird"])
def test_resumed_failure_resets_the_streak(status):
    chain = FallbackChain(resumed=True)
    chain.update(Steering.EMS_LP, _lp(status))
    assert chain.ok_streak == 0
    assert chain.update(Steering.EMS_LP, _lp("ok")) == Choice(OWN, R.LP_RECOVERING)


@pytest.mark.parametrize("status", ["timeout", "error", "weird"])
def test_none_after_a_failure_resets_the_streak(status):
    chain = FallbackChain(resumed=True)
    chain.update(Steering.EMS_LP, _lp(status))
    chain.update(Steering.EMS_LP, _lp("ok"))
    assert chain.ok_streak == 1
    assert chain.update(Steering.EMS_LP, None) == Choice(OWN, R.LP_MISSING)
    assert chain.ok_streak == 0


def test_none_after_an_ok_round_resets_the_streak():
    chain = FallbackChain(resumed=True)
    chain.update(Steering.EMS_LP, _lp("ok"))
    assert chain.update(Steering.EMS_LP, None) == Choice(OWN, R.LP_MISSING)
    assert chain.ok_streak == 0


@pytest.mark.parametrize("raw", [None, "bogus", 5, "", "legacy_dp"])
def test_malformed_steering_is_the_default_lp(raw):
    assert choose(raw, None, 0) == Choice(OWN, R.LP_MISSING)
    assert FallbackChain().update(raw, _lp("ok")) == FallbackChain().update(
        "ems_lp", _lp("ok")
    )


def test_unknown_status_does_not_raise():
    assert choose("ems_lp", _lp("weird"), 3) == Choice(OWN, R.LP_ERROR)


def test_choose_idle_follows_the_streak():
    assert choose("ems_lp", _lp("idle"), 3) == Choice("lp", R.LP_OK)
    assert choose("ems_lp", _lp("idle"), 0) == Choice(OWN, R.LP_RECOVERING)


def test_idle_keeps_lp_choice_and_streak():
    chain = FallbackChain()
    for _ in range(3):
        chain.update("ems_lp", _lp("ok"))
    assert chain.update("ems_lp", _lp("idle")) == Choice("lp", R.LP_OK)
    assert chain.ok_streak == 3


def test_error_after_idle_still_falls_back():
    for status, reason in (
        ("timeout", R.LP_TIMEOUT),
        ("infeasible", R.LP_INFEASIBLE),
        ("error", R.LP_ERROR),
    ):
        chain = FallbackChain()
        chain.update("ems_lp", _lp("ok"))
        chain.update("ems_lp", _lp("idle"))
        assert chain.update("ems_lp", _lp(status)) == Choice(OWN, reason)
        assert chain.ok_streak == 0


def test_idle_without_prior_ok_is_lp_missing():
    chain = FallbackChain()
    assert chain.update("ems_lp", _lp("idle")) == Choice(OWN, R.LP_MISSING)


def test_recovery_needs_exactly_recovery_cycles_ok_outcomes():
    from custom_components.alpha_ems_manager.ems.planner.fallback import (
        RECOVERY_CYCLES,
    )

    assert RECOVERY_CYCLES == 3
    chain = FallbackChain()
    chain.update(Steering.EMS_LP, _lp("error"))
    sources = [chain.update(Steering.EMS_LP, _lp("ok")).source for _ in range(3)]
    assert sources == [OWN, OWN, "lp"]


def test_idle_does_not_count_towards_recovery():
    chain = FallbackChain()
    chain.update(Steering.EMS_LP, _lp("ok"))
    chain.update(Steering.EMS_LP, _lp("timeout"))
    for _ in range(5):
        assert chain.update(Steering.EMS_LP, _lp("idle")) == Choice(
            OWN, R.LP_RECOVERING
        )
    assert chain.ok_streak == 0


def test_a_failure_during_recovery_restarts_the_count():
    chain = FallbackChain()
    chain.update(Steering.EMS_LP, _lp("error"))
    chain.update(Steering.EMS_LP, _lp("ok"))
    chain.update(Steering.EMS_LP, _lp("ok"))
    assert chain.update(Steering.EMS_LP, _lp("infeasible")) == Choice(
        OWN, R.LP_INFEASIBLE
    )
    assert chain.update(Steering.EMS_LP, _lp("ok")) == Choice(OWN, R.LP_RECOVERING)


def test_none_straight_after_a_failure_keeps_the_streak_at_zero():
    chain = FallbackChain(resumed=True)
    chain.update(Steering.EMS_LP, _lp("timeout"))
    assert chain.update(Steering.EMS_LP, None) == Choice(OWN, R.LP_MISSING)
    assert chain.ok_streak == 0
    sources = [chain.update(Steering.EMS_LP, _lp("ok")).source for _ in range(3)]
    assert sources == [OWN, OWN, "lp"]


# --- recovery deadline (fake clock) ---

from datetime import datetime, timedelta  # noqa: E402

from custom_components.alpha_ems_manager.ems.planner import fallback as fb  # noqa: E402

T0 = datetime(2026, 1, 1, 12, 0)
CYC = 5


def _limit():
    return fb.RECOVERY_MAX_CYCLES * timedelta(minutes=CYC)


def _cold():
    return FallbackChain(resumed=False, cycle_minutes=CYC)


def test_max_cycles_exceeds_recovery_cycles():
    assert fb.RECOVERY_MAX_CYCLES > fb.RECOVERY_CYCLES


def test_cold_start_three_ok_inside_limit_is_lp_ok():
    c = _cold()
    for i in range(2):
        assert (
            c.update("ems_lp", _lp("ok"), T0 + i * timedelta(minutes=CYC)).reason
            == R.LP_RECOVERING
        )
    ch = c.update("ems_lp", _lp("ok"), T0 + timedelta(minutes=2 * CYC))
    assert ch == Choice("lp", R.LP_OK)
    assert c.cause is None and c.recovery_started_at is None


def test_deadline_reached_gives_timeout_and_not_before():
    c = _cold()
    c.update("ems_lp", _lp("ok"), T0)
    before = c.update("ems_lp", _lp("ok"), T0 + _limit() - timedelta(seconds=1))
    assert before.reason == R.LP_RECOVERING
    at = c.update("ems_lp", _lp("idle"), T0 + _limit())
    assert at == Choice(OWN, R.RECOVERY_TIMEOUT)


def test_failure_keeps_own_reason_after_deadline():
    c = _cold()
    c.update("ems_lp", _lp("timeout"), T0)
    assert c.update("ems_lp", _lp("timeout"), T0 + _limit()).reason == R.LP_TIMEOUT


def test_ok_then_failure_then_reset():
    c = _cold()
    for i in range(3):
        c.update("ems_lp", _lp("ok"), T0 + i * timedelta(minutes=CYC))
    assert c.recovery_started_at is None
    later = T0 + timedelta(hours=5)
    c.update("ems_lp", _lp("error"), later)
    assert c.recovery_started_at == later


def test_recreated_chain_keeps_restored_deadline():
    c = FallbackChain(resumed=False, cycle_minutes=CYC, recovery_started_at=T0)
    assert c.update("ems_lp", _lp("ok"), T0 + _limit()).reason == R.RECOVERY_TIMEOUT
    assert c.recovery_started_at == T0


def test_cause_fields():
    c = FallbackChain(resumed=False, cycle_minutes=CYC, reloads=2)
    c.update("ems_lp", _lp("infeasible"), T0)
    c.update("ems_lp", _lp("ok"), T0 + timedelta(minutes=CYC))
    cause = c.cause
    assert (cause.ok_solves, cause.reloads, cause.last_failure) == (1, 2, "infeasible")


def test_update_without_now_or_cycle_minutes_never_times_out():
    c = FallbackChain(resumed=False, cycle_minutes=CYC, recovery_started_at=T0)
    assert c.update("ems_lp", _lp("ok")).reason == R.LP_RECOVERING
    d = FallbackChain(resumed=False, recovery_started_at=T0)
    far = T0 + timedelta(days=9)
    assert d.update("ems_lp", _lp("ok"), far).reason == R.LP_RECOVERING


def test_neutral_none_round_before_first_solve_starts_no_recovery():
    c = FallbackChain(resumed=True, cycle_minutes=CYC)
    assert c.update("ems_lp", None, T0).reason == R.LP_MISSING
    assert c.recovery_started_at is None
    assert c.ok_streak == fb.RECOVERY_CYCLES


def test_choose_deadline_flag_only_replaces_recovering():
    assert choose("ems_lp", _lp("ok"), 1, True).reason == R.RECOVERY_TIMEOUT
    assert choose("ems_lp", _lp("ok"), 3, True).reason == R.LP_OK
    assert choose("ems_lp", _lp("error"), 0, True).reason == R.LP_ERROR
