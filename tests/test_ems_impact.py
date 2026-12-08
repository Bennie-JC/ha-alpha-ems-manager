"""Impact mapping of scripts/ems_impact.py against a temporary git repo."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ems_impact.py"
COMP = "custom_components/alpha_ems_manager"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _write(root: Path, rel: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x\n")


def _run(tmp_path: Path, base_files: list[str], changed: list[str]) -> dict:
    _git(tmp_path, "init", "-q", "-b", "base")
    for rel in base_files:
        _write(tmp_path, rel)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "pr")
    for rel in changed:
        _write(tmp_path, rel)
        p = tmp_path / rel
        p.write_text("changed\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "pr")
    spec = importlib.util.spec_from_file_location("ems_impact", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ems_impact"] = mod
    spec.loader.exec_module(mod)
    return mod.impact(mod.changed_files("base", tmp_path), tmp_path)


def test_docs_only_is_not_code(tmp_path):
    r = _run(tmp_path, ["tests/test_metadata.py"], ["docs/a.txt", "README.md"])
    assert r == {"code": False, "twin": False, "tests": []}


def test_twin_only(tmp_path):
    r = _run(tmp_path, ["tests/test_metadata.py"], ["experiments/twin/twin/a.py"])
    assert r["code"] is False
    assert r["twin"] is True
    assert r["tests"] == []


def test_optimizer_selects_existing_tests(tmp_path):
    r = _run(
        tmp_path,
        ["tests/ems/test_optimizer_lp.py", "tests/ems/test_other.py"],
        [f"{COMP}/ems/optimizer/lp.py"],
    )
    assert r["code"] is True
    assert r["twin"] is True
    assert r["tests"] == ["tests/ems/test_optimizer_lp.py"]


def test_no_tests_ems_dir_selects_fallback_only(tmp_path):
    r = _run(
        tmp_path,
        ["tests/test_metadata.py"],
        [f"{COMP}/ems/optimizer/lp.py"],
    )
    assert r["tests"] == ["tests/test_metadata.py"]


def test_module_maps_to_prefix_tests(tmp_path):
    r = _run(
        tmp_path,
        ["tests/test_plan.py", "tests/test_plan_more.py", "tests/test_x.py"],
        [f"{COMP}/plan.py"],
    )
    assert r["tests"] == ["tests/test_plan.py", "tests/test_plan_more.py"]


def test_changed_test_maps_to_itself(tmp_path):
    r = _run(tmp_path, ["tests/test_metadata.py"], ["tests/test_foo.py"])
    assert r["tests"] == ["tests/test_foo.py"]


def test_unmapped_code_selects_metadata(tmp_path):
    r = _run(tmp_path, ["tests/test_metadata.py"], [".github/workflows/x.yml"])
    assert r["code"] is True
    assert r["tests"] == ["tests/test_metadata.py"]


def test_fallback_not_selected_when_missing(tmp_path):
    r = _run(tmp_path, ["README.md"], [".github/workflows/x.yml"])
    assert r["tests"] == []


def test_render():
    spec = importlib.util.spec_from_file_location("ems_impact_r", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.render({"code": True, "twin": False, "tests": ["a.py", "b.py"]}) == [
        "code=true",
        "twin=false",
        "tests=a.py b.py",
    ]
