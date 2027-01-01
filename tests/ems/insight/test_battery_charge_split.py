"""Unit tests for battery_charge_split.split_day (synthetic entries only)."""

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import battery_charge_split as m
from custom_components.alpha_ems_manager.ems.insight.battery_charge_split import (
    split_day,
)


def _entry(**kw):
    base = {
        "date": "2026-01-01",
        "grid_charge_kwh": 2.5,
        "pv_charge_kwh": 4.0,
        "quarters_recorded": 96,
        "quarters_expected": 96,
        "coverage_ratio": 1.0,
    }
    base.update(kw)
    return base


def test_all_known_returns_sums_and_full_coverage():
    out = split_day(_entry())
    assert out == {
        "grid_kwh": 2.5,
        "pv_kwh": 4.0,
        "quarters_recorded": 96,
        "quarters_expected": 96,
        "coverage_ratio": 1.0,
        "label": "estimated",
    }


def test_unknown_quarters_lower_coverage_and_are_not_zero():
    out = split_day(_entry(quarters_recorded=48, coverage_ratio=0.5))
    assert out["grid_kwh"] == 2.5
    assert out["pv_kwh"] == 4.0
    assert out["coverage_ratio"] == 0.5


def test_one_side_unknown_stays_none():
    out = split_day(_entry(grid_charge_kwh=None))
    assert out["grid_kwh"] is None
    assert out["pv_kwh"] == 4.0


def test_no_known_quarter_gives_none_totals():
    out = split_day(
        _entry(
            grid_charge_kwh=0.0,
            pv_charge_kwh=0.0,
            quarters_recorded=0,
            coverage_ratio=0.0,
        )
    )
    assert out["grid_kwh"] is None and out["pv_kwh"] is None
    assert out["coverage_ratio"] == 0.0


def test_empty_entry_is_all_unknown():
    out = split_day({})
    assert out["grid_kwh"] is None and out["pv_kwh"] is None
    assert out["coverage_ratio"] is None
    assert out["label"] == "estimated"


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf"), "3", True])
def test_invalid_values_are_unknown(bad):
    out = split_day(_entry(grid_charge_kwh=bad, pv_charge_kwh=bad))
    assert out["grid_kwh"] is None and out["pv_kwh"] is None


def test_zero_energy_with_recorded_quarters_is_real_zero():
    out = split_day(_entry(grid_charge_kwh=0.0, pv_charge_kwh=0.0))
    assert out["grid_kwh"] == 0.0 and out["pv_kwh"] == 0.0


def test_module_has_no_homeassistant_import():
    tree = ast.parse(Path(m.__file__).read_text())
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        assert not any(n.split(".")[0] == "homeassistant" for n in names)


def test_input_not_mutated():
    e = _entry()
    before = dict(e)
    split_day(e)
    assert e == before
