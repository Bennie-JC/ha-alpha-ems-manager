"""Golden-output tests for the benchmark release table (synthetic rows only)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "benchmark_release_table", ROOT / "scripts/benchmark_release_table.py"
)
brt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(brt)
bf = brt.bf

THRESHOLDS = {
    "thresholds": {
        "eur_per_year": {"max_deterioration": 50},
        "cycles": {"max_deterioration": 30},
        "levels.realised_eur_per_year": {"max_deterioration": 10},
    }
}


def _row(version, eur, cycles=100, h="h1", **extra):
    row = {
        "version": version,
        "manifest_hash": h,
        "eur_per_year": {bf.PLANNER_NAME: eur},
        "cycles": {bf.PLANNER_NAME: cycles},
    }
    row.update(extra)
    return row


def _files(tmp_path, rows, notes="notes\n", thresholds=THRESHOLDS):
    hist = tmp_path / "history.jsonl"
    hist.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    nf = tmp_path / "notes.md"
    nf.write_text(notes, encoding="utf-8")
    th = tmp_path / "thresholds.json"
    th.write_text(json.dumps(thresholds), encoding="utf-8")
    return hist, nf, th


def _lines(table):
    return [ln for ln in table.splitlines() if ln.startswith("| ")]


def test_six_columns_and_one_row_per_figure():
    table = brt.render(_row("1", 100), _row("2", 120), THRESHOLDS, "")
    rows = _lines(table)
    assert (
        rows[0] == "| core figure | previous | this | difference | threshold | status |"
    )
    # two section headers plus one line per template, never more
    assert len(rows) == len(brt.FIGURE_DIRECTION) + 2
    assert all(r.count("|") == 7 for r in rows)
    assert "| eur_per_year | 100 | 120 | +20 | 50 | pass |" in table


def test_sections_separate_synthetic_and_practice():
    table = brt.render(_row("1", 100), _row("2", 100), THRESHOLDS, "")
    syn, _, prac = table.partition("### Practice")
    assert "### Synthetic" in syn
    assert "levels.realised_eur_per_year" in prac
    assert "levels.realised_eur_per_year" not in syn
    assert "| cycles " in syn and "| cycles " not in prac


def test_null_or_missing_figure_reads_not_observed():
    cur = _row("2", 100)
    cur["cycles"] = {bf.PLANNER_NAME: None}
    table = brt.render(_row("1", 100), cur, THRESHOLDS, "")
    assert "| cycles | 100 | not observed | not observed | 30 | not observed |" in table
    assert "| levels.realised_eur_per_year | not observed |" in table


def test_blocked_and_mentioned():
    prev, cur = _row("1", 100), _row("2", 200)
    assert "| eur_per_year | 100 | 200 | +100 | 50 | blocked |" in brt.render(
        prev, cur, THRESHOLDS, ""
    )
    notes = "Benchmark: eur_per_year accepted new tariff model\n"
    assert "| mentioned |" in brt.render(prev, cur, THRESHOLDS, notes)


def test_levels_block_and_non_final_label():
    cur = _row("2", 100, final_configuration=False)
    cur["levels"] = {"theoretical_eur_per_year": 90.0}
    table = brt.render(_row("1", 100), cur, THRESHOLDS, "")
    assert "| eur_per_year (non-final configuration) |" in table
    assert "theoretical  synthetic  90.0" in table
    assert "Mode: shadow" in table


def test_cli_stdout_and_out_file(tmp_path, capsys):
    hist, notes, th = _files(tmp_path, [_row("1", 100), _row("2", 100)])
    out = tmp_path / "t.md"
    args = ["--history", str(hist), "--notes", str(notes), "--version", "2"]
    code = brt.main([*args, "--thresholds", str(th), "--out", str(out)])
    assert code == 0
    assert capsys.readouterr().out == out.read_text(encoding="utf-8")


def test_cli_missing_files_give_clear_error(tmp_path, capsys):
    hist, notes, th = _files(tmp_path, [_row("1", 100), _row("2", 100)])
    base = ["--version", "2", "--thresholds", str(th)]
    for missing in ("--history", "--notes"):
        paths = {"--history": hist, "--notes": notes}
        paths[missing] = tmp_path / "nope"
        argv = [*base, *[x for k, v in paths.items() for x in (k, str(v))]]
        assert brt.main(argv) == 2
        err = capsys.readouterr().err
        assert err.startswith("error:") and "not found" in err
        assert "Traceback" not in err


def test_cli_unknown_version_and_out_in_git_tree(tmp_path, capsys):
    hist, notes, th = _files(tmp_path, [_row("1", 100), _row("2", 100)])
    args = ["--history", str(hist), "--notes", str(notes), "--thresholds", str(th)]
    assert brt.main([*args, "--version", "9"]) == 2
    assert "no history row" in capsys.readouterr().err
    assert brt.main([*args, "--version", "2", "--out", str(ROOT / "x.md")]) == 2
    assert "git tree" in capsys.readouterr().err
    assert not (ROOT / "x.md").exists()
