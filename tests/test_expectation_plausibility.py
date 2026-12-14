"""Plausibility gate: daily expectation vs historical consumption."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests/fixtures/expectation_plausibility"
SCRIPT = ROOT / "scripts/check_expectation_plausibility.py"
_spec = importlib.util.spec_from_file_location("plausibility_cli", SCRIPT)
cli = importlib.util.module_from_spec(_spec)
sys.modules["plausibility_cli"] = cli
_spec.loader.exec_module(cli)

BT = ROOT / "scripts/backtest_energy_expectation.py"
_bt_spec = importlib.util.spec_from_file_location("backtest_cli_for_test", BT)
bt = importlib.util.module_from_spec(_bt_spec)
sys.modules["backtest_cli_for_test"] = bt
_bt_spec.loader.exec_module(bt)

HOUSE, EV = "sensor.synthetic_house", "sensor.synthetic_ev"


def _rows(days, mean):
    t = datetime(2026, 3, 1, tzinfo=UTC)
    return [
        {"start": (t + timedelta(hours=h)).isoformat(), "mean": mean}
        for h in range(24 * days)
    ]


@pytest.fixture
def history(tmp_path):
    """Flat history: 14.4 kWh/day total, 2.4 kWh/day EV, 12.0 kWh/day base."""
    stats = tmp_path / "stats.json"
    stats.write_text(json.dumps({HOUSE: _rows(30, 0.6), EV: _rows(30, 0.1)}))
    return ["--stats", str(stats), "--mapping", str(FIX / "mapping.json")]


def _run(capsys, history, expectation, *extra):
    code = cli.main(["--expectation", str(expectation), *history, *extra])
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_plausible_fixture_passes(capsys, history):
    code, out, err = _run(capsys, history, FIX / "plausible.json")
    data = json.loads(out)
    assert code == 0 and not err
    assert data["passed"] is True
    assert data["n_expectation_days"] == 3 and data["n_history_days"] >= 28
    assert not any(data["failures"].values())


@pytest.mark.parametrize(
    ("name", "failing"),
    [
        ("inflated", {"total_out_of_band"}),
        ("negative", {"negative", "total_out_of_band", "base_out_of_band"}),
        ("nan", {"missing_or_invalid"}),
    ],
)
def test_bad_fixtures_fail(capsys, history, name, failing):
    code, out, _ = _run(capsys, history, FIX / f"{name}.json")
    data = json.loads(out)
    assert code == 1 and data["passed"] is False
    assert {k for k, v in data["failures"].items() if v} >= failing
    for key in failing:
        assert data["failures"][key] == 1


def test_inflated_base_only_fails_base_check(capsys, history, tmp_path):
    exp = tmp_path / "e.json"
    exp.write_text(
        json.dumps([{"total_kwh": 14.0, "base_kwh": 40.0, "components_kwh": {"a": 1}}])
    )
    _, out, _ = _run(capsys, history, exp)
    fails = json.loads(out)["failures"]
    assert fails["base_out_of_band"] == 1 and fails["total_out_of_band"] == 0


def test_missing_field_and_non_dict_are_invalid(capsys, history, tmp_path):
    exp = tmp_path / "e.json"
    exp.write_text(json.dumps([{"total_kwh": 14.0}, "x", {"total_kwh": True}]))
    code, out, _ = _run(capsys, history, exp)
    assert code == 1 and json.loads(out)["failures"]["missing_or_invalid"] == 3


def test_margin_option_controls_band(capsys, history, tmp_path):
    exp = tmp_path / "e.json"
    exp.write_text(
        json.dumps([{"total_kwh": 16.0, "base_kwh": 12.0, "components_kwh": {"a": 1}}])
    )
    assert _run(capsys, history, exp)[0] == 0
    assert _run(capsys, history, exp, "--margin-pct", "0")[0] == 1


def test_output_is_aggregates_only_and_passes_check_output(capsys, history):
    _, out, _ = _run(capsys, history, FIX / "plausible.json")
    bt.check_output(json.loads(out))
    assert not re.search(r"\d{4}-\d{2}-\d{2}", out)
    assert not bt.ENTITY_TOKEN.search(out)
    assert "sensor" not in out


def test_out_inside_repo_is_refused(capsys, history):
    target = ROOT / "tests" / "plausibility_out.json"
    code, out, err = _run(capsys, history, FIX / "plausible.json", "--out", str(target))
    assert code == 1 and not out and "git work tree" in err
    assert not target.exists()


def test_out_outside_repo_is_written(capsys, history, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "inside_git_worktree", lambda _p: False)
    target = tmp_path / "out.json"
    code, out, _ = _run(capsys, history, FIX / "plausible.json", "--out", str(target))
    assert code == 0 and target.read_text() == out


@pytest.mark.parametrize(
    "extra", [["--low-pct", "90", "--high-pct", "10"], ["--margin-pct", "-1"]]
)
def test_invalid_band_options(capsys, history, extra):
    code, _, err = _run(capsys, history, FIX / "plausible.json", *extra)
    assert code == 1 and "invalid band options" in err


def test_short_history_and_bad_expectation_are_refused(capsys, tmp_path):
    stats = tmp_path / "s.json"
    stats.write_text(json.dumps({HOUSE: _rows(3, 0.6), EV: _rows(3, 0.1)}))
    hist = ["--stats", str(stats), "--mapping", str(FIX / "mapping.json")]
    code, _, err = _run(capsys, hist, FIX / "plausible.json")
    assert code == 1 and "too few" in err
    empty = tmp_path / "e.json"
    empty.write_text("[]")
    code, _, err = _run(capsys, hist, empty)
    assert code == 1 and "non-empty" in err
