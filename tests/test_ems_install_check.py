"""Tests of scripts/ems_install_check.py (pip and import are mocked)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "ems_install_check",
    Path(__file__).resolve().parents[1] / "scripts" / "ems_install_check.py",
)
check = importlib.util.module_from_spec(_SPEC)
sys.modules["ems_install_check"] = check
_SPEC.loader.exec_module(check)


def _manifest(tmp_path: Path, requirements: list[str]) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"requirements": requirements}))
    return path


def test_missing_highspy_fails(tmp_path):
    with pytest.raises(check.InstallCheckError, match="highspy"):
        check.run(_manifest(tmp_path, []), install=lambda r: None)


def test_unpinned_entry_fails(tmp_path):
    with pytest.raises(check.InstallCheckError, match="exact =="):
        check.run(_manifest(tmp_path, ["highspy>=1.16"]), install=lambda r: None)


def test_highspy_already_importable_fails_before_install(tmp_path):
    installed = []
    with pytest.raises(check.InstallCheckError) as err:
        check.run(
            _manifest(tmp_path, ["highspy==1.16.1"]),
            importable=lambda name: True,
            install=installed.append,
        )
    assert str(err.value) == (
        "highspy is already provided by the test stack; "
        "the clean-install check cannot prove the manifest requirement"
    )
    assert installed == []


def test_valid_manifest_installs_exactly_the_entries(tmp_path):
    state = {"installed": False}
    calls = []

    def install(reqs):
        calls.append(list(reqs))
        state["installed"] = True

    check.run(
        _manifest(tmp_path, ["highspy==1.16.1"]),
        importable=lambda name: state["installed"],
        install=install,
    )
    assert calls == [["highspy==1.16.1"]]


def test_install_that_does_not_provide_highspy_fails(tmp_path):
    with pytest.raises(check.InstallCheckError, match="not importable"):
        check.run(
            _manifest(tmp_path, ["highspy==1.16.1"]),
            importable=lambda name: False,
            install=lambda r: None,
        )


def test_real_manifest_is_valid():
    assert "highspy==1.16.1" in check.read_requirements(check.MANIFEST)
