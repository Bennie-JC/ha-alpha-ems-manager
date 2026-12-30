"""Tests for `benchmark_gate.py` (synthetic rows, no household data)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "benchmark_gate", ROOT / "scripts/benchmark_gate.py"
)
bg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bg)
bf = bg.bf

THRESHOLDS = json.loads((ROOT / "benchmarks/fixed-2026/thresholds.json").read_text())


def row(eur=1000.0, cycles=100.0, h="h1", gap=None):
    levels = {"gap_simulated_realised_eur": gap}
    return {
        "manifest_hash": h,
        "eur_per_year": {bf.PLANNER_NAME: eur},
        "cycles": {bf.PLANNER_NAME: cycles},
        "levels": levels,
    }


def status(prev, cur, notes="", name="eur_per_year"):
    return bg.evaluate(prev, cur, THRESHOLDS, notes)["figures"][name]["status"]


@pytest.mark.parametrize(
    ("cur_eur", "expected"),
    [
        (900.0, "pass"),  # improvement
        (1000.0, "pass"),  # equal
        (1030.0, "pass"),  # small deterioration
        (1050.0, "pass"),  # exactly at the threshold
        (1051.0, "blocked"),  # large deterioration
    ],
)
def test_lower_is_better(cur_eur, expected):
    assert status(row(), row(eur=cur_eur)) == expected


def test_mention_gives_mentioned():
    notes = "Notes\nBenchmark: eur_per_year accepted new wear model\n"
    assert status(row(), row(eur=1200.0), notes) == "mentioned"


@pytest.mark.parametrize(
    "notes",
    [
        "Benchmark: eur_per_year accepted",
        "Benchmark: cycles accepted other figure",
        "see Benchmark: eur_per_year accepted x",
        "",
    ],
)
def test_bad_mention_stays_blocked(notes):
    assert status(row(), row(eur=1200.0), notes) == "blocked"


def test_higher_is_better_direction():
    def with_effect(v):
        r = row()
        r["learning"] = {"x_effect_eur": v}
        return r

    name = "learning.x_effect_eur"
    assert status(with_effect(100), with_effect(70), name=name) == "blocked"
    assert status(with_effect(100), with_effect(200), name=name) == "pass"


def test_null_gives_not_observed():
    assert status(row(eur=None), row(), name="eur_per_year") == "not observed"
    assert status(row(), row(eur=None)) == "not observed"
    n = "levels.gap_simulated_realised_eur"
    assert status(row(gap=None), row(gap=5.0), name=n) == "not observed"


def test_manifest_hash_change_not_comparable_not_blocked():
    result = bg.evaluate(row(), row(eur=9999.0, h="h2"), THRESHOLDS, "")
    assert result["figures"]["eur_per_year"]["status"] == "not comparable"
    assert result["blocked"] == []


def test_unexercised_changed_file_is_listed_not_blocking():
    exercised = sorted(bf.HARNESS_EXERCISED)[0]
    result = bg.evaluate(
        row(), row(), THRESHOLDS, "", changed=["x/unused.py", exercised]
    )
    assert result["not_exercised"] == ["x/unused.py"]
    assert any("x/unused.py" in line for line in result["report"])
    assert result["blocked"] == []


def test_every_figure_has_a_threshold_and_no_unknown_entry():
    entries = THRESHOLDS["thresholds"]
    assert set(entries) == set(bg.FIGURE_DIRECTION)
    assert set(bg.FIGURE_DIRECTION) == set(bf.FIGURE_NAMES)
    for entry in entries.values():
        assert entry["max_deterioration"] >= 0
        assert entry["status"] == "proposed"
