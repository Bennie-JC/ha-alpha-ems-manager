"""Tests for `benchmark_trend.py` (synthetic rows, no household data)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "benchmark_trend", ROOT / "scripts/benchmark_trend.py"
)
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)
bf = bt.bf

SAMPLE = {
    "eur_per_year": "eur_per_year",
    "cycles": "cycles",
    "wear_eur": "wear_eur",
    "net_before_wear_eur_per_year": "net_before_wear_eur_per_year",
    "dc_kwh_charged": "dc_kwh_charged",
    "dc_kwh_discharged": "dc_kwh_discharged",
    "runtime_s": "runtime_s",
    "missed_eur_by_cause.<cause>": "missed_eur_by_cause.forecast_error",
    "forecast_mae_by_horizon.<forecast>_<lead_bucket>_mae": (
        "forecast_mae_by_horizon.pv_h1_6_mae"
    ),
    "learning.<item>_effect_eur": "learning.airco_effect_eur",
    "learning.<item>_degradation": "learning.airco_degradation",
    "levels.theoretical_eur_per_year": "levels.theoretical_eur_per_year",
    "levels.simulated_eur_per_year": "levels.simulated_eur_per_year",
    "levels.realised_eur_per_year": "levels.realised_eur_per_year",
    "levels.gap_theoretical_simulated_eur": "levels.gap_theoretical_simulated_eur",
    "levels.gap_simulated_realised_eur": "levels.gap_simulated_realised_eur",
}


def _row(version, value, mh="h1", figure="eur_per_year"):
    row = {"version": version, "manifest_hash": mh}
    if figure in bf.STRATEGY_FIGURES:
        row[figure] = {bf.PLANNER_NAME: value}
    elif "." in figure:
        block, key = figure.split(".", 1)
        row[block] = {key: value}
    else:
        row[figure] = value
    return row


def test_every_direction_key_is_a_figure_name():
    assert set(bt.FIGURE_DIRECTION) <= set(bf.FIGURE_NAMES)
    assert set(bt.FIGURE_DIRECTION) == set(bf.FIGURE_NAMES)
    assert set(bt.FIGURE_DIRECTION.values()) <= {bt.LOWER, bt.HIGHER}


def test_sample_covers_every_direction_key():
    assert set(SAMPLE) == set(bt.FIGURE_DIRECTION)


@pytest.mark.parametrize("template", list(bt.FIGURE_DIRECTION))
def test_direction_per_figure(template):
    name = SAMPLE[template]
    assert bf.match_figure(name) == template
    lower = bt.FIGURE_DIRECTION[template] == bt.LOWER
    down = bt.compare_figures(
        _row("a", 10.0, figure=name), _row("b", 8.0, figure=name), [name]
    )
    up = bt.compare_figures(
        _row("a", 10.0, figure=name), _row("b", 12.0, figure=name), [name]
    )
    same = bt.compare_figures(
        _row("a", 10.0, figure=name), _row("b", 10.0, figure=name), [name]
    )
    assert down[name]["status"] == (bt.IMPROVED if lower else bt.DETERIORATED)
    assert up[name]["status"] == (bt.DETERIORATED if lower else bt.IMPROVED)
    assert same[name]["status"] == bt.EQUAL
    assert down[name]["difference"] == -2.0
    assert down[name]["previous"] == 10.0 and down[name]["current"] == 8.0


def test_previous_row_uses_history_order_and_equal_hash():
    rows = [
        _row("v1", 1, "h1"),
        _row("v2", 2, "h2"),
        _row("v3", 3, "h1"),
        _row("v4", 4, "h2"),
    ]
    assert previous(rows, "v3") == "v1"
    assert previous(rows, "v4") == "v2"
    assert previous(rows, "v1") is None
    assert previous(rows, "missing") is None


def previous(rows, version):
    row = bt.previous_row(rows, version)
    return row["version"] if row else None


def test_previous_row_single_row():
    assert bt.previous_row([_row("v1", 1)], "v1") is None
    out = bt.compare_figures(None, _row("v1", 1), ["eur_per_year"])
    assert out["eur_per_year"]["status"] == bt.NO_PREVIOUS
    assert out["eur_per_year"]["difference"] is None


def test_differing_hash_is_not_comparable_without_difference():
    out = bt.compare_figures(_row("a", 10, "h1"), _row("b", 8, "h2"), ["eur_per_year"])
    assert out["eur_per_year"]["status"] == bt.NOT_COMPARABLE
    assert out["eur_per_year"]["difference"] is None


@pytest.mark.parametrize(("prev_v", "cur_v"), [(None, 5.0), (5.0, None), (None, None)])
def test_null_figure_is_not_available_not_zero(prev_v, cur_v):
    out = bt.compare_figures(_row("a", prev_v), _row("b", cur_v), ["eur_per_year"])
    assert out["eur_per_year"]["status"] == bt.NOT_AVAILABLE
    assert out["eur_per_year"]["difference"] is None


def test_missing_block_is_not_available():
    out = bt.compare_figures(
        _row("a", 1), _row("b", 2), ["missed_eur_by_cause.forecast_error"]
    )
    assert out["missed_eur_by_cause.forecast_error"]["status"] == bt.NOT_AVAILABLE


def test_trend_lists_every_version_in_order_and_skips_other_hash():
    rows = [
        _row("v1", 3.0, "h1"),
        _row("v2", 9.0, "h0"),
        _row("v3", None, "h1"),
        _row("v4", 1.0, "h1"),
    ]
    assert bt.trend(rows, "eur_per_year") == [
        {"version": "v1", "value": 3.0},
        {"version": "v3", "value": None},
        {"version": "v4", "value": 1.0},
    ]
    assert [t["version"] for t in bt.trend(rows, "eur_per_year", "h0")] == ["v2"]
    assert bt.trend([], "eur_per_year") == []


def test_default_figures_come_from_rows():
    prev = _row("a", 2.0, figure="missed_eur_by_cause.forecast_error")
    cur = _row("b", 1.0, figure="missed_eur_by_cause.forecast_error")
    out = bt.compare_figures(prev, cur)
    assert out["missed_eur_by_cause.forecast_error"]["status"] == bt.IMPROVED


def test_main_reads_history(tmp_path, capsys):
    import json

    path = tmp_path / "h.jsonl"
    rows = [_row("v1", 5.0), _row("v2", 4.0)]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    assert bt.main(["--history", str(path), "--version", "v2"]) == 0
    assert "eur_per_year: improved diff -1" in capsys.readouterr().out
    assert bt.main(["--history", str(path), "--figure", "eur_per_year"]) == 0
    assert "v1: 5.0" in capsys.readouterr().out
    assert bt.main(["--history", str(path), "--version", "zz"]) == 1
