"""Shielded EmsLP private run: refusals before data is opened, allow-list, guards, determinism (SYNTHETIC fixture)."""

import json
import re
import shutil
from argparse import Namespace
from pathlib import Path

import pytest
from twin import ems_private_run as epr
from twin import private_run

FIX = Path(__file__).parent / "fixtures" / "private_like"
SEEDED = ("sensor.x_power", "number.seeded_battery_soc", "input_boolean.zz_ev")


@pytest.fixture(scope="module")
def seeded_data(tmp_path_factory):
    """Copy of the synthetic fixture with entity-like strings added to every private file."""
    root = tmp_path_factory.mktemp("data") / "private"
    shutil.copytree(FIX, root)
    for p in (root / "ha_storage").iterdir():
        obj = json.loads(p.read_text())
        obj["seeded_names"] = list(SEEDED)
        obj["data"]["sensor.x_power"] = {"entity": "number.seeded_battery_soc"}
        p.write_text(json.dumps(obj))
    return root


@pytest.fixture(scope="module")
def run_dirs(seeded_data, tmp_path_factory):
    """Two runs with the same seed. The current-DP strategy replans once a day on a coarse bucket here, only to keep the test fast."""
    real = private_run.strategy_args
    private_run.strategy_args = lambda a: Namespace(**{**vars(real(a)), "dp_replan_every": 96, "dp_bucket_kwh": 1.0})
    try:
        yield from _two_runs(seeded_data, tmp_path_factory)
    finally:
        private_run.strategy_args = real


def _two_runs(seeded_data, tmp_path_factory):
    outs = []
    for _ in range(2):
        out = tmp_path_factory.mktemp("out")
        assert epr.main(["--data", str(seeded_data), "--out", str(out / "res"), "--seed", "7"]) == 0
        outs.append(out / "res")
    yield outs


@pytest.fixture
def summary(run_dirs):
    return json.loads((run_dirs[0] / epr.OUT_NAME).read_text())


def keyset(obj):
    if isinstance(obj, dict):
        return {k: keyset(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return tuple(sorted({k for row in obj for k in row}))
    return None


def test_key_set_equals_allow_list(summary):
    assert keyset(summary) == epr.ALLOWED_KEYS


def test_input_hashes_and_check_output(summary):
    assert set(summary["input_sha256"]) == {"prices", "load", "pv", "config"}
    assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in summary["input_sha256"].values())
    private_run.check_output(summary)


def test_only_the_summary_is_written(run_dirs):
    assert [p.name for p in run_dirs[0].iterdir()] == [epr.OUT_NAME]


def test_no_entity_like_string_reaches_output(run_dirs):
    text = (run_dirs[0] / epr.OUT_NAME).read_text()
    assert not private_run.ENTITY_TOKEN.search(text.replace("e.g.", ""))
    for s in SEEDED:
        assert s not in text and s.split(".")[1] not in text


def test_months_capped_and_integer_indexed(summary):
    for rows in summary["months"].values():
        assert len(rows) <= 12
        for r in rows:
            assert isinstance(r["month_index"], int) and 1 <= r["month_index"] <= 12
            assert isinstance(r["days"], int) and r["days"] >= private_run.MIN_MONTH_DAYS


def test_thin_months_are_hidden():
    import pandas as pd

    idx = [f"2026-10-{d:02d}" for d in range(1, 5)] + [f"2026-11-{d:02d}" for d in range(1, 7)]
    daily = pd.DataFrame({"grid_cost_eur": 1.0, "degradation_eur": 0.5}, index=idx)
    assert epr._monthly(daily) == [{"month_index": 11, "days": 6, "net_eur": 9.0}]


def test_same_seed_is_byte_identical(run_dirs):
    a, b = (d / epr.OUT_NAME for d in run_dirs)
    assert a.read_bytes() == b.read_bytes()


def test_schema_rejects_extra_and_missing_keys(summary):
    extra = json.loads(json.dumps(summary))
    extra["strategies"]["ems_lp"]["hourly"] = 1
    with pytest.raises(ValueError, match="unexpected keys"):
        epr.check_schema(extra)
    extra = json.loads(json.dumps(summary))
    extra["months"]["ems_lp"][0]["date"] = "x"
    with pytest.raises(ValueError, match="row keys"):
        epr.check_schema(extra)
    extra = json.loads(json.dumps(summary))
    del extra["input_sha256"]["pv"]
    with pytest.raises(ValueError, match="unexpected keys"):
        epr.check_schema(extra)


# --- refusals happen before --data is opened (the data path does not exist)
def run_refused(out, data, capsys):
    with pytest.raises(SystemExit) as e:
        epr.main(["--data", str(data), "--out", str(out)])
    assert e.value.code not in (0, None)
    return str(e.value.code)


def test_out_inside_git_refused_without_opening_data(tmp_path, capsys):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    out = tmp_path / "repo" / "sub" / "out"
    assert "inside a git work tree" in run_refused(out, tmp_path / "missing", capsys)
    assert not out.exists()


def test_out_symlink_into_git_refused(tmp_path, capsys):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "repo")
    assert "inside a git work tree" in run_refused(link / "out", tmp_path / "missing", capsys)
    assert not (tmp_path / "repo" / "out").exists()


def test_out_inside_or_equal_to_data_refused(tmp_path, capsys):
    data = tmp_path / "data"
    for out in (data / "o", data):
        assert "data directory" in run_refused(out, data, capsys)
    assert not data.exists()
    link = tmp_path / "dlink"
    link.symlink_to(data, target_is_directory=False)
    assert "data directory" in run_refused(link / "o", data, capsys)


# --- forced bad output: check_output refuses and --out is not created
def good(summary):
    return json.loads(json.dumps(summary))


def test_hourly_profile_rejected_and_out_not_created(summary, tmp_path, monkeypatch):
    bad = good(summary)
    monkeypatch.setattr(epr, "check_schema", lambda r: None)  # isolate check_output
    bad["months"]["ems_lp"] = [{"month_index": 1, "days": 5, "net_eur": float(i)} for i in range(24)]
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="list of 24"):
        epr.write_result(bad, out)
    assert not out.exists()


def test_too_many_keys_rejected_and_out_not_created(summary, tmp_path, monkeypatch):
    bad = good(summary)
    bad["strategies"]["ems_lp"].update({f"k{i}x": 1.0 for i in range(60)})
    monkeypatch.setattr(epr, "check_schema", lambda r: None)  # isolate check_output
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="keys"):
        epr.write_result(bad, out)
    assert not out.exists()
