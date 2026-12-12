"""Fallback chain decision table and recovery hysteresis."""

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


def _expected(steering, status, dp, streak):
    if steering == "alphaess_own":
        return Choice("alphaess_own", R.STEERING_OWN)
    if steering == "legacy_dp":
        if dp:
            return Choice("dp", R.STEERING_LEGACY)
        return Choice("alphaess_own", R.DP_UNAVAILABLE)
    if status == "ok" and streak >= 3:
        return Choice("lp", R.LP_OK)
    if not dp:
        return Choice("alphaess_own", R.DP_UNAVAILABLE)
    if status == "ok":
        return Choice("dp", R.LP_RECOVERING)
    if status is None:
        return Choice("dp", R.LP_MISSING)
    return Choice("dp", FAIL[status])


CASES = list(
    itertools.product(
        ["legacy_dp", "ems_lp", "alphaess_own"],
        [None, "ok", *FAIL],
        [True, False],
        [0, 2, 3],
    )
)


@pytest.mark.parametrize(("steering", "status", "dp", "streak"), CASES)
def test_decision_table(steering, status, dp, streak):
    lp = None if status is None else _lp(status)
    assert choose(Steering(steering), lp, dp, streak) == _expected(
        steering, status, dp, streak
    )


def test_no_solver_with_dp_gives_dp_in_same_call():
    chain = FallbackChain()
    assert chain.update(Steering.EMS_LP, _lp("no_solver"), True) == Choice(
        "dp", R.NO_SOLVER
    )


def test_recovery_hysteresis():
    chain = FallbackChain()
    assert chain.update(Steering.EMS_LP, _lp("ok"), True).source == "lp"
    assert chain.update(Steering.EMS_LP, _lp("timeout"), True).source == "dp"
    recovering = Choice("dp", R.LP_RECOVERING)
    assert chain.update(Steering.EMS_LP, _lp("ok"), True) == recovering
    assert chain.update(Steering.EMS_LP, _lp("ok"), True) == recovering
    assert chain.update(Steering.EMS_LP, _lp("ok"), True) == Choice("lp", R.LP_OK)


def test_none_resets_streak():
    chain = FallbackChain()
    chain.update(Steering.EMS_LP, None, True)
    assert chain.ok_streak == 0


@pytest.mark.parametrize("raw", [None, "bogus", 5, ""])
def test_malformed_steering_is_the_default_lp(raw):
    assert choose(raw, None, True, 0) == Choice("dp", R.LP_MISSING)
    assert choose(raw, None, False, 0) == Choice("alphaess_own", R.DP_UNAVAILABLE)
    assert FallbackChain().update(raw, _lp("ok"), True) == FallbackChain().update(
        "ems_lp", _lp("ok"), True
    )


def test_unknown_status_does_not_raise():
    assert choose("ems_lp", _lp("weird"), True, 3) == Choice("dp", R.LP_ERROR)


def test_choose_idle_follows_the_streak():
    assert choose("ems_lp", _lp("idle"), True, 3) == Choice("lp", R.LP_OK)
    assert choose("ems_lp", _lp("idle"), True, 0) == Choice("dp", R.LP_RECOVERING)


def test_idle_keeps_lp_choice_and_streak():
    chain = FallbackChain()
    for _ in range(3):
        chain.update("ems_lp", _lp("ok"), True)
    assert chain.update("ems_lp", _lp("idle"), True) == Choice("lp", R.LP_OK)
    assert chain.ok_streak == 3


def test_error_after_idle_still_falls_back():
    for status, reason in (
        ("timeout", R.LP_TIMEOUT),
        ("infeasible", R.LP_INFEASIBLE),
        ("error", R.LP_ERROR),
    ):
        chain = FallbackChain()
        chain.update("ems_lp", _lp("ok"), True)
        chain.update("ems_lp", _lp("idle"), True)
        assert chain.update("ems_lp", _lp(status), True) == Choice("dp", reason)
        assert chain.ok_streak == 0


def test_idle_without_prior_ok_is_lp_missing():
    chain = FallbackChain()
    assert chain.update("ems_lp", _lp("idle"), True) == Choice("dp", R.LP_MISSING)
