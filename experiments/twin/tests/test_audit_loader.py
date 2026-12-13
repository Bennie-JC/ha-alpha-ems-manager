"""Audit loader on the SYNTHETIC fixture: schema, gaps, duplicates, DST, hashes."""

import ast
import hashlib
import json
import shutil
from pathlib import Path

import pandas as pd
import pytest
from twin import audit_loader as al

FIX = Path(__file__).parent / "fixtures" / "audit"
TWIN = Path(__file__).resolve().parents[1] / "twin"


@pytest.fixture
def snap(tmp_path):
    d = tmp_path / "snap"
    shutil.copytree(FIX, d, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return d


def test_frame_has_documented_columns_and_quarter_index(snap):
    frame, _ = al.load_snapshot_dir(snap)
    assert list(frame.columns) == list(al.FRAME_COLUMNS)
    assert len(frame) == 96
    assert str(frame.index.tz) == al.TZ
    assert (frame.index.to_series().diff().dropna() == pd.Timedelta("15min")).all()


def test_gap_and_duplicate_are_counted_not_filled(snap):
    frame, meta = al.load_snapshot_dir(snap)
    dq = meta["data_quality"]
    assert dq["statistics_gap_quarters"] == 1
    assert dq["statistics_duplicate_rows"] == 1
    assert frame["load_kwh"].isna().sum() == 1
    assert pd.isna(frame["load_kwh"].iloc[40])
    assert frame["load_kwh"].notna().sum() == 95


def test_history_and_diagnostics_use_last_value_per_quarter(snap):
    frame, meta = al.load_snapshot_dir(snap)
    assert frame["battery_soc_pct"].iloc[1] == 53.0  # minutes 20 and 21: last wins
    assert frame["decision"].iloc[4] == "charge" and frame["target_w"].iloc[4] == 600
    assert pd.isna(frame["battery_soc_pct"].iloc[2])  # not forward-filled
    assert meta["data_quality"]["history_empty_quarters"] == 96 - 3
    assert meta["data_quality"]["diagnostics_empty_quarters"] == 96 - 2


def test_sha256_of_every_input_is_recorded(snap):
    _, meta = al.load_snapshot_dir(snap)
    assert set(meta["input_sha256"]) == set(al.INPUT_NAMES)
    for n, h in meta["input_sha256"].items():
        assert h == hashlib.sha256((snap / n).read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("day", "rows"), [("2001-03-25", 92), ("2001-10-28", 100), ("2001-03-05", 96)]
)
def test_dst_days_have_92_or_100_quarters(snap, day, rows):
    start = pd.Timestamp(day, tz=al.TZ)
    end = (pd.Timestamp(day) + pd.Timedelta(days=1)).tz_localize(al.TZ)
    idx = pd.date_range(start, end, freq="15min", inclusive="left")
    assert len(idx) == rows  # sanity: UTC steps over the local day
    pd.DataFrame(
        {
            "start": [t.isoformat() for t in idx],
            "pv_kwh": 0.1,
            "load_kwh": 0.1,
            "grid_import_kwh": 0.1,
            "grid_export_kwh": 0.0,
        }
    ).to_csv(snap / al.STATISTICS_NAME, index=False)
    frame, meta = al.load_snapshot_dir(snap)
    assert len(frame) == rows
    assert meta["data_quality"]["statistics_gap_quarters"] == 0
    assert meta["data_quality"]["statistics_duplicate_rows"] == 0


def test_naive_timestamps_are_refused_without_echoing_values(snap):
    (snap / al.STATISTICS_NAME).write_text(
        "start,pv_kwh,load_kwh,grid_import_kwh,grid_export_kwh\n"
        "2001-03-05T00:00:00,1,1,1,1\n"
    )
    with pytest.raises(ValueError, match="UTC offset") as e:
        al.load_snapshot_dir(snap)
    assert "2001" not in str(e.value)


def test_missing_required_column_and_missing_file_are_refused(snap):
    (snap / al.HISTORY_NAME).write_text("time,price_eur_kwh\n")
    with pytest.raises(ValueError, match="required columns missing"):
        al.load_snapshot_dir(snap)
    (snap / al.HISTORY_NAME).unlink()
    with pytest.raises(ValueError, match="required input file missing"):
        al.load_snapshot_dir(snap)


def test_unknown_columns_and_keys_are_tolerated(snap):
    df = pd.read_csv(snap / al.STATISTICS_NAME)
    df["extra"] = 1
    df.to_csv(snap / al.STATISTICS_NAME, index=False)
    frame, _ = al.load_snapshot_dir(snap)
    assert "extra" not in frame.columns


def test_non_numeric_values_are_refused_without_echo(snap):
    df = pd.read_csv(snap / al.STATISTICS_NAME)
    df["pv_kwh"] = df["pv_kwh"].astype(object)
    df.loc[0, "pv_kwh"] = "SECRETVALUE"
    df.to_csv(snap / al.STATISTICS_NAME, index=False)
    with pytest.raises(ValueError, match="non-numeric") as e:
        al.load_snapshot_dir(snap)
    assert "SECRETVALUE" not in str(e.value)


def test_no_network_or_home_assistant_imports():
    banned = {
        "socket", "ssl", "requests", "urllib", "urllib3", "http", "httpx",
        "aiohttp", "websocket", "websockets", "homeassistant",
        "custom_components", "ftplib", "smtplib",
    }  # fmt: skip
    for name in ("audit_loader.py", "audit_private_run.py"):
        tree = ast.parse((TWIN / name).read_text())
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                mods = [node.module]
            for m in mods:
                assert m.split(".")[0] not in banned, (name, m)


def test_fixture_summary_is_json_serialisable(snap):
    _, meta = al.load_snapshot_dir(snap)
    json.dumps(meta)
