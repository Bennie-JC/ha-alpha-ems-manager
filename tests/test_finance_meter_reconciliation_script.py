"""Finance meter reconciliation script: synthetic snapshot in the real format."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import finance_meter_reconciliation as m

REPO = Path(__file__).resolve().parent.parent
AMS = ZoneInfo("Europe/Amsterdam")
VALUES = {
    "p1_import_kwh": 1.0,
    "p1_export_kwh": 0.0,
    "battery_charge_kwh": 0.0,
    "battery_discharge_kwh": 0.0,
    "pv_kwh": 0.0,
    "house_load_kwh": 0.9,
}


def _hours(day: str, **override):
    """Hourly rows of one local day for one entity (start in epoch ms)."""
    return [
        {"start": int(h.timestamp() * 1000), "change": override.get("v", 1.0)}
        for h in m._day_hours(day)
    ]


def _stats(days=("2027-01-05",), skip=(), **override):
    out = {}
    for field, entity in m.DEFAULT_ENTITY_MAP.items():
        if field in skip:
            continue
        out[entity] = [
            row
            for day in days
            for row in _hours(day, v=override.get(field, VALUES[field]))
        ]
    return out


def _fin(day: str, **extra):
    return {
        "date": day,
        "cost_without_battery_eur": 1.0,
        "conversion_loss_eur": 0.1,
        "wear_eur": 0.3,
        "stored_value_eur": 0.4,
        "sensor.secret_name": 5,
        "secret_key": "secret-content",
        **extra,
    }


def _snapshot(tmp_path, stats, fin, name="diagnostics-synthetic.json"):
    d = tmp_path / "snap"
    d.mkdir()
    (d / "statistics.json").write_text(json.dumps(stats))
    (d / name).write_text(json.dumps({"data": {"finance_days": {"rows": fin}}}))
    return d


def test_normal_run_prints_each_day(tmp_path, capsys):
    days = ("2027-01-05", "2027-01-06", "2027-01-07")
    snap = _snapshot(tmp_path, _stats(days), [_fin(d) for d in days])
    assert m.main(["--snapshot", str(snap)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 3
    assert "cost_without_battery_eur=+1.0000" in lines[0]
    # P1 24.0 import vs inverter 21.6 -> +2.4
    assert "p1_minus_inverter_kwh=+2.4000" in lines[0]


def test_dst_day_uses_local_hours():
    # 2027-03-28 has 23 local hours; 2027-10-31 has 25.
    for day, n in (("2027-03-28", 23), ("2027-10-31", 25)):
        stats = {
            f: {
                datetime.fromtimestamp(r["start"] / 1000, UTC): r["change"]
                for r in _stats((day,))[e]
            }
            for f, e in m.DEFAULT_ENTITY_MAP.items()
        }
        (d,) = m.build_days(stats, [])
        assert d["day"] == day
        assert d["p1_import_kwh"] == float(n)


def test_missing_entity_hour_or_value_is_none_with_reason_never_zero(tmp_path):
    counter = iter(range(100))

    def run(stats, fin):
        base = tmp_path / str(next(counter))
        base.mkdir()
        snap = _snapshot(base, stats, fin)
        return m.build_days(
            m.load_statistics(snap, m.DEFAULT_ENTITY_MAP), m.load_finance(snap)
        )

    # missing entity
    (d,) = run(_stats(skip=("pv_kwh",)), [_fin("2027-01-05")])
    assert d["pv_kwh"] is None and d["pv_kwh_reason"] == m.REASON_MISSING_STAT
    assert d["p1_minus_inverter_kwh"] is None
    assert d["p1_minus_inverter_reason"] == "low_coverage"
    # missing hour
    stats = _stats()
    del stats[m.DEFAULT_ENTITY_MAP["pv_kwh"]][3]
    (d,) = run(stats, [_fin("2027-01-05")])
    assert d["pv_kwh"] is None and d["pv_kwh_reason"] == m.REASON_MISSING_STAT
    # missing value
    stats = _stats()
    stats[m.DEFAULT_ENTITY_MAP["pv_kwh"]][3]["change"] = None
    (d,) = run(stats, [_fin("2027-01-05")])
    assert d["pv_kwh"] is None
    # missing finance row and value
    (d,) = run(_stats(), [])
    assert d["wear_eur"] is None and d["wear_eur_reason"] == m.REASON_MISSING_FINANCE
    assert "None (missing_finance_row)" in m.render([d])
    row = _fin("2027-01-05")
    del row["wear_eur"]
    (d,) = run(_stats(), [row])
    assert d["wear_eur"] is None and d["wear_eur_reason"] == m.REASON_MISSING_VALUE


def test_removed_finance_fields_are_gone():
    text = Path(m.__file__).read_text()
    assert "zero_reference" + "_eur" not in text
    assert "sell_revenue" + "_eur" not in text
    assert "cost_without_battery_eur" in m.FINANCE_FIELDS


def test_map_file_overrides_defaults(tmp_path, capsys):
    stats = {"sensor.custom_pv_total": _hours("2027-01-05", v=2.0)}
    snap = _snapshot(tmp_path, stats, [_fin("2027-01-05")])
    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"pv_kwh": "sensor.custom_pv_total"}))
    assert m.main(["--snapshot", str(snap), "--map", str(mapping)]) == 0
    assert "pv_kwh=+48.0000" in capsys.readouterr().out
    mapping.write_text(json.dumps({"bogus": "sensor.x_y"}))
    assert m.main(["--snapshot", str(snap), "--map", str(mapping)]) == 1


def test_out_inside_git_tree_is_refused_without_writing(tmp_path, capsys):
    snap = _snapshot(tmp_path, _stats(), [_fin("2027-01-05")])
    target = REPO / "tests" / "_should_not_exist.txt"
    assert m.main(["--snapshot", str(snap), "--out", str(target)]) != 0
    assert not target.exists()
    assert capsys.readouterr().out == ""


def test_out_outside_is_written(tmp_path):
    snap = _snapshot(tmp_path, _stats(), [_fin("2027-01-05")])
    out = tmp_path / "out.txt"
    assert m.main(["--snapshot", str(snap), "--out", str(out)]) == 0
    assert out.read_text().startswith("2027-01-05 | ")


def test_nothing_from_the_snapshot_is_echoed(tmp_path, capsys):
    snap = _snapshot(tmp_path, _stats(), [_fin("2027-01-05")])
    m.main(["--snapshot", str(snap)])
    text = capsys.readouterr().out
    for leak in ("sensor.", "secret_key", "secret-content", "secret"):
        assert leak not in text
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "statistics.json").write_text("sensor.secret_name")
    (bad / "diagnostics.json").write_text("{}")
    assert m.main(["--snapshot", str(bad)]) == 1
    assert "secret" not in capsys.readouterr().err


def test_entity_id_shaped_string_is_rejected():
    days = m.build_days({}, [_fin("2027-01-05")])
    days[0]["day"] = "sensor.house_load"
    with pytest.raises(m.ReconciliationError):
        m.render(days)


def test_runs_without_homeassistant_in_isolated_interpreter(tmp_path):
    snap = _snapshot(tmp_path, _stats(), [_fin("2027-01-05")])
    code = (
        "import sys, runpy;"
        "ns = runpy.run_path('scripts/finance_meter_reconciliation.py');"
        f"rc = ns['main'](['--snapshot', {str(snap)!r}]);"
        "assert 'homeassistant' not in sys.modules;"
        "sys.exit(rc)"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "2027-01-05 | " in proc.stdout
