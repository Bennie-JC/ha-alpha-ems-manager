"""The shared EMS core must be importable without Home Assistant."""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

PKG_DIR = (
    Path(__file__).resolve().parents[2] / "custom_components" / "alpha_ems_manager"
)
EMS_DIR = PKG_DIR / "ems"
# ems/forecast is excluded on purpose: it will hold HA adapters next to pure code.
#: HA adapters that live next to the pure tariff code, by path under ``ems/``:
#: the opt-in remote registry fetch (default off) needs the HA session, store and
#: timer. Everything else under the pure subpackages stays Home Assistant free.
HA_ADAPTERS = frozenset({"tariffs/registry_source.py", "outage/store.py"})
PURE_SUBPACKAGES = (
    "tariffs",
    "assets",
    "optimizer",
    "prices",
    "outage",
    "ev",
    "energy",
    "health",
)
SUBPACKAGES = (
    "tariffs",
    "assets",
    "forecast",
    "optimizer",
    "planner",
    "execution",
    "insight",
    "prices",
    "outage",
    "ev",
    "energy",
    "health",
)


def scan_tree(root: Path) -> list[str]:
    """Return violations: homeassistant or absolute custom_components imports."""
    found: list[str] = []
    for sub in PURE_SUBPACKAGES:
        for path in sorted((root / sub).rglob("*.py")):
            if path.relative_to(root).as_posix() in HA_ADAPTERS:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for name in names:
                    top = name.split(".")[0]
                    if top in ("homeassistant", "custom_components"):
                        found.append(f"{path.relative_to(root)}:{node.lineno}: {name}")
    return found


def test_core_tree_is_pure() -> None:
    assert scan_tree(EMS_DIR) == []


def test_scanner_flags_homeassistant_import(tmp_path: Path) -> None:
    copy = tmp_path / "ems"
    shutil.copytree(EMS_DIR, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "optimizer" / "bad.py").write_text("import homeassistant\n")
    (copy / "tariffs" / "bad2.py").write_text("from custom_components.x import y\n")
    found = scan_tree(copy)
    assert any("optimizer/bad.py" in f for f in found)
    assert any("tariffs/bad2.py" in f for f in found)


def test_scanner_flags_homeassistant_import_in_prices(tmp_path: Path) -> None:
    copy = tmp_path / "ems"
    shutil.copytree(EMS_DIR, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "prices" / "bad.py").write_text("import homeassistant\n")
    assert any("prices/bad.py" in f for f in scan_tree(copy))


def test_ems_init_is_docstring_only() -> None:
    tree = ast.parse((EMS_DIR / "__init__.py").read_text(encoding="utf-8"))
    assert len(tree.body) == 1
    assert isinstance(tree.body[0], ast.Expr)
    assert isinstance(tree.body[0].value, ast.Constant)
    assert isinstance(tree.body[0].value.value, str)


def test_import_without_homeassistant() -> None:
    code = textwrap.dedent(
        f"""
        import importlib, sys, types
        sys.modules["homeassistant"] = None
        parent = types.ModuleType("custom_components.alpha_ems_manager")
        parent.__path__ = [{str(PKG_DIR)!r}]
        sys.modules["custom_components"] = types.ModuleType("custom_components")
        sys.modules["custom_components"].__path__ = []
        sys.modules["custom_components.alpha_ems_manager"] = parent
        base = "custom_components.alpha_ems_manager.ems"
        importlib.import_module(base + ".optimizer")
        for sub in {SUBPACKAGES!r}:
            importlib.import_module(base + "." + sub)
        print("ok")
        """
    )
    res = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    assert "ok" in res.stdout


@pytest.mark.parametrize("sub", SUBPACKAGES)
def test_subpackage_has_init(sub: str) -> None:
    assert (EMS_DIR / sub / "__init__.py").is_file()
