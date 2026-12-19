"""Wear scenario matrix tool: determinism, wear ordering, privacy, docs pin."""

from __future__ import annotations

import csv
import hashlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import wear_scenario_matrix as m
from tests.replay.harness import synthetic_series

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "docs" / "en" / "wear_scenarios.md"
SCRIPT = REPO / "scripts" / "wear_scenario_matrix.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )


@pytest.fixture(scope="module")
def synthetic_output() -> str:
    r = _run()
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_ac1_table_is_3_by_5_and_deterministic(synthetic_output):
    assert _run().stdout == synthetic_output
    rows = [ln for ln in synthetic_output.splitlines() if ln.startswith("| ")]
    body = [r for r in rows if not r.startswith("| basis")]
    assert len(body) == 6  # 3 bases in each of the two tables
    assert all(len(r.split("|")) - 2 == 6 for r in body)


def _docs_wear_rows() -> dict[str, list[float]]:
    text = DOCS.read_text(encoding="utf-8").split("## Wear")[1]
    return {
        ln.split("|")[1].strip(): [float(c) for c in ln.split("|")[2:-1]]
        for ln in text.splitlines()
        if ln.startswith("| ") and "basis" not in ln
    }


def test_ac2_at_100_throughput_bound_highest_and_marginal_lowest():
    w100 = {b: m.wear_for(b, 100) for b in m.WEAR_BASES}
    assert w100["throughput_bound"] == max(w100.values())
    assert w100["marginal"] == min(w100.values())
    # Strict: no ties at 100 cycles/year.
    assert len(set(w100.values())) == 3


def test_ac2_at_400_marginal_equals_throughput_bound():
    assert m.wear_for("marginal", 400) == pytest.approx(
        m.wear_for("throughput_bound", 400)
    )


def test_ac2_ordering_shows_in_the_committed_table():
    rows = _docs_wear_rows()
    i100, i400 = m.CYCLE_TARGETS.index(100), m.CYCLE_TARGETS.index(400)
    col100 = {b: rows[b][i100] for b in m.WEAR_BASES}
    assert col100["throughput_bound"] == max(col100.values())
    assert col100["marginal"] == min(col100.values())
    assert rows["marginal"][i400] == rows["throughput_bound"][i400]


def test_ac6_scaling_reaches_each_target_or_is_na():
    series = synthetic_series()
    days = len(series[0]) / m.STEPS_PER_DAY
    for target in m.CYCLE_TARGETS:
        f = m.find_scale(series, target, days)
        if f is None:
            continue  # printed as n/a by build_matrix
        cpy = m._cycles_per_year(series, f, days)
        assert abs(cpy - target) / target <= m.TOLERANCE


def test_unreachable_target_prints_na(monkeypatch):
    monkeypatch.setattr(m, "find_scale", lambda *a: None)
    mat = m.build_matrix(synthetic_series(), 0.5)
    assert all(v is None for row in mat["net"].values() for v in row)
    assert m.NA in m.render(mat, 0.5, "synthetic", None, "md")


def test_ac4_docs_have_no_placeholders_dates_or_install_data():
    text = DOCS.read_text(encoding="utf-8")
    assert not re.search(r"<[A-Za-z][^>]*>", text)
    assert "TODO" not in text
    assert not re.search(r"\d{4}-\d{2}-\d{2}", text)
    assert "synthetic" in text
    assert "sha256" not in text


def test_ac5_docs_equal_fresh_synthetic_output(synthetic_output):
    assert DOCS.read_text(encoding="utf-8") == synthetic_output


def _data_file(path: Path, marker: str = "sensor.secret_meter", days: int = 8):
    market, load, pv = synthetic_series(steps=96 * days)
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["market_eur_kwh", "load_kwh", "pv_kwh", marker])
        for row in zip(market, load, pv, strict=True):
            w.writerow([*row, marker])


def test_ac3_data_mode_writes_only_aggregates(tmp_path):
    data, out = tmp_path / "d.csv", tmp_path / "out.md"
    _data_file(data)
    r = _run("--data", str(data), "--out", str(out))
    assert r.returncode == 0, r.stderr
    text = out.read_text()
    assert "sensor.secret_meter" not in text + r.stdout + r.stderr
    assert str(tmp_path) not in text + r.stdout
    assert hashlib.sha256(data.read_bytes()).hexdigest() in text
    assert "market_eur_kwh" not in text


def test_ac3_out_inside_repo_is_refused_and_nothing_written(tmp_path):
    data = tmp_path / "d.csv"
    _data_file(data)
    out = REPO / "docs" / "en" / "zz_refused.md"
    r = _run("--data", str(data), "--out", str(out))
    assert r.returncode != 0
    assert not out.exists()
    assert "secret" not in r.stderr


def test_out_inside_other_git_tree_is_refused(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path / "g")], check=True)
    data = tmp_path / "d.csv"
    _data_file(data)
    out = tmp_path / "g" / "o.md"
    r = _run("--data", str(data), "--out", str(out))
    assert r.returncode != 0 and not out.exists()


def test_data_requires_out(tmp_path):
    data = tmp_path / "d.csv"
    _data_file(data)
    assert _run("--data", str(data)).returncode != 0


def test_short_data_is_refused(tmp_path):
    data = tmp_path / "d.csv"
    _data_file(data, days=3)
    r = _run("--data", str(data), "--out", str(tmp_path / "o.md"))
    assert r.returncode != 0 and not (tmp_path / "o.md").exists()


def test_entity_id_like_output_is_rejected():
    mat = {"net": {b: [1.0] * 5 for b in m.WEAR_BASES}, "wear": {}}
    mat["wear"] = mat["net"]
    with pytest.raises(m.ToolError):
        m.render(mat, 8.0, "sensor.leak", "ab" * 32, "md")
