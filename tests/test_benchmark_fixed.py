"""Unit tests for scripts/benchmark_fixed.py (synthetic fixture only)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "benchmark_fixed", ROOT / "scripts/benchmark_fixed.py"
)
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)

SECRET = "SECRET-CONTENT-123"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def fx(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.csv").write_text(SECRET + "a")
    (inputs / "b.csv").write_text(SECRET + "b")
    manifest = {
        "manifest_version": "t-v1",
        "harness": {"commit": "h" * 40},
        "inputs": [
            {"file_name": n, "sha256": _sha((SECRET + n[0]).encode())}
            for n in ("a.csv", "b.csv")
        ],
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    return mpath, inputs, manifest


def _row(mpath):
    return bf.build_row(
        version="beta.1",
        commit="c" * 40,
        manifest_path=mpath,
        eur_per_year={"s1": 1.5},
        cycles=10.0,
        wear_eur=2.0,
        runtime_s=3.0,
    )


def test_verify_ok(fx):
    mpath, inputs, _ = fx
    assert bf.verify_inputs(mpath, inputs) == []


def test_verify_changed_byte_names_file(fx):
    mpath, inputs, _ = fx
    (inputs / "b.csv").write_text(SECRET + "X")
    problems = bf.verify_inputs(mpath, inputs)
    assert len(problems) == 1 and problems[0].startswith("differs: b.csv")


def test_verify_missing(fx):
    mpath, inputs, _ = fx
    (inputs / "a.csv").unlink()
    assert bf.verify_inputs(mpath, inputs) == ["missing: a.csv"]


def test_verify_ambiguous(fx):
    mpath, inputs, _ = fx
    (inputs / "sub").mkdir()
    (inputs / "sub" / "a.csv").write_text(SECRET + "a")
    problems = bf.verify_inputs(mpath, inputs)
    assert len(problems) == 1
    assert problems[0].startswith("ambiguous: a.csv")
    assert "sub/a.csv" in problems[0]


def test_verify_only_in_subdirectory_passes(fx):
    mpath, inputs, _ = fx
    (inputs / "sub").mkdir()
    (inputs / "a.csv").rename(inputs / "sub" / "a.csv")
    assert bf.verify_inputs(mpath, inputs) == []


def test_duplicate_file_name_rejected_before_hashing(fx, monkeypatch):
    mpath, inputs, manifest = fx
    manifest["inputs"].append(dict(manifest["inputs"][0]))
    mpath.write_text(json.dumps(manifest))
    monkeypatch.setattr(
        bf, "file_sha256", lambda p: pytest.fail("hashed before rejection")
    )
    problems = bf.verify_inputs(mpath, inputs)
    assert problems == ["duplicate file_name in manifest: a.csv"]


def test_manifest_hash_key_order_and_value_change(fx, tmp_path):
    mpath, _, manifest = fx
    reordered = tmp_path / "m2.json"
    reordered.write_text(json.dumps(dict(reversed(list(manifest.items())))))
    assert bf.manifest_hash(mpath) == bf.manifest_hash(reordered)
    manifest["manifest_version"] = "t-v2"
    changed = tmp_path / "m3.json"
    changed.write_text(json.dumps(manifest))
    assert bf.manifest_hash(mpath) != bf.manifest_hash(changed)


def test_build_row_has_all_fields(fx):
    row = _row(fx[0])
    assert set(row) == set(bf.ROW_FIELDS)
    assert row["manifest_hash"] == bf.manifest_hash(fx[0])
    assert row["manifest_version"] == "t-v1"
    assert row["harness_commit"] == "h" * 40


def test_append_row_creates_and_appends(fx, tmp_path):
    mpath = fx[0]
    hist = tmp_path / "history.jsonl"
    first = _row(mpath)
    bf.append_row(first, hist, mpath)
    first_line = hist.read_text().splitlines(keepends=True)[0]
    second = dict(first, version="beta.2")
    bf.append_row(second, hist, mpath)
    lines = hist.read_text().splitlines(keepends=True)
    assert len(lines) == 2 and all(line.endswith("\n") for line in lines)
    assert lines[0] == first_line
    assert json.loads(lines[0]) == first
    assert json.loads(lines[1])["version"] == "beta.2"


def test_append_row_stale_hash_refused(fx, tmp_path):
    mpath = fx[0]
    hist = tmp_path / "history.jsonl"
    bf.append_row(_row(mpath), hist, mpath)
    before = hist.read_bytes()
    with pytest.raises(ValueError, match="manifest_hash"):
        bf.append_row(dict(_row(mpath), manifest_hash="0" * 64), hist, mpath)
    assert hist.read_bytes() == before


def test_append_row_stale_hash_creates_nothing(fx, tmp_path):
    hist = tmp_path / "history.jsonl"
    with pytest.raises(ValueError, match="manifest_hash"):
        bf.append_row(dict(_row(fx[0]), manifest_hash="0" * 64), hist, fx[0])
    assert not hist.exists()


def test_cli_verify_exit_codes_and_no_content(fx, capsys):
    mpath, inputs, _ = fx
    args = ["verify", "--manifest", str(mpath), "--inputs-dir", str(inputs)]
    assert bf.main(args) == 0
    (inputs / "b.csv").write_text(SECRET + "X")
    assert bf.main(args) == 1
    out = capsys.readouterr().out
    assert "b.csv" in out and SECRET not in out


def test_cli_manifest_hash_prints_hash(fx, capsys):
    assert bf.main(["manifest-hash", "--manifest", str(fx[0])]) == 0
    assert capsys.readouterr().out.strip() == bf.manifest_hash(fx[0])


def test_no_append_subcommand():
    parser = bf.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["append"])


def test_history_file_is_empty_and_default_path():
    assert (ROOT / bf.DEFAULT_HISTORY).read_bytes() == b""
