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
