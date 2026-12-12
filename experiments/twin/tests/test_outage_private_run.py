"""Outage private-run: fixture run, refusals, output guards (SYNTHETIC values only)."""

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from twin import outage_private_run as opr
from twin.private_run import MIN_MONTH_DAYS

FIX = Path(__file__).parent / "fixtures" / "outage_snapshot"
ENTITY = re.compile(r"[a-z_]+\.[a-z0-9_]+", re.I)


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    shutil.copytree(FIX, d, ignore=shutil.ignore_patterns("generate.py"))
    return d


def test_fixture_run_produces_aggregate(data, tmp_path):
    out = tmp_path / "out"
    result = opr.run(data, out)
    written = json.loads((out / opr.OUT_NAME).read_text())
    assert written == json.loads(json.dumps(result))
    assert [g["month_index"] for g in written["groups"]] == [1]
    g = written["groups"][0]
    assert g["outage_hours"] > 0  # the outage is really seen
    assert sum(g["mode_hours"].values()) == g["hours"]
    assert any(v > 0 for k, v in g["mode_hours"].items() if k != "normal")


def test_output_has_no_entity_shaped_strings(data, tmp_path):
    out = tmp_path / "out"
    opr.run(data, out)
    text = (out / opr.OUT_NAME).read_text()
    for name in json.loads((data / "roles.json").read_text()).values():
        assert name not in text
    strings = re.findall(r'"([^"]*)"', text)
    assert strings and not [s for s in strings if ENTITY.search(s)]


def test_guard_rejects_entity_id_in_result(data, tmp_path):
    result = opr.build_result(
        opr.load_snapshot(data), dict.fromkeys(opr.INPUT_FILES, "a" * 64)
    )
    opr.validate_result(result)  # the clean result passes
    result["groups"][0]["mode_hours"]["sensor.example_battery"] = 1
    with pytest.raises(ValueError, match="entity"):
        opr.validate_result(result)
    bad = opr.build_result(
        opr.load_snapshot(data), dict.fromkeys(opr.INPUT_FILES, "a" * 64)
    )
    bad["step_s"] = "sensor.example_battery"
    with pytest.raises(ValueError, match="entity"):
        opr.validate_result(bad)


def test_guard_rejects_unknown_keys(data):
    result = opr.build_result(
        opr.load_snapshot(data), dict.fromkeys(opr.INPUT_FILES, "a" * 64)
    )
    result["extra"] = 1
    with pytest.raises(ValueError, match="allow-list"):
        opr.validate_result(result)


def test_refuses_out_inside_git_tree_before_data_is_opened(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    missing = tmp_path / "nope"  # would raise a different error if opened
    with pytest.raises(ValueError, match="git work tree"):
        opr.run(missing, repo / "sub")
    assert not (repo / "sub").exists()


def test_refuses_out_inside_data_dir(data):
    with pytest.raises(ValueError, match="data directory"):
        opr.run(data, data / "out")


def test_cli_refuses_out_in_git_tree(data):
    with pytest.raises(SystemExit, match="git work tree"):
        opr.main(["--data", str(data), "--out", str(Path(__file__).parent / "out_x")])


def test_cli_writes_outside_git(data, tmp_path):
    assert opr.main(["--data", str(data), "--out", str(tmp_path / "o")]) == 0
    assert (tmp_path / "o" / opr.OUT_NAME).is_file()


def test_input_sha256_recorded(data, tmp_path):
    result = opr.run(data, tmp_path / "out")
    assert set(result["input_sha256"]) == set(opr.INPUT_FILES)
    for name, fname in opr.INPUT_FILES.items():
        assert (
            result["input_sha256"][name]
            == hashlib.sha256((data / fname).read_bytes()).hexdigest()
        )
    (data / "roles.json").write_text((data / "roles.json").read_text() + "\n")
    assert (
        opr.run(data, tmp_path / "out2")["input_sha256"]["roles"]
        != result["input_sha256"]["roles"]
    )


def test_thin_groups_hidden(data, tmp_path):
    result = opr.run(data, tmp_path / "out")
    assert result["hidden_groups"] == 1  # the three February days
    assert all(g["days"] >= MIN_MONTH_DAYS for g in result["groups"])
    assert [g["month_index"] for g in result["groups"]] != [1, 2]
    bad = json.loads(json.dumps(result))
    bad["groups"].append(
        {**bad["groups"][0], "month_index": 2, "days": MIN_MONTH_DAYS - 1}
    )
    with pytest.raises(ValueError, match="too few days"):
        opr.validate_result(bad)


def test_missing_input_error_names_no_path_value(data, tmp_path):
    (data / "history.json").unlink()
    with pytest.raises(ValueError, match="history"):
        opr.run(data, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_invalid_roles_rejected(data, tmp_path):
    (data / "roles.json").write_text(json.dumps({"soc": "x"}))
    with pytest.raises(ValueError, match="roles"):
        opr.run(data, tmp_path / "out")
