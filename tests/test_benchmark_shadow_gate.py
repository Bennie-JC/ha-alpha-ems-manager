"""Tests for the fixed benchmark gate (synthetic, inline fixtures only)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sg = _load("benchmark_shadow_gate")
bf = _load("benchmark_fixed")

BASE = {"day-a": 1.5, "day-b": -0.25, "day-c": 0.0}
CORR = {"day-a": 1.75, "day-b": -0.25, "day-c": 0.5}


def test_gate_line_has_both_variants_and_delta():
    line = sg.evaluate_gate(BASE, CORR, label="demo")
    assert line["net_eur_baseline"] == BASE
    assert line["net_eur_corrected"] == CORR
    assert line["delta_eur"] == {"day-a": 0.25, "day-b": 0.0, "day-c": 0.5}
    assert line["delta_total_eur"] == 0.75
    assert line["category"] == "battery efficiency"
    assert line["would_change"] is True


def test_gate_line_is_synthetic_not_practice_evidence():
    line = sg.evaluate_gate(BASE, CORR, label="demo")
    assert line["synthetic"] is True
    assert line["practice_evidence"] is False


def test_identical_inputs_give_zero_delta():
    line = sg.evaluate_gate(BASE, dict(BASE), label="same")
    assert set(line["delta_eur"].values()) == {0.0}
    assert line["would_change"] is False


@pytest.mark.parametrize(
    ("base", "corr"),
    [
        ({}, {}),
        ({"a": 1}, {"b": 1}),
        ({"a": "x"}, {"a": 1}),
        ({"a": True}, {"a": 1}),
        ({"a": float("nan")}, {"a": 1}),
    ],
)
def test_bad_inputs_raise(base, corr):
    with pytest.raises(sg.GateError):
        sg.evaluate_gate(base, corr, label="x")


def test_cli_gate_subcommand_appends_line(tmp_path, capsys):
    b, c, out = tmp_path / "b.json", tmp_path / "c.json", tmp_path / "g.jsonl"
    b.write_text(json.dumps(BASE))
    c.write_text(json.dumps(CORR))
    argv = ["gate", "--baseline", str(b), "--corrected", str(c)]
    assert bf.main([*argv, "--label", "demo", "--output", str(out)]) == 0
    rows = [json.loads(x) for x in out.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["delta_total_eur"] == 0.75
    assert bf.main([*argv, "--label", "again", "--output", str(out)]) == 0
    assert len(out.read_text().splitlines()) == 2
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["label"] == "again"


def test_cli_gate_bad_file_returns_error(tmp_path, capsys):
    b = tmp_path / "b.json"
    b.write_text("not json")
    rc = bf.main(["gate", "--baseline", str(b), "--corrected", str(b), "--label", "x"])
    assert rc == 1
    assert "error:" in capsys.readouterr().out
