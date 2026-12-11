"""Pure base-load derivation (total minus flexible sub-meters)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import base_load
from custom_components.alpha_ems_manager.ems.forecast.base_load import derive_base_load


def test_empty_flexible_returns_total_with_none_positions():
    total = [0.3, None, 0.0, 1.2]
    assert derive_base_load(total, {}) == total


def test_subtracts_several_sub_meters():
    out = derive_base_load(
        [1.0, 2.0],
        {"ev": [0.25, 0.5], "boiler": [0.25, 0.5], "airco": [0.0, 0.5]},
    )
    assert out == pytest.approx([0.5, 0.5])


def test_missing_total_or_sub_meter_gives_none():
    out = derive_base_load(
        [None, 1.0, 1.0],
        {"ev": [0.1, None, 0.1], "boiler": [0.1, 0.1, 0.1]},
    )
    assert out == [None, None, pytest.approx(0.8)]


def test_small_negative_clamps_large_negative_is_none():
    out = derive_base_load([0.495, 0.0], {"ev": [0.5, 0.5]})
    assert out == [0.0, None]


def test_mismatched_lengths_raise():
    with pytest.raises(ValueError, match="sub-meter"):
        derive_base_load([1.0, 2.0], {"ev": [1.0]})


def test_module_imports_nothing_from_homeassistant():
    tree = ast.parse(Path(base_load.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
