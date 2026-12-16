"""Import bootstrap: use the integration's ``ems`` package without Home Assistant.

Importing ``custom_components.alpha_ems_manager.ems.*`` normally runs the
integration ``__init__``, which imports ``homeassistant``. This module
registers stub parent packages in ``sys.modules`` (the technique of
``tests/ems/test_core_purity.py``) so the pure ``ems`` subpackages import
without it. Every integration import of the tool goes through
:func:`import_integration` and nothing else.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PKG_DIR = REPO_ROOT / "custom_components" / "alpha_ems_manager"
PARENT = "custom_components"
PACKAGE = f"{PARENT}.alpha_ems_manager"


def install_stubs() -> None:
    """Register the stub parent modules unless a package is already loaded."""
    if PACKAGE in sys.modules:
        return
    parent = types.ModuleType(PARENT)
    parent.__path__ = []
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(PKG_DIR)]
    sys.modules.setdefault(PARENT, parent)
    sys.modules[PACKAGE] = package


def import_integration(name: str) -> Any:
    """Import ``custom_components.alpha_ems_manager.<name>`` (e.g. ``ems.x.y``)."""
    install_stubs()
    return importlib.import_module(f"{PACKAGE}.{name}")
