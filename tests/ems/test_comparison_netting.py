"""Annual netting credit: hand-computed pins on an invented household."""

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.comparison import netting as netting_mod
from custom_components.alpha_ems_manager.ems.comparison import (
    netting_credit,
    netting_fraction,
)

# Invented series: two years, two quarters each.
YEARS = [2026, 2026, 2027, 2027]
IMP = [1000.0, 800.0, 900.0, 700.0]
EXP = [500.0, 1500.0, 1000.0, 600.0]
P_IMP = [0.30, 0.30, 0.25, 0.25]
P_EXP = [0.10, 0.05, 0.10, 0.10]


def test_two_year_series_matches_hand_computation():
    # 2026: f = 1800/2000 = 0.9; gain = 500*0.20 + 1500*0.25 = 475 -> 427.5
    # 2027: import 1600 >= export 1600 -> f = 1; gain = 1000*0.15 + 600*0.15 = 240
    assert netting_credit(YEARS, IMP, EXP, P_IMP, P_EXP) == pytest.approx(667.5)
    fr = netting_fraction(YEARS, IMP, EXP)
    assert fr[2026] == pytest.approx(0.9)
    assert fr[2027] == 1.0


def test_import_below_export_is_proportional():
    a = netting_credit(
        [2026, 2026], [100.0, 0.0], [200.0, 200.0], [0.3, 0.3], [0.1, 0.1]
    )
    assert a == pytest.approx(0.25 * 400.0 * 0.2)
    assert netting_fraction([2026], [100.0], [400.0]) == {2026: 0.25}


def test_import_above_export_gives_fraction_one():
    assert netting_fraction([2026], [900.0], [300.0]) == {2026: 1.0}
    assert netting_credit([2026], [900.0], [300.0], [0.3], [0.1]) == pytest.approx(60.0)


def test_zero_export_returns_zero():
    assert netting_credit([2026], [500.0], [0.0], [0.3], [0.1]) == 0.0
    assert netting_fraction([2026], [500.0], [0.0]) == {2026: 0.0}


def test_empty_input_returns_zero():
    assert netting_credit([], [], [], [], []) == 0.0
    assert netting_fraction([], [], []) == {}


def test_unequal_lengths_raise():
    with pytest.raises(ValueError, match="same length"):
        netting_credit([2026], [1.0, 2.0], [1.0], [0.3], [0.1])
    with pytest.raises(ValueError, match="same length"):
        netting_fraction([2026], [1.0], [])


def test_module_has_no_forbidden_imports_or_constants():
    tree = ast.parse(Path(netting_mod.__file__).read_text())
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    assert not roots & {"pandas", "numpy", "homeassistant"}
    assert not [
        n
        for n in tree.body
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
    ]
