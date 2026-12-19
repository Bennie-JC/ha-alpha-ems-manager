"""tools/strategy_sim.py on the synthetic fixture: CLI, determinism, privacy."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy", reason="strategy_sim needs numpy")
pytest.importorskip("highspy", reason="strategy_sim needs highspy")

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "strategy_sim.py"
FIXTURES = ROOT / "tests" / "fixtures" / "strategy_sim"
STRATEGIES = (
    "self_consumption",
    "current_plan",
    "hold_via_reserve",
    "self_consumption_led",
)


def _tool():
    spec = importlib.util.spec_from_file_location("strategy_sim", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["strategy_sim"] = module
    spec.loader.exec_module(module)
    return module


sim = _tool()


def _argv(*extra: str) -> list[str]:
    return [
        "--stats",
        str(FIXTURES / "stats.json"),
        "--roles",
        str(FIXTURES / "roles.json"),
        "--capacity-kwh",
        "10",
        *extra,
    ]


def test_cli_end_to_end_reports_all_metrics_for_all_strategies(tmp_path):
    out = tmp_path / "report.json"
    done = subprocess.run(
        [sys.executable, str(TOOL), *_argv("--out", str(out))],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    report = json.loads(out.read_text())
    for name in STRATEGIES:
        assert name in done.stdout
        assert set(report["overall"][name]) == set(sim.METRICS)
    assert report["overall"]["days"] == 8
    assert len(report["inputs"]["stats_sha256"]) == 64


def test_tool_source_names_no_fixture_entity():
    source = TOOL.read_text()
    roles = json.loads((FIXTURES / "roles.json").read_text())
    assert not [v for v in roles.values() if v in source or "synthetic" in source]


def test_two_runs_give_identical_output(tmp_path):
    outs = []
    for i in range(2):
        out = tmp_path / f"r{i}.json"
        _, table = sim.run(_argv("--out", str(out)))
        outs.append((out.read_text(), table))
    assert outs[0] == outs[1]


def test_small_month_is_hidden(tmp_path):
    report, _ = sim.run(_argv("--min-days", "4"))
    assert report["hidden_groups"] == 1
    assert list(report["by_month"]) == ["2026-02"]


def test_threshold_strategy_builds_problem_with_threshold_and_differs():
    args = sim.parser().parse_args(_argv("--hold-threshold", "0.3"))
    stats = json.loads((FIXTURES / "stats.json").read_text())
    roles = json.loads((FIXTURES / "roles.json").read_text())
    from zoneinfo import ZoneInfo

    days = sim.load_days(stats, roles, ZoneInfo("UTC"), args)
    problems = sim.build_problems(days[0], 1.0, args)
    led = problems["self_consumption_led"](1.0)
    assert led.hold_threshold_eur_kwh == 0.3
    assert led.export_margin_eur_kwh == args.export_margin
    assert problems["hold_via_reserve"](1.0).hold_threshold_eur_kwh == 0.0
    report, _ = sim.run(_argv("--hold-threshold", "0.3"))
    overall = report["overall"]
    assert overall["self_consumption_led"] != overall["hold_via_reserve"]
    # the threshold binds: it stores less than the same run without it
    free, _ = sim.run(_argv("--hold-threshold", "0", "--export-margin", "0"))
    bound, _ = sim.run(_argv("--hold-threshold", "0.3", "--export-margin", "0"))
    assert (
        bound["overall"]["self_consumption_led"]["cycles"]
        < free["overall"]["self_consumption_led"]["cycles"]
    )


def test_entity_id_in_output_is_rejected():
    with pytest.raises(sim.PrivacyError):
        sim.check_output({"overall": {"self_consumption": "sensor.some_thing"}})
    with pytest.raises(sim.PrivacyError):
        sim.check_output({"sensor.some_thing": 1})
    sim.check_output({"overall": {"days": 3}, "tz": "Europe/Amsterdam"})


def test_out_inside_git_tree_is_refused(tmp_path, capsys):
    (tmp_path / ".git").mkdir()
    sub = tmp_path / "reports"
    sub.mkdir()
    out = sub / "r.json"
    assert sim.main(_argv("--out", str(out))) == 2
    assert not out.exists()
    assert "git tree" in capsys.readouterr().err


def test_entity_id_in_output_aborts_run_without_writing(tmp_path, monkeypatch):
    out = tmp_path / "r.json"
    monkeypatch.setattr(sim, "STRATEGIES", sim.STRATEGIES)
    real = sim.render_table
    monkeypatch.setattr(sim, "aggregate", lambda *a: {"hidden_groups": "sensor.x"})
    assert sim.main(_argv("--out", str(out))) == 2
    assert not out.exists()
    monkeypatch.setattr(sim, "render_table", real)
