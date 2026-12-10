"""Tests for scripts/ha_runtime_install_check.py with a fake homeassistant."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ha_runtime_install_check.py"
KEYS = {
    "ok",
    "phase",
    "pin",
    "python",
    "platform",
    "import_before",
    "install_ok",
    "import_after",
    "error",
}


def _load():
    spec = importlib.util.spec_from_file_location("ha_runtime_install_check", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def script(monkeypatch):
    monkeypatch.setitem(sys.modules, "highspy", None)  # blocks a real highspy
    return _load()


def _fake_ha(monkeypatch, install):
    pkg = types.ModuleType("homeassistant")
    util = types.ModuleType("homeassistant.util")
    package = types.ModuleType("homeassistant.util.package")
    package.install_package = install
    util.package = package
    pkg.util = util
    monkeypatch.setitem(sys.modules, "homeassistant", pkg)
    monkeypatch.setitem(sys.modules, "homeassistant.util", util)
    monkeypatch.setitem(sys.modules, "homeassistant.util.package", package)


def _fake_highspy(monkeypatch):
    monkeypatch.setitem(sys.modules, "highspy", types.ModuleType("highspy"))


def _run(script, capsys, pin="highspy==1.0.0"):
    code = script.main(["--pin", pin])
    return code, json.loads(capsys.readouterr().out)


def test_success_emits_nine_keys_and_exit_zero(script, monkeypatch, capsys):
    def install(pin):
        assert pin == "highspy==1.0.0"
        _fake_highspy(monkeypatch)
        return True

    _fake_ha(monkeypatch, install)
    code, out = _run(script, capsys)
    assert code == 0
    assert set(out) == KEYS
    assert out["ok"] is True
    assert out["import_before"] is False and out["import_after"] is True


def test_highspy_already_importable_is_a_failure(script, monkeypatch, capsys):
    _fake_highspy(monkeypatch)
    _fake_ha(monkeypatch, lambda pin: True)
    code, out = _run(script, capsys)
    assert code == 1
    assert out["ok"] is False and out["phase"] == "import_before"


def test_install_failure_is_a_failure(script, monkeypatch, capsys):
    _fake_ha(monkeypatch, lambda pin: False)
    code, out = _run(script, capsys)
    assert code == 1
    assert out["ok"] is False and out["phase"] == "install"
    assert out["install_ok"] is False


def test_install_exception_is_caught_and_not_green(script, monkeypatch, capsys):
    def boom(pin):
        raise RuntimeError("pip exploded")

    _fake_ha(monkeypatch, boom)
    code, out = _run(script, capsys)
    assert code == 1
    assert out["ok"] is False and "pip exploded" in out["error"]
    assert set(out) == KEYS


def test_missing_homeassistant_module_is_a_failure_and_not_a_crash(monkeypatch, capsys):
    for name in ("homeassistant", "homeassistant.util", "homeassistant.util.package"):
        monkeypatch.setitem(sys.modules, name, None)  # import raises ImportError
    monkeypatch.setitem(sys.modules, "highspy", None)  # blocks a real highspy
    script = _load()  # importing the script must not need homeassistant
    code, out = _run(script, capsys)
    assert code == 1
    assert out["ok"] is False and out["phase"] == "install" and out["error"]


def test_import_after_install_failure_is_a_failure(script, monkeypatch, capsys):
    _fake_ha(monkeypatch, lambda pin: True)  # claims success, installs nothing
    code, out = _run(script, capsys)
    assert code == 1
    assert out["ok"] is False and out["phase"] == "import_after"
    assert out["import_after"] is False


def test_pin_from_environment(script, monkeypatch, capsys):
    monkeypatch.setenv("HIGHSPY_PIN", "highspy==2.0")
    monkeypatch.setattr(script.sys, "argv", ["x"])
    _fake_ha(monkeypatch, lambda pin: (_fake_highspy(monkeypatch), True)[1])
    code = script.main([])
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["pin"] == "highspy==2.0"
