"""``highspy_available`` reports whether highspy can be imported."""

from __future__ import annotations

import builtins
import importlib.util
import sys
import types

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.solver import highspy_available


def test_false_when_the_import_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """A None entry in sys.modules makes ``import highspy`` raise ImportError."""
    monkeypatch.setitem(sys.modules, "highspy", None)
    assert highspy_available() is False


def test_false_when_the_builtin_import_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blocking ``__import__`` for highspy is also reported as unavailable."""
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.split(".")[0] == "highspy":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    assert highspy_available() is False


def test_true_when_the_module_is_importable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A present module, real or stubbed, is reported as available."""
    monkeypatch.setitem(sys.modules, "highspy", types.ModuleType("highspy"))
    assert highspy_available() is True


def test_matches_the_real_environment() -> None:
    """Without any patching the answer follows the installed packages."""
    assert highspy_available() is (importlib.util.find_spec("highspy") is not None)
