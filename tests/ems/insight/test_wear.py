"""Equivalent full cycles helper."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    equivalent_cycles,
)


def test_two_cycles() -> None:
    assert equivalent_cycles(20.0, 5.0) == 2.0


def test_zero_throughput_is_zero_cycles() -> None:
    assert equivalent_cycles(0.0, 5.0) == 0.0


@pytest.mark.parametrize(
    ("throughput", "capacity"),
    [(None, 5.0), (20.0, None), (20.0, 0.0), (20.0, -1.0), (None, None)],
)
def test_missing_or_non_positive_inputs_give_none(throughput, capacity) -> None:
    assert equivalent_cycles(throughput, capacity) is None
