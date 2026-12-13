"""Audit CLI: --out refusals happen before any read or write (SYNTHETIC)."""

import json
import shutil
from pathlib import Path

import pytest
from twin import audit_private_run as apr

FIX = Path(__file__).parent / "fixtures" / "audit"
REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    shutil.copytree(FIX, d, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return d


@pytest.fixture
def no_read(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("data was read despite a refused --out")

    monkeypatch.setattr(apr, "load_snapshot_dir", boom)


def test_out_inside_repo_is_refused_and_nothing_created(data, no_read):
    out = REPO / "experiments" / "twin" / "audit_guard_probe_out"
    with pytest.raises(SystemExit, match="git work tree"):
        apr.main(["--data", str(data), "--out", str(out)])
    assert not out.exists()


def test_out_inside_data_dir_is_refused_and_nothing_created(data, no_read):
    out = data / "res"
    with pytest.raises(SystemExit, match="data directory"):
        apr.main(["--data", str(data), "--out", str(out)])
    assert not out.exists()


def test_out_equal_to_data_dir_is_refused(data, no_read):
    with pytest.raises(SystemExit, match="data directory"):
        apr.main(["--data", str(data), "--out", str(data)])


def test_symlinked_out_into_data_dir_is_refused(data, tmp_path, no_read):
    link = tmp_path / "link"
    link.symlink_to(data)
    with pytest.raises(SystemExit, match="data directory"):
        apr.main(["--data", str(data), "--out", str(link / "res")])
    assert not (data / "res").exists()


def test_symlinked_out_into_repo_is_refused(data, tmp_path, no_read):
    link = tmp_path / "repolink"
    link.symlink_to(REPO)
    with pytest.raises(SystemExit, match="git work tree"):
        apr.main(["--data", str(data), "--out", str(link / "probe_out")])
    assert not (REPO / "probe_out").exists()


def test_valid_out_writes_only_the_summary(data, tmp_path):
    out = tmp_path / "res"
    assert apr.main(["--data", str(data), "--out", str(out)]) == 0
    assert [p.name for p in out.iterdir()] == [apr.OUT_NAME]
    res = json.loads((out / apr.OUT_NAME).read_text())
    assert res["quarters"] == 96
    assert res["data_quality"]["statistics_gap_quarters"] == 1
    assert set(res["input_sha256"]) == set(apr.ALLOWED_KEYS["input_sha256"])


def test_data_required(tmp_path, monkeypatch):
    monkeypatch.delenv("TWIN_PRIVATE_DATA", raising=False)
    with pytest.raises(SystemExit, match="--data is required"):
        apr.main(["--out", str(tmp_path / "o")])


def test_schema_guard_refuses_unexpected_keys(data, tmp_path):
    res = apr.build_result(data)
    res["extra"] = 1
    with pytest.raises(ValueError, match="unexpected keys"):
        apr.write_result(res, tmp_path / "o")
    assert not (tmp_path / "o").exists()
