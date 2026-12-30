"""Tests for `benchmark_levels.py` (synthetic figures, no household data)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "benchmark_levels", ROOT / "scripts/benchmark_levels.py"
)
bl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bl)

MANIFEST = ROOT / "benchmarks/2026-under-2027/manifest.json"


def _agg(tmp_path, name, value):
    p = tmp_path / name
    p.write_text(json.dumps({"eur_per_year": value}))
    return p


def test_normal_gaps_and_table_columns():
    res = bl.build_levels(theoretical=100, simulated=130, realised=160)
    lv = res["levels"]
    assert lv["gap_theoretical_simulated_eur"] == 30
    assert lv["gap_simulated_realised_eur"] == 30
    table = bl.render_table(res)
    for word in ("theoretical", "simulated", "realised", "EUR per year", "gap"):
        assert word in table


def test_negative_gap_is_kept():
    lv = bl.build_levels(theoretical=100, simulated=90, realised=80)["levels"]
    assert lv["gap_theoretical_simulated_eur"] == -10
    assert lv["gap_simulated_realised_eur"] == -10


def test_missing_realised_is_not_observed():
    res = bl.build_levels(theoretical=100, simulated=130, realised=None)
    lv = res["levels"]
    assert lv["realised_eur_per_year"] == "not observed"
    assert lv["gap_simulated_realised_eur"] == "not observed"
    assert lv["realised_eur_per_year"] != 0
    assert "not observed" in bl.render_table(res)


def test_missing_file_is_not_observed(tmp_path, capsys):
    t = _agg(tmp_path, "t.json", 100)
    s = _agg(tmp_path, "s.json", 120)
    rc = bl.main(
        ["--theoretical", str(t), "--simulated", str(s), "--realised", "/nope.json"]
    )
    assert rc == 0
    assert "not observed" in capsys.readouterr().out


def test_sources_labelled_separately():
    res = bl.build_levels(theoretical=1, simulated=2, realised=3)
    assert res["sources"] == {
        "theoretical": "synthetic",
        "simulated": "synthetic",
        "realised": "practice",
    }
    table = bl.render_table(res)
    assert "synthetic" in table and "practice" in table
    with pytest.raises(bl.LevelsError):
        bl.build_levels(theoretical=1, simulated=2, realised=3, realised_source="x")


def test_daily_series_is_refused(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"eur_per_year": [1.0, 2.0], "daily": [1, 2]}))
    with pytest.raises(bl.LevelsError):
        bl.read_aggregate(p, "realised")


def test_only_aggregates_reach_output(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"eur_per_year": 150, "daily": [1.5] * 365}))
    res = bl.build_levels(
        theoretical=100, simulated=120, realised=bl.read_aggregate(p, "r")
    )
    out = tmp_path / "out.json"
    bl.write_out(res, out)
    written = json.loads(out.read_text())
    assert set(written) == {"levels", "sources"}
    assert set(written["levels"]) == set(bl.LEVEL_KEYS)
    assert "daily" not in out.read_text()


def test_out_inside_git_tree_refused(tmp_path, capsys):
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "sub"
    sub.mkdir()
    out = sub / "levels.json"
    assert bl.inside_git_tree(out)
    rc = bl.main(["--out", str(out)])
    assert rc == 2 and not out.exists()
    assert "git tree" in capsys.readouterr().err
    with pytest.raises(bl.LevelsError):
        bl.write_out(bl.build_levels(theoretical=1, simulated=1, realised=1), out)


def test_out_outside_git_tree_written(tmp_path):
    out = tmp_path / "levels.json"
    if bl.inside_git_tree(out):
        pytest.skip("tmp dir is inside a git tree")
    assert bl.main(["--out", str(out)]) == 0
    assert out.exists()


@pytest.mark.parametrize("realised", [100, None])
def test_levels_block_passes_validate_row(realised):
    bf = bl.__dict__.get("bf")
    spec2 = importlib.util.spec_from_file_location(
        "benchmark_fixed_l", ROOT / "scripts/benchmark_fixed.py"
    )
    bf = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(bf)
    lv = bl.build_levels(theoretical=100, simulated=110, realised=realised)["levels"]
    assert set(lv) == set(bl.LEVEL_KEYS)
    row = {"row_schema": 1, "levels": lv}
    bf.validate_row(row)
