"""scripts/coverage_report.py lists never-imported source files as 0%."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "coverage_report.py"


def _load():
    spec = importlib.util.spec_from_file_location("coverage_report", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_unimported_source_files_show_as_zero_and_outside_files_are_left_out(
    tmp_path, monkeypatch, capsys
):
    pkg = tmp_path / "pkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "used.py").write_text("def f():\n    return 1\n\n\nf()\n")
    (pkg / "sub" / "never.py").write_text("x = 1\ny = 2\n")
    (tmp_path / "other.py").write_text("z = 1\n")
    (tmp_path / ".coveragerc").write_text(
        "[run]\nsource = pkg\nrelative_files = true\n"
    )
    monkeypatch.chdir(tmp_path)

    # A subprocess keeps this test from touching the shard's own coverage run.
    subprocess.run(
        [sys.executable, "-m", "coverage", "run", "pkg/used.py"],
        cwd=tmp_path,
        check=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("COV")},
    )

    monkeypatch.setattr(sys, "argv", ["coverage_report"])
    assert _load().main() == 0
    out = capsys.readouterr().out
    assert "`pkg/sub/never.py` | 2 | 2 | 0.0%" in out
    assert "`pkg/used.py` | 3 | 0 | 100.0%" in out
    assert "other.py" not in out
    # Lowest first: the 0% file precedes the fully covered one.
    assert out.index("never.py") < out.index("used.py")
