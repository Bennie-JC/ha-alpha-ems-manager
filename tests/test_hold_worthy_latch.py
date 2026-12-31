"""Pure tests for the financial hold worthy hysteresis (#5371)."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.execution.hold_worthy_latch import (
    worthy_with_hysteresis,
)

W1 = "2026-12-31T05:00:00+00:00"
W2 = "2026-12-31T06:00:00+00:00"


def _call(benefit, latch, window=W1, protects=False, window_ok=True):
    return worthy_with_hysteresis(
        protects, benefit, window_ok, latch, window, 0.10, 0.05
    )


def test_enter_at_threshold_latches() -> None:
    assert _call(0.10, None) == (True, W1)


def test_below_enter_without_latch_is_not_worthy() -> None:
    assert _call(0.09, None) == (False, None)


def test_stays_worthy_between_exit_and_enter() -> None:
    assert _call(0.07, W1) == (True, W1)
    assert _call(0.05, W1) == (True, W1)


def test_exit_below_threshold_clears() -> None:
    assert _call(0.049, W1) == (False, None)


def test_other_window_does_not_inherit_latch() -> None:
    assert _call(0.07, W1, window=W2) == (False, None)


def test_short_window_does_not_stay_or_enter() -> None:
    assert _call(0.07, W1, window_ok=False) == (False, None)
    assert _call(0.20, None, window_ok=False) == (False, None)


def test_protects_is_worthy_but_never_latches() -> None:
    assert _call(0.07, None, protects=True) == (True, None)
    # Protection ends at benefit 0.05-0.10: not worthy, nothing latched.
    assert _call(0.07, None) == (False, None)


def test_non_float_benefit_is_not_worthy() -> None:
    assert _call(None, W1) == (False, None)
