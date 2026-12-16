"""The netting settlement period start: resolution and date validation."""

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.netting_period import (
    is_valid_period_start,
    resolve_period_start,
)


def test_unset_gives_the_calendar_year():
    assert resolve_period_start(None, None) == (1, 1, "default_calendar_year")


@pytest.mark.parametrize("pair", [(7, None), (None, 1), (7, "x"), (True, True)])
def test_a_partial_or_unusable_pair_counts_as_unset(pair):
    assert resolve_period_start(*pair) == (1, 1, "default_calendar_year")


def test_a_stored_pair_comes_from_the_option():
    assert resolve_period_start(7, 1) == (7, 1, "option")
    assert resolve_period_start(7.0, 1.0) == (7, 1, "option")


@pytest.mark.parametrize(
    "pair", [(2, 30), (2, 29), (13, 1), (0, 1), (4, 31), (1, 0), (7.5, 1)]
)
def test_invalid_dates_are_refused(pair):
    assert not is_valid_period_start(*pair)
    assert resolve_period_start(*pair) == (1, 1, "default_calendar_year")


@pytest.mark.parametrize("pair", [(1, 1), (2, 28), (7, 1), (12, 31)])
def test_valid_dates_are_accepted(pair):
    assert is_valid_period_start(*pair)
