"""Offline conflict check: synthetic fixtures, schema, privacy and purity."""

from __future__ import annotations

import builtins
import importlib.util
import json
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "conflict_snapshot"
SCHEMA = json.loads((FIXTURES / "snapshot_schema.json").read_text())

_spec = importlib.util.spec_from_file_location(
    "ems_conflict_check", ROOT / "scripts" / "ems_conflict_check.py"
)
script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(script)


def _validate(value, schema, path="$"):
    """Minimal validator for the subset of JSON Schema the schema file uses."""
    if "const" in schema:
        assert value == schema["const"], path
    if "enum" in schema:
        assert value in schema["enum"], path
    kind = schema.get("type")
    if kind == "object":
        assert isinstance(value, dict), path
        for key in schema.get("required", []):
            assert key in value, f"{path}.{key} missing"
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            assert set(value) <= set(props), f"{path} has unknown keys"
        for key, sub in props.items():
            if key in value:
                _validate(value[key], sub, f"{path}.{key}")
    elif kind == "array":
        assert isinstance(value, list), path
        for i, item in enumerate(value):
            _validate(item, schema["items"], f"{path}[{i}]")
    elif kind == "string":
        assert isinstance(value, str), path


@pytest.fixture
def outside(tmp_path_factory):
    # tmp dirs live outside the repository work tree.
    return tmp_path_factory.mktemp("snap")


def _copy(outside, name):
    target = outside / name
    target.write_bytes((FIXTURES / name).read_bytes())
    return target


@pytest.mark.parametrize("name", ["conflict.json", "clean.json"])
def test_fixture_validates_against_schema(name):
    _validate(json.loads((FIXTURES / name).read_text()), SCHEMA)


def test_conflict_is_reported(outside, capsys):
    path = _copy(outside, "conflict.json")
    assert script.main(["--snapshot", str(path)]) == 1
    out = capsys.readouterr().out
    assert "conflicting_entities: 1" in out
    assert "multiple_writers: 1" in out
    assert "input_sha256:" in out


def test_clean_snapshot_has_no_conflict(outside, capsys):
    path = _copy(outside, "clean.json")
    assert script.main(["--snapshot", str(path)]) == 0
    assert "conflicting_entities: 0" in capsys.readouterr().out


def test_entity_ids_only_with_flag(outside, capsys, monkeypatch):
    path = _copy(outside, "conflict.json")
    script.main(["--snapshot", str(path)])
    default = capsys.readouterr().out
    assert "number.example_battery_power" not in default
    assert "synthetic_a" not in default
    monkeypatch.setenv("EMS_CONFLICT_SNAPSHOT", str(path))
    script.main(["--show-entities"])
    shown = capsys.readouterr().out
    assert "number.example_battery_power" in shown
    assert "synthetic_a, synthetic_b" in shown


def test_path_inside_git_tree_is_refused(tmp_path, capsys):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / "snap.json"
    path.write_bytes((FIXTURES / "clean.json").read_bytes())
    assert script.main(["--snapshot", str(path)]) == 2
    assert "inside a git work tree" in capsys.readouterr().err


def test_unsupported_shape_fails_clearly(outside, capsys):
    path = outside / "bad.json"
    path.write_text('{"version": 2}')
    assert script.main(["--snapshot", str(path)]) == 2
    assert "unsupported snapshot" in capsys.readouterr().err


def test_no_snapshot_given(monkeypatch, capsys):
    monkeypatch.delenv("EMS_CONFLICT_SNAPSHOT", raising=False)
    assert script.main([]) == 2


def test_no_network_and_no_file_writes(outside, monkeypatch, capsys):
    path = _copy(outside, "conflict.json")
    real_open = builtins.open

    def no_connect(*_a, **_k):
        raise AssertionError("network used")

    def guarded_open(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            raise AssertionError("file write attempted")
        return real_open(file, mode, *a, **k)

    monkeypatch.setattr(socket.socket, "connect", no_connect)
    monkeypatch.setattr(builtins, "open", guarded_open)
    assert script.main(["--snapshot", str(path), "--show-entities"]) == 1
