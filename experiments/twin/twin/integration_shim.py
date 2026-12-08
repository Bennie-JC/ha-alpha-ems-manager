"""Import the production planner modules without Home Assistant installed.

Importing ``custom_components.alpha_ems_manager`` normally runs its ``__init__.py``,
which pulls in ``homeassistant``. Approach (a), chosen over installing
``pytest-homeassistant-custom-component``:

1. register a bare stub package ``custom_components`` and
   ``custom_components.alpha_ems_manager`` in ``sys.modules`` whose ``__path__`` points at
   the real directory, so the real submodules (``economic``, ``battery``, ``simulation``,
   ``reserve``, ``const``, ``storage``) load WITHOUT executing ``__init__.py``;
2. only when ``homeassistant`` is really not importable, stub the two names that
   ``storage.py`` (imported by ``simulation.py``) needs and never uses on our code path:
   ``homeassistant.core.HomeAssistant`` and ``homeassistant.helpers.storage.Store``.

No production file is modified or copied. Call ``load()`` once; it is idempotent.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

PACKAGE = "custom_components.alpha_ems_manager"
#: the only names stubbed when Home Assistant is absent
STUBBED_HOMEASSISTANT_NAMES = ("homeassistant.core.HomeAssistant", "homeassistant.helpers.storage.Store")


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


class _Store:
    """Stand-in for ``homeassistant.helpers.storage.Store`` (only subclassed, never used)."""

    def __class_getitem__(cls, item):
        return cls


def _stub(name: str, path: list[str] | None = None, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    if path is not None:
        mod.__path__ = path
    for key, value in attrs.items():
        setattr(mod, key, value)
    sys.modules[name] = mod
    return mod


def _homeassistant_available() -> bool:
    try:
        importlib.import_module("homeassistant.core")
        importlib.import_module("homeassistant.helpers.storage")
    except ImportError:
        return False
    return True


def load():
    """Return the package module; make ``custom_components.alpha_ems_manager.*`` importable."""
    if PACKAGE in sys.modules and getattr(sys.modules[PACKAGE], "_twin_shim", False):
        return sys.modules[PACKAGE]
    root = repo_root() / "custom_components"
    pkg_dir = root / "alpha_ems_manager"
    if not pkg_dir.is_dir():
        raise ImportError(f"production package not found at {pkg_dir}")
    if not _homeassistant_available():
        for name in [n for n in sys.modules if n == "homeassistant" or n.startswith("homeassistant.")]:
            del sys.modules[name]
        _stub("homeassistant", [])
        _stub("homeassistant.core", HomeAssistant=type("HomeAssistant", (), {}))
        _stub("homeassistant.helpers", [])
        _stub("homeassistant.helpers.storage", Store=_Store)
    if "custom_components" not in sys.modules:
        _stub("custom_components", [str(root)])
    pkg = _stub(PACKAGE, [str(pkg_dir)], _twin_shim=True)
    importlib.import_module(f"{PACKAGE}.economic")
    importlib.import_module(f"{PACKAGE}.reserve")
    importlib.import_module(f"{PACKAGE}.simulation")
    return pkg
