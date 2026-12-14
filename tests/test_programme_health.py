"""Unit tests for scripts/programme_health.py (no real pytest subprocess)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "programme_health.py"
_spec = importlib.util.spec_from_file_location("programme_health", SCRIPT)
assert _spec and _spec.loader
ph = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ph)


def test_blank_and_comment_lines_are_skipped() -> None:
    text = "# header\n\n  \ntests/test_a.py\n  # indented comment\ntests/test_b.py\n"
    assert ph.build_commands(text) == [
        ["tests/ems"],
        ["tests/test_a.py"],
        ["tests/test_b.py"],
    ]


def test_node_ids_pass_through_unchanged() -> None:
    nid = "tests/test_a.py::test_x[param-1]"
    assert ["tests/test_a.py::test_x[param-1]"] in ph.build_commands(f"  {nid}  \n")


def test_duplicates_are_removed() -> None:
    cmds = ph.build_commands("tests/test_a.py\ntests/test_a.py\ntests/ems\n")
    assert cmds == [["tests/ems"], ["tests/test_a.py"]]


def test_planning_sensor_registry_is_never_run() -> None:
    cmds = ph.build_commands("tests/planning_sensor_registry.py\n")
    assert cmds == [["tests/ems"]]
    real = ph.build_commands((ROOT / "tests" / "guard_tests.txt").read_text())
    assert ["tests/planning_sensor_registry.py"] not in real
    assert ["tests/ems"] in real
    assert ["tests/test_ems_write_sites.py"] in real


def test_exit_code_is_non_zero_when_any_part_fails_and_all_parts_run(capsys) -> None:
    calls: list[list[str]] = []

    def fake(cmd: list[str]) -> int:
        calls.append(cmd)
        return 1 if cmd[-1] == "tests/test_a.py" else 0

    cmds = [["tests/ems"], ["tests/test_a.py"], ["tests/test_b.py"]]
    assert ph.run_parts(cmds, fake, ["pytest"]) == 1
    assert [c[-1] for c in calls] == ["tests/ems", "tests/test_a.py", "tests/test_b.py"]
    out = capsys.readouterr().out
    assert "fail: tests/test_a.py" in out
    assert out.strip().endswith("programme health: fail")


def test_exit_code_is_zero_when_all_parts_pass(capsys) -> None:
    assert ph.run_parts([["tests/ems"]], lambda _c: 0, ["pytest"]) == 0
    assert capsys.readouterr().out.strip().endswith("programme health: pass")


def test_help_exits_zero_and_shows_only_the_help_flag() -> None:
    res = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True
    )
    assert res.returncode == 0
    flags = {w.rstrip(",") for w in res.stdout.split() if w.startswith("-")}
    assert flags <= {"-h", "--help", "--restart-result"}


def _write(tmp_path: Path, data: object) -> Path:
    path = tmp_path / "result.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path


_GOOD = {"scenario": "restart", "checks": [{"name": "a", "ok": True}], "ok": True}


def test_restart_result_passes_on_a_passing_file(tmp_path, capsys) -> None:
    path = _write(tmp_path, _GOOD)
    assert ph.run_parts([["tests/ems"]], lambda _c: 0, ["pytest"], path) == 0
    out = capsys.readouterr().out
    assert "pass: restart cycle" in out
    assert out.strip().endswith("programme health: pass")


def test_restart_result_fails_on_bad_files(tmp_path, capsys) -> None:
    bad = [
        {**_GOOD, "ok": False},
        {**_GOOD, "checks": [{"name": "a", "ok": False}]},
        {**_GOOD, "checks": []},
        {"scenario": "restart", "ok": True},
        [1],
        "not json{",
    ]
    for data in bad:
        assert ph.run_parts([], lambda _c: 0, [], _write(tmp_path, data)) == 1
        assert "fail: restart cycle" in capsys.readouterr().out
    assert ph.run_parts([], lambda _c: 0, [], tmp_path / "missing.json") == 1


def test_without_the_option_no_restart_part_is_printed(capsys) -> None:
    assert ph.run_parts([["tests/ems"]], lambda _c: 0, ["pytest"]) == 0
    assert "restart cycle" not in capsys.readouterr().out


def test_a_failing_restart_result_fails_even_when_tests_pass(tmp_path) -> None:
    path = _write(tmp_path, {**_GOOD, "ok": False})
    assert ph.run_parts([["tests/ems"]], lambda _c: 0, ["pytest"], path) == 1
