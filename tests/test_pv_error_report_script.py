"""PV error report script: privacy rules, schema errors, sha256, imports."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "pv_error_report.py"
ENTITY_ID = re.compile(r"[A-Za-z_]+\.[A-Za-z_][A-Za-z0-9_]*")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )


def _day(i: int, scale: float = 1.0, eur=0.5) -> dict:
    n = 96
    act = [
        round(max(0.0, 1.0 - abs(q - 48) / 20.0) * scale, 4) if 28 <= q <= 68 else 0.0
        for q in range(n)
    ]
    return {
        "day": f"2026-12-{i + 1:02d}",
        "predicted": [round(a * 1.1, 4) for a in act],
        "actual": act,
        "status": ["valid" if 28 <= q <= 68 else "night" for q in range(n)],
        "daylight": "".join("1" if 28 <= q <= 68 else "0" for q in range(n)),
        "missed_forecast_eur": eur,
    }


def _write(tmp_path: Path, days: list[dict], name: str = "in.json") -> Path:
    p = tmp_path / name
    p.write_text(json.dumps({"days": days}), encoding="utf-8")
    return p


def test_report_prints_aggregates_and_sha(tmp_path: Path) -> None:
    p = _write(tmp_path, [_day(i, eur=None if i == 0 else 1.0) for i in range(4)])
    r = _run("--data", str(p))
    assert r.returncode == 0, r.stderr
    sha = hashlib.sha256(p.read_bytes()).hexdigest()
    assert f"input sha256: {sha}" in r.stdout
    assert "| morning |" in r.stdout and "| afternoon |" in r.stdout
    assert "sum of missed_forecast_eur: 3.00" in r.stdout
    assert "days without a value (not counted as 0): 1" in r.stdout
    assert not ENTITY_ID.search(r.stdout)
    for key in ("predicted", 'missed_forecast_eur":', "daylight"):
        assert key not in r.stdout.replace("sum of missed_forecast_eur", "")


def test_groups_under_three_days_hide_figures(tmp_path: Path) -> None:
    p = _write(tmp_path, [_day(0), _day(1)])
    r = _run("--data", str(p))
    assert r.returncode == 0
    assert (
        "| morning | 2 | n<3 | n<3 | n<3 |" in r.stdout
        or "| midday | 2 | n<3" in r.stdout
    )
    assert "%" not in r.stdout.split("## Per day part")[1].split("## Missed")[0]


def test_out_inside_git_tree_refused_and_nothing_written(tmp_path: Path) -> None:
    p = _write(tmp_path, [_day(i) for i in range(3)])
    target = REPO / "pv_report_must_not_exist.md"
    r = _run("--data", str(p), "--out", str(target))
    assert r.returncode != 0
    assert not target.exists()


def test_out_outside_git_tree_written(tmp_path: Path) -> None:
    p = _write(tmp_path, [_day(i) for i in range(3)])
    out = tmp_path / "report.md"
    r = _run("--data", str(p), "--out", str(out))
    assert r.returncode == 0, r.stderr
    assert out.read_text().startswith("# PV forecast error report")
    assert r.stdout.strip() == "ok"


def test_entity_id_like_string_rejects_input(tmp_path: Path) -> None:
    d = _day(0)
    d["status"][0] = "sensor.secret_thing"
    r = _run("--data", str(_write(tmp_path, [d])))
    assert r.returncode == 2
    assert "secret_thing" not in r.stdout + r.stderr


def test_entity_id_like_key_rejects_input(tmp_path: Path) -> None:
    d = _day(0)
    d["sensor.secret_key"] = 1
    r = _run("--data", str(_write(tmp_path, [d])))
    assert r.returncode == 2
    assert "secret_key" not in r.stdout + r.stderr


def test_bad_schema_is_one_line_error(tmp_path: Path) -> None:
    d = _day(0)
    d["actual"] = d["actual"][:-1]
    r = _run("--data", str(_write(tmp_path, [d])))
    assert r.returncode == 2 and r.stderr.startswith("error: ")
    assert _run("--data", str(tmp_path / "missing.json")).returncode == 2


def test_script_imports_nothing_that_writes() -> None:
    src = SCRIPT.read_text()
    for banned in ("homeassistant", "Store", "pv_forecast", "shutil", "hass"):
        assert f"import {banned}" not in src and f"{banned} import" not in src
    assert src.count(".write_text(") == 1  # only --out
