"""The twin loads the shared EMS core without Home Assistant."""

import subprocess
import sys
import textwrap
from pathlib import Path

from twin import ems_core, integration_shim

TWIN_DIR = Path(__file__).resolve().parents[1]

_SCRIPT = textwrap.dedent(
    """
    import importlib.abc, json, sys

    class Block(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name == "homeassistant" or name.startswith("homeassistant."):
                raise ImportError(f"blocked: {name}")
            return None

    sys.meta_path.insert(0, Block())
    from twin import ems_core, integration_shim
    integration_shim.load()
    before = set(sys.modules)
    mods = {n: ems_core.load_ems(n) for n in ems_core.CORE_SUBPACKAGES}
    added = sorted(n for n in set(sys.modules) - before
                   if n == "homeassistant" or n.startswith("homeassistant."))
    print(json.dumps({"added": added, "files": {n: m.__file__ for n, m in mods.items()}}))
    """
)


def _run():
    import json

    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT], cwd=TWIN_DIR, capture_output=True, text=True, timeout=120
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_core_loads_with_homeassistant_blocked_and_adds_no_ha_module():
    out = _run()
    assert out["added"] == []


def test_loaded_modules_are_the_production_files():
    out = _run()
    prod = integration_shim.repo_root() / "custom_components" / "alpha_ems_manager" / "ems"
    for name, file in out["files"].items():
        assert Path(file).resolve() == (prod / name / "__init__.py").resolve()


def test_in_process_load_exposes_optimizer_api():
    mod = ems_core.load_ems()
    assert hasattr(mod, "build_and_solve")
    assert Path(mod.__file__).parent.name == "optimizer"


def test_unknown_subpackage_rejected():
    import pytest

    with pytest.raises(ValueError):
        ems_core.load_ems("planner")
