"""Seal gap policy: pure classification of a day's incomplete quarters."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager import seal_gaps
from custom_components.alpha_ems_manager.const import SEAL_MAX_GAP_QUARTERS
from custom_components.alpha_ems_manager.seal_gaps import (
    SealGapVerdict,
    classify_day_gaps,
)


def _day(n: int, gaps: tuple[int, ...] = ()) -> list[float | None]:
    return [None if i in gaps else 0.1 for i in range(n)]


@pytest.mark.parametrize("n", [92, 96, 100])
def test_full_day_is_sealable(n):
    v = classify_day_gaps(_day(n), n)
    assert (v.sealable, v.reason, v.gap_count, v.gap_indexes, v.coverage_percent) == (
        True,
        "data_complete",
        0,
        (),
        100.0,
    )


def test_three_gaps_within_limit():
    v = classify_day_gaps(_day(96, (40, 3, 77)), 96)
    assert v.sealable and v.reason == "gaps_within_limit"
    assert v.gap_indexes == (3, 40, 77)
    assert v.gap_count == 3
    assert v.coverage_percent == 96.9


def test_max_gaps_boundary():
    at = tuple(range(5))
    assert classify_day_gaps(_day(96, at), 96, max_gaps=5).sealable
    over = classify_day_gaps(_day(96, tuple(range(6))), 96, max_gaps=5)
    assert not over.sealable and over.reason == "intervals_missing"


def test_default_max_gaps_is_constant():
    assert classify_day_gaps(_day(96, tuple(range(SEAL_MAX_GAP_QUARTERS))), 96).sealable
    assert not classify_day_gaps(
        _day(96, tuple(range(SEAL_MAX_GAP_QUARTERS + 1))), 96
    ).sealable


def test_partly_covered_quarter_is_a_gap():
    v = classify_day_gaps(_day(96, (17,)), 96)
    assert v.sealable and v.gap_count == 1 and v.gap_indexes == (17,)


def test_short_list_tail_is_gaps():
    v = classify_day_gaps([0.1] * 94, 96)
    assert v.gap_indexes == (94, 95) and v.sealable


def test_zero_measured_never_sealable():
    for mg in (8, 96, 1000):
        assert not classify_day_gaps([None] * 96, 96, max_gaps=mg).sealable
        assert not classify_day_gaps([], 96, max_gaps=mg).sealable


def test_verdict_fields_and_input_untouched():
    assert [f.name for f in dataclasses.fields(SealGapVerdict)] == [
        "sealable",
        "gap_indexes",
        "gap_count",
        "coverage_percent",
        "reason",
    ]
    data = _day(96, (1, 2))
    before = list(data)
    classify_day_gaps(data, 96)
    assert data == before


def test_module_has_no_home_assistant_import():
    tree = ast.parse(Path(seal_gaps.__file__).read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            roots.add((node.module or "").split(".")[0])
    assert "homeassistant" not in roots
