"""Confidence rules."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.discovery import (
    Confidence,
    Source,
    combine,
    discovered,
    is_auto_accepted,
)

C, L, U = Confidence.CERTAIN, Confidence.LIKELY, Confidence.UNCERTAIN
SRC = Source("entity", "sensor.x")


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [((C, L), L), ((C, L, U), U), ((C,), C), ((L, L), L), ((), C)],
)
def test_combine_returns_lowest(inputs, expected):
    assert combine(*inputs) is expected


@pytest.mark.parametrize("conf", [L, U])
def test_safety_critical_below_certain_needs_confirmation(conf):
    item = discovered(5.0, conf, SRC, safety_critical=True)
    assert item.needs_confirmation
    assert not is_auto_accepted(item)


def test_safety_critical_certain_is_accepted():
    item = discovered(5.0, C, SRC, safety_critical=True)
    assert not item.needs_confirmation
    assert is_auto_accepted(item)


def test_non_critical_likely_is_accepted():
    assert is_auto_accepted(discovered("x", L, SRC))
