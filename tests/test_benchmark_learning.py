"""Tests for `benchmark_learning.py` (synthetic result sets only)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bl = _load("benchmark_learning")
bf = _load("benchmark_fixed")


def _rs(tmp_path, name, cost, sha="abc", strategy="S3"):
    p = tmp_path / f"{name}.json"
    data = {
        "calibration_sha256": sha,
        "annual": {"totals": {strategy: {"total_cost_eur": cost}}},
    }
    p.write_text(json.dumps(data))
    return str(p)


def _run(args, capsys):
    code = bl.main(args)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_gain_loss_and_zero(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 130)
    b = _rs(tmp_path, "b", 90)
    c = _rs(tmp_path, "c", 100)
    code, out, _ = _run(
        [
            "--with",
            w,
            "--without",
            f"gain={a}",
            "--without",
            f"loss={b}",
            "--without",
            f"same={c}",
        ],
        capsys,
    )
    assert code == 0
    block = bl.build_learning(
        Path(w),
        [("gain", Path(a)), ("loss", Path(b)), ("same", Path(c))],
        "S3",
    )
    assert block["gain_effect_eur"] == 30
    assert block["gain_degradation"] is False
    assert block["loss_effect_eur"] == -10
    assert block["loss_degradation"] is True
    assert block["same_effect_eur"] == 0
    assert block["same_degradation"] is False
    assert "degradation: loss" in out
    assert "degradation: gain" not in out


def test_strategy_option(tmp_path):
    w = _rs(tmp_path, "w", 100, strategy="S1")
    a = _rs(tmp_path, "a", 120, strategy="S1")
    block = bl.build_learning(Path(w), [("x", Path(a))], "S1")
    assert block["x_effect_eur"] == 20


def test_missing_strategy_names_file_and_key(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 120, strategy="S1")
    code, _, err = _run(["--with", w, "--without", f"x={a}"], capsys)
    assert code == 2
    assert "a.json" in err and "annual.totals.S3" in err


def test_hash_mismatch(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 120, sha="other")
    code, _, err = _run(["--with", w, "--without", f"x={a}"], capsys)
    assert code == 2 and "calibration_sha256" in err


def test_duplicate_item(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 120)
    code, _, err = _run(
        ["--with", w, "--without", f"x={a}", "--without", f"x={a}"], capsys
    )
    assert code == 2 and "more than once" in err


def test_bad_slug_and_no_without(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 120)
    assert _run(["--with", w, "--without", f"Bad-Item={a}"], capsys)[0] == 2
    assert _run(["--with", w], capsys)[0] == 2


def test_out_inside_git_tree_refused(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 120)
    out = ROOT / "learning_block_test.json"
    code, _, err = _run(["--with", w, "--without", f"x={a}", "--out", str(out)], capsys)
    assert code == 2 and "git tree" in err
    assert not out.exists()


def test_out_outside_git_tree_written(tmp_path, capsys):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 120)
    out = tmp_path / "block.json"
    code, _, _ = _run(["--with", w, "--without", f"x={a}", "--out", str(out)], capsys)
    assert code == 0
    assert json.loads(out.read_text()) == {"x_degradation": False, "x_effect_eur": 20}


def test_block_passes_validate_row(tmp_path):
    w = _rs(tmp_path, "w", 100)
    a = _rs(tmp_path, "a", 130)
    b = _rs(tmp_path, "b", 90)
    block = bl.build_learning(
        Path(w), [("cop_learn", Path(a)), ("sigma", Path(b))], "S3"
    )
    bf.validate_row({"row_schema": 1, "learning": block})


@pytest.mark.parametrize("content", ["not json", "[]"])
def test_unreadable_results(tmp_path, capsys, content):
    w = _rs(tmp_path, "w", 100)
    bad = tmp_path / "bad.json"
    bad.write_text(content)
    assert _run(["--with", w, "--without", f"x={bad}"], capsys)[0] == 2
