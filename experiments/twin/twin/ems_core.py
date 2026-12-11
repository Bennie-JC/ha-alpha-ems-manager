"""Load the shared EMS-NG core (``ems.optimizer``, ``ems.assets``, ``ems.tariffs``).

The twin tests the production code: this goes through the integration shim, so the
core subpackages are the real files under ``custom_components/alpha_ems_manager/ems``.
"""

from __future__ import annotations

import importlib
from types import ModuleType

from . import integration_shim

CORE_SUBPACKAGES = ("optimizer", "assets", "tariffs")


def load_ems(name: str = "optimizer") -> ModuleType:
    """Return ``ems.<name>`` of the production package (default: the optimizer)."""
    if name not in CORE_SUBPACKAGES:
        raise ValueError(f"unknown core subpackage {name!r}; expected one of {CORE_SUBPACKAGES}")
    integration_shim.load()
    return importlib.import_module(f"{integration_shim.PACKAGE}.ems.{name}")
