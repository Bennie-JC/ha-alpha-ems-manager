"""One set of assumptions for planned, actual, baseline and optimum (synthetic)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from daily_performance_lib import assumptions, optimum
from daily_performance_lib.bootstrap import import_integration

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.optimizer.solver import highspy_available

from .helpers import argv, load_tool, standard_flows, write_case

tool = load_tool()
WIN = "2027-03-10"
needs_lp = pytest.mark.skipif(not highspy_available(), reason="highspy not installed")


def _case(tmp_path, *, rt=88.41, wear=0.02):
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=(50.0, 20.0))
    path = Path(p["start-diagnostics"])
    diag = json.loads(path.read_text())
    if rt is not None:
        diag["battery_efficiency"] = {"resolved": {"value": rt, "source": "learned"}}
    if wear is not None:
        diag["wear_cost"] = {"value": wear, "source": "derived"}
    path.write_text(json.dumps(diag))
    return p


def _run(p, capsys, *extra):
    code = tool.main(argv(p, *extra))
    capsys.readouterr()
    rows = Path(p["history"])
    rec = json.loads(rows.read_text().splitlines()[0]) if rows.exists() else None
    return code, rec


@needs_lp
def test_all_four_results_share_efficiency(tmp_path, capsys):
    code, rec = _run(_case(tmp_path), capsys)
    assert code == 0
    echoes = rec["result_assumptions"]
    assert set(echoes) == {"planned", "actual", "baseline", "optimum"}
    for echo in echoes.values():
        assert echo["round_trip_percent"] == pytest.approx(88.41)
        assert echo["wear_eur_per_dc_kwh"] == pytest.approx(0.02)
    assert "assumption_mismatch" not in rec["quality"]


def test_assumption_mismatch_refused(tmp_path, capsys, monkeypatch):
    results = {
        "planned": {"round_trip_percent": 88.41, "wear_eur_per_dc_kwh": 0.02},
        "optimum": {"round_trip_percent": 97.96, "wear_eur_per_dc_kwh": 0.02},
    }
    assert assumptions.mismatches(results) == ["round_trip_percent"]
    results["optimum"]["round_trip_percent"] = 88.41
    results["optimum"]["wear_eur_per_dc_kwh"] = 0.0
    assert assumptions.mismatches(results) == ["wear_eur_per_dc_kwh"]

    if not highspy_available():
        return
    real = assumptions.apply_round_trip
    monkeypatch.setattr(
        assumptions, "apply_round_trip", lambda b, rt: real(b, rt - 5.0)
    )
    p = _case(tmp_path)
    code, rec = _run(p, capsys)
    assert code == 2
    assert rec is None  # refused: nothing appended
    code, rec = _run(p, capsys, "--allow-mismatch")
    assert code == 0
    assert "assumption_mismatch" in rec["quality"]


def test_efficiency_source_named(tmp_path, capsys):
    code, rec = _run(_case(tmp_path), capsys)
    assert code == 0
    assert rec["round_trip_source"] == "diagnostics"
    assert rec["wear_source"] == "diagnostics"
    assert rec["assumptions"]["round_trip_planner_source"] == "learned"
    other = tmp_path / "b"
    other.mkdir()
    p = _case(other)
    code, rec = _run(
        p, capsys, "--round-trip-percent", "81", "--wear-eur-per-dc-kwh", "0.05"
    )
    assert rec["round_trip_source"] == "cli_override"
    assert rec["wear_source"] == "cli_override"
    assert rec["assumptions"]["round_trip_percent"] == 81.0


@needs_lp
def test_sensitivity_line_separate(tmp_path, capsys):
    base_dir = tmp_path / "a"
    base_dir.mkdir()
    _, base = _run(_case(base_dir), capsys)
    sens_dir = tmp_path / "b"
    sens_dir.mkdir()
    code, rec = _run(
        _case(sens_dir), capsys, "--sensitivity-round-trip-percent", "97.96"
    )
    assert code == 0
    line = rec["sensitivity"]
    assert line["label"] == "sensitivity"
    assert line["round_trip_percent"] == 97.96
    assert line["round_trip_source"] == "cli_sensitivity"
    for key in ("planned_eur", "actual_eur", "baseline_eur", "optimum_eur"):
        assert rec[key] == pytest.approx(base[key])
    assert rec["result_assumptions"] == base["result_assumptions"]
    assert "sensitivity" not in base


def test_missing_efficiency_flagged(tmp_path, capsys):
    code, rec = _run(_case(tmp_path, rt=None), capsys)
    assert code == 0
    assert "efficiency_unknown" in rec["quality"]
    assert rec["round_trip_source"] == "spec_default"
    assert rec["assumptions"]["round_trip_percent"] is None


def test_round_trip_maps_to_every_band():
    battery = import_integration("ems.assets.battery")
    spec = BatterySpec(capacity_kwh=10.0)
    adjusted = assumptions.apply_round_trip(spec, 81.0)
    assert [b.upper_kw for b in adjusted.bands] == [b.upper_kw for b in spec.bands]
    assert len(adjusted.bands) == len(battery.EXAMPLE_BANDS) > 1
    for band in adjusted.bands:
        assert band.eta_charge * band.eta_discharge == pytest.approx(0.81)
        assert band.eta_discharge == pytest.approx(math.sqrt(0.81))
    assert assumptions.band_round_trip_percent(adjusted) == pytest.approx(81.0)
    with pytest.raises(ValueError, match="round trip"):
        assumptions.apply_round_trip(spec, 0.0)


@needs_lp
def test_round_trip_changes_dc_discharge_and_flags_spec_bands():
    spec = BatterySpec(capacity_kwh=10.0)
    low = assumptions.apply_round_trip(spec, 64.0)
    assert optimum.dc_discharge_kwh(low, [0.1]) == pytest.approx(0.1 / 0.8)


def test_optimum_unavailable_without_package(tmp_path, capsys, monkeypatch):
    def boom(name):
        raise ModuleNotFoundError("No module named 'homeassistant'")

    monkeypatch.setattr(optimum, "import_integration", boom)
    code, rec = _run(_case(tmp_path), capsys)
    assert code == 0
    assert "optimum_unavailable" in rec["quality"]
    assert rec["optimum_eur"] is None
    assert rec["planned_eur"] == pytest.approx(4.0)
    assert rec["actual_eur"] == pytest.approx(4.08)
    assert rec["baseline_eur"] == pytest.approx(5.28)
    assert rec["assumptions"]["round_trip_percent"] == pytest.approx(88.41)
    assert set(rec["result_assumptions"]) == {"planned", "actual", "baseline"}


@needs_lp
def test_spec_file_bands_are_overridden_and_flagged(tmp_path, capsys):
    p = _case(tmp_path)
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"bands": [{"upper_kw": 3.0}]}))
    code, rec = _run(p, capsys, "--battery-spec", str(spec))
    assert code == 0
    assert "spec_bands_overridden" in rec["quality"]
    assert rec["result_assumptions"]["optimum"]["round_trip_percent"] == (
        pytest.approx(88.41)
    )
