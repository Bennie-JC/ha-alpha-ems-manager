"""Terminal share and break-even avoided price (pure helpers)."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.insight.terminal_share import (
    breakeven_avoided_ac,
    terminal_share,
    terminal_share_texts,
)

ETA = 0.94


def test_share_is_terminal_over_gain_and_may_exceed_one() -> None:
    assert terminal_share(3.59, 0.59) == pytest.approx(6.08, abs=0.01)
    assert terminal_share(0.2, 0.5) == pytest.approx(0.4)


@pytest.mark.parametrize(
    ("terminal", "gain"),
    [(3.59, None), (None, 0.59), (3.59, 0.0), (3.59, -0.1), (math.nan, 1.0)],
)
def test_share_is_none_without_a_positive_gain_or_terminal(terminal, gain) -> None:
    assert terminal_share(terminal, gain) is None


def test_breakeven_matches_the_example() -> None:
    slope, wear = 0.134, 0.0157
    assert breakeven_avoided_ac(slope, wear, ETA) == pytest.approx(
        (slope + wear) / ETA, abs=0.001
    )


@pytest.mark.parametrize(
    ("slope", "wear", "eta"),
    [(None, 0.01, 0.9), (0.1, 0.01, 0.0), (0.1, 0.01, -1.0), (0.1, None, 0.9)],
)
def test_breakeven_is_none_for_missing_inputs(slope, wear, eta) -> None:
    assert breakeven_avoided_ac(slope, wear, eta) is None


def test_texts_state_both_numbers_in_both_languages() -> None:
    out = terminal_share_texts(6.08, 0.159)
    assert "6.1" in out["en"] and "0.159" in out["en"]
    assert "6.1" in out["nl"] and "0.159" in out["nl"]
    assert "n/a" in terminal_share_texts(3.0, None)["en"]
