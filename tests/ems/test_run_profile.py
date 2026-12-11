"""Tests for the pure run-profile learner (synthetic series only)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import run_profile
from custom_components.alpha_ems_manager.ems.forecast.run_profile import (
    RunProfile,
    learn_run_profile,
)

RUN = [0.3, 0.5, 0.2]


def _learn(series, **kw):
    return learn_run_profile(series, start_threshold_kwh=0.1, **kw)


def test_identical_runs():
    series = RUN + [0.0] * 3 + RUN + [0.0] * 3 + RUN
    p = _learn(series)
    assert p is not None
    assert p.energy_kwh == pytest.approx(1.0)
    assert p.duration_quarters == 3
    assert p.shape_kwh == pytest.approx((0.3, 0.5, 0.2))


def test_profile_is_frozen():
    p = RunProfile(1.0, 1, (1.0,), 3)
    with pytest.raises(AttributeError):
        p.energy_kwh = 2.0  # type: ignore[misc]


def test_one_quarter_gap_merges():
    run = [0.3, 0.0, 0.3]
    p = _learn(run + [0.0] * 3 + run + [0.0] * 3 + run)
    assert p is not None
    assert p.duration_quarters == 3
    assert p.energy_kwh == pytest.approx(0.6)


def test_two_quarter_gap_splits():
    run = [0.3, 0.0, 0.0, 0.3]
    series = run + [0.0] * 4 + run
    assert _learn(series, min_runs=4) is not None  # 4 runs of 1 quarter
    assert _learn(series, min_runs=5) is None


def test_even_runs_median_rounds_half_up():
    runs = [[0.3] * n for n in (2, 2, 3, 3)]
    series: list[float | None] = []
    for r in runs:
        series += [*r, 0.0, 0.0]
    p = _learn(series, min_runs=4)
    assert p is not None
    assert p.duration_quarters == 3
    assert len(p.shape_kwh) == 3


def test_threshold_is_strict():
    series = [0.1, 0.0, 0.0] * 3
    assert _learn(series) is None
    assert _learn([0.11, 0.0, 0.0] * 3) is not None


def test_none_splits_and_adds_no_energy():
    series = [0.3, None, 0.3, 0.0, 0.0] * 3
    p = _learn(series, min_runs=6)
    assert p is not None
    assert p.runs == 6
    assert p.duration_quarters == 1
    assert p.energy_kwh == pytest.approx(0.3)
    assert _learn(series, min_runs=7) is None


def test_fewer_than_min_runs():
    assert _learn(RUN + [0.0] * 3 + RUN) is None
    assert _learn([]) is None


def test_trailing_gap_not_in_run():
    p = _learn([*RUN, 0.0, 0.0, *RUN, 0.0, 0.0, *RUN, 0.0])
    assert p is not None and p.duration_quarters == 3


def test_module_does_not_import_homeassistant():
    tree = ast.parse(Path(run_profile.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
