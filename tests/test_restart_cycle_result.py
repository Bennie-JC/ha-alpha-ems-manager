"""The restart-cycle result model and JSON schema (no Home Assistant started)."""

import json

import pytest

from scripts.restart_cycle import run
from scripts.restart_cycle.result import RestartResult


def _result() -> RestartResult:
    return RestartResult("passthrough", "2026.2.3", "1.0.0")


def test_schema_keys_are_stable():
    result = _result()
    result.add("boot_settled", True, "loaded")
    assert list(result.as_dict()) == [
        "schema",
        "scenario",
        "ha_version",
        "integration_version",
        "checks",
        "ok",
    ]
    assert result.as_dict()["checks"] == [
        {"name": "boot_settled", "ok": True, "detail": "loaded"}
    ]


def test_ok_needs_checks_and_all_passing():
    result = _result()
    assert result.ok is False
    result.add("a", True)
    assert result.ok is True
    result.add("b", False, "broken")
    assert result.ok is False


def test_write_creates_parent_and_valid_json(tmp_path):
    result = _result()
    result.add("a", False, "x")
    path = result.write(tmp_path / "deep" / "out.json")
    data = json.loads(path.read_text())
    assert data["ok"] is False
    assert data["checks"][0]["detail"] == "x"


@pytest.mark.parametrize(("passes", "code"), [(True, 0), (False, 1)])
def test_exit_code_follows_ok_and_json_is_written(tmp_path, monkeypatch, passes, code):
    def fake(result, args):
        result.add("c", passes)

    monkeypatch.setattr(run, "scenario_passthrough", fake)
    out = tmp_path / "r.json"
    assert run.main(["--out", str(out)]) == code
    assert json.loads(out.read_text())["ok"] is passes


def test_harness_crash_still_writes_failed_json(tmp_path, monkeypatch):
    def boom(result, args):
        raise RuntimeError("no network")

    monkeypatch.setattr(run, "scenario_passthrough", boom)
    out = tmp_path / "r.json"
    assert run.main(["--out", str(out)]) == 1
    data = json.loads(out.read_text())
    assert data["ok"] is False
    assert "no network" in data["checks"][0]["detail"]


def test_help_documents_options(capsys):
    with pytest.raises(SystemExit) as stop:
        run.main(["--help"])
    assert stop.value.code == 0
    text = capsys.readouterr().out
    assert "--out" in text and "--ha-version" in text
