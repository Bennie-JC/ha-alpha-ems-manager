"""Finance meter reconciliation script: synthetic snapshot only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import finance_meter_reconciliation as m

REPO = Path(__file__).resolve().parent.parent


def _hours(day: str, **override):
    rows = []
    for h in range(24):
        row = {
            "start": f"{day}T{h:02d}:00:00",
            "p1_import_kwh": 1.0,
            "p1_export_kwh": 0.0,
            "battery_charge_kwh": 0.0,
            "battery_discharge_kwh": 0.0,
            "pv_kwh": 0.0,
            "house_load_kwh": 0.9,
        }
        row.update(override)
        rows.append(row)
    return rows


def _fin(day: str):
    return {
        "day": day,
        "zero_reference_eur": 1.0,
        "conversion_loss_eur": 0.1,
        "sell_revenue_eur": 0.2,
        "wear_eur": 0.3,
        "stored_value_eur": 0.4,
        "sensor.secret_name": 5,
        "secret_key": "secret-content",
    }


def _snapshot(tmp_path, stats, fin):
    d = tmp_path / "snap"
    d.mkdir()
    (d / "statistics.json").write_text(json.dumps(stats))
    (d / "finance_days.json").write_text(json.dumps(fin))
    return d


def test_normal_run_prints_each_day(tmp_path, capsys):
    stats = _hours("2027-01-05") + _hours("2027-01-06") + _hours("2027-01-07")
    fin = [_fin(f"2027-01-0{i}") for i in (5, 6, 7)]
    assert m.main(["--snapshot", str(_snapshot(tmp_path, stats, fin))]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 3
    assert "zero_reference_eur=+1.0000" in lines[0]
    # P1 24.0 import vs inverter 21.6 -> +2.4
    assert "p1_minus_inverter_kwh=+2.4000" in lines[0]


def test_missing_statistic_is_none_with_reason_never_zero(tmp_path):
    stats = _hours("2027-01-05")
    del stats[3]["pv_kwh"]
    days = m.build_days(stats, [_fin("2027-01-05")])
    (d,) = days
    assert d["pv_kwh"] is None and d["pv_kwh_reason"] == m.REASON_MISSING_STAT
    assert d["p1_minus_inverter_kwh"] is None
    assert d["p1_minus_inverter_reason"] == "low_coverage"
    days = m.build_days([], [_fin("2027-01-05")])
    assert days[0]["p1_import_kwh"] is None
    days = m.build_days(_hours("2027-01-05"), [])
    assert days[0]["wear_eur"] is None
    assert days[0]["wear_eur_reason"] == m.REASON_MISSING_FINANCE
    assert "None (missing_finance_row)" in m.render(days)


def test_out_inside_git_tree_is_refused_without_writing(tmp_path, capsys):
    snap = _snapshot(tmp_path, _hours("2027-01-05"), [_fin("2027-01-05")])
    target = REPO / "tests" / "_should_not_exist.txt"
    assert m.main(["--snapshot", str(snap), "--out", str(target)]) != 0
    assert not target.exists()
    assert capsys.readouterr().out == ""


def test_out_outside_is_written(tmp_path):
    snap = _snapshot(tmp_path, _hours("2027-01-05"), [_fin("2027-01-05")])
    out = tmp_path / "out.txt"
    assert m.main(["--snapshot", str(snap), "--out", str(out)]) == 0
    assert out.read_text().startswith("2027-01-05 | ")


def test_nothing_from_the_snapshot_is_echoed(tmp_path, capsys):
    snap = _snapshot(tmp_path, _hours("2027-01-05"), [_fin("2027-01-05")])
    m.main(["--snapshot", str(snap)])
    text = capsys.readouterr().out
    for leak in ("sensor.secret_name", "secret_key", "secret-content", "secret"):
        assert leak not in text
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "statistics.json").write_text("sensor.secret_name")
    (bad / "finance_days.json").write_text("[]")
    assert m.main(["--snapshot", str(bad)]) == 1
    assert "secret" not in capsys.readouterr().err


def test_entity_id_shaped_string_is_rejected():
    days = m.build_days(_hours("2027-01-05"), [_fin("2027-01-05")])
    days[0]["day"] = "sensor.house_load"
    with pytest.raises(m.ReconciliationError):
        m.render(days)
