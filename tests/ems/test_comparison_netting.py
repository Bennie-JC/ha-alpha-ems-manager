"""Annual netting credit: hand-computed pins on an invented household."""

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.comparison import netting as netting_mod
from custom_components.alpha_ems_manager.ems.comparison import (
    netting_credit,
    netting_fraction,
)
from custom_components.alpha_ems_manager.ems.tariffs.netting_cap import split_export

# Invented series: two years, two quarters each.
YEARS = [2026, 2026, 2027, 2027]
IMP = [1000.0, 800.0, 900.0, 700.0]
EXP = [500.0, 1500.0, 1000.0, 600.0]
P_IMP = [0.30, 0.30, 0.25, 0.25]
P_EXP = [0.10, 0.05, 0.10, 0.10]


def _ledger_credit(years, imp, exp, p_imp, p_exp):
    """Reference: loop over split_export with year-to-date counters."""
    credit, year, ytd_i, ytd_e = 0.0, None, 0.0, 0.0
    for y, i, e, pi, pe in zip(years, imp, exp, p_imp, p_exp, strict=True):
        if y != year:
            year, ytd_i, ytd_e = y, 0.0, 0.0
        at_import, _ = split_export(ytd_i, ytd_e, e)
        credit += at_import * (pi - pe)
        ytd_i += i
        ytd_e += e
    return credit


def test_two_year_series_matches_hand_computation():
    # 2026 row 1: headroom 0 -> no credit. Row 2: headroom 1000-500 = 500 ->
    # 500 * 0.25 = 125. 2027 row 3: headroom 0. Row 4: headroom 900-1000 < 0.
    assert netting_credit(YEARS, IMP, EXP, P_IMP, P_EXP) == pytest.approx(125.0)
    fr = netting_fraction(YEARS, IMP, EXP)
    assert fr[2026] == pytest.approx(0.9)
    assert fr[2027] == 1.0


def test_import_below_export_is_capped_by_headroom():
    a = netting_credit(
        [2026, 2026], [100.0, 0.0], [200.0, 200.0], [0.3, 0.3], [0.1, 0.1]
    )
    # row 1 headroom 0; row 2 headroom 100-200 < 0
    assert a == 0.0
    b = netting_credit([2026, 2026], [300.0, 0.0], [0.0, 200.0], [0.3, 0.3], [0.1, 0.1])
    assert b == pytest.approx(200.0 * 0.2)
    assert netting_fraction([2026], [100.0], [400.0]) == {2026: 0.25}


def test_import_above_export_gives_fraction_one():
    assert netting_fraction([2026], [900.0], [300.0]) == {2026: 1.0}
    # single row: no headroom before it
    assert netting_credit([2026], [900.0], [300.0], [0.3], [0.1]) == 0.0


def test_export_early_import_late_earns_less_than_the_fraction():
    years, imp, exp = [2026, 2026], [0.0, 100.0], [100.0, 0.0]
    p_imp, p_exp = [0.3, 0.3], [0.1, 0.1]
    assert netting_fraction(years, imp, exp) == {2026: 1.0}
    old = 1.0 * 100.0 * 0.2
    assert netting_credit(years, imp, exp, p_imp, p_exp) == 0.0 < old


def test_row_order_matters():
    imp, exp = [100.0, 0.0], [0.0, 100.0]
    p = [0.3, 0.3], [0.1, 0.1]
    forward = netting_credit([2026, 2026], imp, exp, *p)
    backward = netting_credit([2026, 2026], imp[::-1], exp[::-1], *p)
    assert forward == pytest.approx(20.0)
    assert backward == 0.0


def test_matches_split_export_loop_on_a_synthetic_sequence():
    years = [2026] * 5 + [2027] * 4
    imp = [10.0, 0.0, 30.0, 5.0, 0.0, 0.0, 20.0, 1.0, 4.0]
    exp = [4.0, 12.0, 0.0, 9.0, 20.0, 8.0, 3.0, 25.0, 2.0]
    p_imp = [0.30, 0.31, 0.29, 0.28, 0.30, 0.25, 0.26, 0.27, 0.25]
    p_exp = [0.10, 0.05, 0.08, 0.10, 0.02, 0.10, 0.09, 0.10, 0.11]
    got = netting_credit(years, imp, exp, p_imp, p_exp)
    assert got > 0.0
    assert got == pytest.approx(_ledger_credit(years, imp, exp, p_imp, p_exp))


def test_year_change_resets_the_counters():
    # 2026 import does not give headroom to 2027 export
    got = netting_credit(
        [2026, 2027], [100.0, 0.0], [0.0, 50.0], [0.3, 0.3], [0.1, 0.1]
    )
    assert got == 0.0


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
