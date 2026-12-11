"""Pure start-advice tests (synthetic prices, one index base)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import start_advice
from custom_components.alpha_ems_manager.ems.insight.start_advice import (
    StartAdvice,
    best_start_window,
)

PROFILE = (1.0, 1.0)
PRICES = [0.30, 0.30, 0.30, 0.30, 0.10, 0.10, 0.30, 0.30]


def test_cheapest_window_found():
    a = best_start_window(PROFILE, PRICES, range(len(PRICES)), 0)
    assert a is not None
    assert (a.start_step, a.end_step) == (4, 6)
    assert a.cost_eur == pytest.approx(0.2)
    assert a.saving_eur == pytest.approx(0.6 - 0.2)


def test_ties_go_to_the_earliest():
    a = best_start_window((1.0,), [0.2, 0.1, 0.1, 0.3], [3, 2, 1], 0)
    assert a is not None and a.start_step == 1


def test_out_of_range_and_past_starts_are_ignored():
    # 7 would overrun, 1 is before now
    a = best_start_window(PROFILE, PRICES, [1, 7, 20], 2)
    assert a is None
    a = best_start_window(PROFILE, PRICES, [1, 6, 7], 2)
    assert a is not None and a.start_step == 6


def test_saving_none_when_now_not_a_start():
    a = best_start_window(PROFILE, PRICES, [4, 5], 0)
    assert a is not None and a.saving_eur is None and a.start_step == 4


def test_saving_none_when_now_window_does_not_fit():
    a = best_start_window(PROFILE, PRICES, [6, 7], 7)
    assert a is None  # 7 + 2 > 8
    a = best_start_window(PROFILE, PRICES, [4, 7], 4)
    assert a is not None and a.saving_eur == pytest.approx(0.0)


def test_saving_with_now_offset():
    a = best_start_window(PROFILE, PRICES, range(8), 2)
    assert a is not None
    assert a.saving_eur == pytest.approx(0.6 - 0.2)


def test_empty_inputs():
    assert best_start_window((), PRICES, range(8), 0) is None
    assert best_start_window(PROFILE, [], range(8), 0) is None
    assert best_start_window(PROFILE, PRICES, [], 0) is None


def test_advice_is_frozen():
    a = StartAdvice(1, 2, 0.1, None)
    with pytest.raises(AttributeError):
        a.start_step = 3  # type: ignore[misc]


def test_module_does_not_import_homeassistant():
    tree = ast.parse(Path(start_advice.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
