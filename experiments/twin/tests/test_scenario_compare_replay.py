"""Replay mode of the scenario harness: outside-repo path guard, synthetic default.

Synthetic generated files in a temp dir only."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from twin import scenario_compare as sc_mod
from twin.private_run import REPO_ROOT


def _write(path: Path, n=96, **over):
    q = np.arange(n)
    df = pd.DataFrame(
        {
            "load_kw": 0.4 + 0.1 * (q % 8),
            "pv_kw": np.clip(np.sin((q - 24) / 48 * np.pi), 0, None) * 3,
            "spot_eur_kwh": 0.05 + 0.002 * (q % 24),
        }
    )
    for k, v in over.items():
        df[k] = v
    df.to_csv(path, index=False)
    return path


def test_replay_loads_synthetic_temp_file(tmp_path):
    sc = sc_mod.load_replay(_write(tmp_path / "day.csv"))
    assert sc.name == "replay" and len(sc.load_kw) == 96


def test_inside_repo_path_is_rejected(tmp_path):
    # The guard fires before the file is touched, so nothing is written to the repo.
    inside = REPO_ROOT / "experiments" / "twin" / "does_not_exist_replay.csv"
    with pytest.raises(ValueError, match="inside a git work tree"):
        sc_mod.load_replay(inside)
    assert not inside.exists()


def test_main_rejects_inside_repo_flag(capsys):
    with pytest.raises(SystemExit) as e:
        sc_mod.main(["--replay", str(REPO_ROOT / "README.md")])
    assert "git work tree" in str(e.value)


def test_env_variable_supplies_path(tmp_path, monkeypatch, capsys):
    p = _write(tmp_path / "day.csv")
    monkeypatch.setenv("TWIN_REPLAY", str(p))
    assert sc_mod.main(["--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["scenario"] == "replay"


def test_flag_runs_and_writes_nothing_under_repo(tmp_path, capsys):
    p = _write(tmp_path / "day.csv")
    twin = REPO_ROOT / "experiments" / "twin"
    before = {q for q in twin.rglob("*") if "/." not in str(q)}
    assert sc_mod.main(["--replay", str(p), "--format", "json"]) == 0
    assert {q for q in twin.rglob("*") if "/." not in str(q)} == before
    assert str(p) not in capsys.readouterr().out


def test_without_replay_runs_synthetic(monkeypatch, capsys):
    monkeypatch.delenv("TWIN_REPLAY", raising=False)
    assert sc_mod.main(["--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["scenario"] == "tie_3515_345"


@pytest.mark.parametrize(
    "kw",
    [{"n": 95}, {"load_kw": float("nan")}, {"pv_kw": -1.0}],
)
def test_bad_files_refused(tmp_path, kw):
    with pytest.raises(ValueError, match="replay"):
        sc_mod.load_replay(_write(tmp_path / "d.csv", **kw))


def test_missing_column_and_missing_file(tmp_path):
    pd.DataFrame({"x": range(96)}).to_csv(tmp_path / "d.csv", index=False)
    with pytest.raises(ValueError, match="columns"):
        sc_mod.load_replay(tmp_path / "d.csv")
    with pytest.raises(ValueError, match="readable"):
        sc_mod.load_replay(tmp_path / "nope.csv")
