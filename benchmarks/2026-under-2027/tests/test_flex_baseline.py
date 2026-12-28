"""Tests of the measured EV/boiler baseline runner. Synthetic bundle, public prices,
example calibration: no household data. The clock is never read."""

from __future__ import annotations

import csv
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))

import flex_loads as fl  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_flex_baseline as fb  # noqa: E402

from tools.simulation.privacy import PrivacyError  # noqa: E402

REPO = _BASE.parents[1]
EXAMPLE = _BASE / "config" / "calibration.example.json"
SPEC = fl.load_flex_spec(EXAMPLE)
APRIL = datetime(2026, 3, 31, 22, tzinfo=UTC)  # 1 April local (CEST)


def write_bundle(path: Path, *, ev=True, boiler=True, days=30):
    """April 2026: an EV block every evening, a boiler block every morning."""
    rows = []
    for q in range(days * 96):
        ts = APRIL + timedelta(minutes=15 * q)
        h = ts.astimezone(SPEC.tz).hour
        e = 0.5 if (ev and 20 <= h < 23) else 0.0
        b = 0.1 if (boiler and 7 <= h < 9) else 0.0
        rows.append((ts.isoformat().replace("+00:00", "Z"), e, b, 0.2))
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["timestamp", "ev_kwh", "boiler_kwh", "base_load_kwh"])
        w.writerows(rows)
    return rows


def args(bundle, out, cal=EXAMPLE):
    return type(
        "A",
        (),
        {
            "bundle": str(bundle),
            "calibration": str(cal),
            "out": str(out),
            "prices": str(rb.DEFAULT_PRICES),
            "jobs": 1,
        },
    )


def test_measured_totals_and_cost_use_the_import_price_of_each_quarter(tmp_path):
    rows = write_bundle(tmp_path / "b.csv")
    res = fb.run(args(tmp_path / "b.csv", tmp_path / "o"))
    m = res["months"]["2026-04"]
    assert m["ev_measured_kwh"] == pytest.approx(sum(r[1] for r in rows))
    assert m["boiler_measured_kwh"] == pytest.approx(sum(r[2] for r in rows))
    p_starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    t27 = rb._tariffs()
    qp = t27.price_quarters(
        market, [s.astimezone(SPEC.tz) for s in p_starts], t27.load_regime()
    )
    imp = {s: q.import_price for s, q in zip(p_starts, qp, strict=True)}
    expected = sum(
        r[1] * imp[datetime.fromisoformat(r[0].replace("Z", "+00:00"))] for r in rows
    )
    assert m["ev_measured_eur"] == pytest.approx(expected)
    assert m["flex_shortfall_total_kwh"] <= fl.TOL_KWH


def test_flexible_series_never_costs_more_for_a_boiler_and_reports_energy(tmp_path):
    write_bundle(tmp_path / "b.csv")
    m = fb.run(args(tmp_path / "b.csv", tmp_path / "o"))["months"]["2026-04"]
    assert m["boiler_flex_eur"] <= m["boiler_measured_eur"] + 1e-6
    # equal energy up to the legionella cycles that the measurement may lack
    assert m["boiler_flex_kwh"] == pytest.approx(m["boiler_measured_kwh"], abs=0.5)
    assert m["ev_flex_kwh"] == pytest.approx(m["ev_measured_kwh"], abs=fl.TOL_KWH)
    assert m["legionella_weeks"] == 5  # Thursdays 2, 9, 16, 23 and 30 April


def test_role_without_a_sensor_is_null_not_zero(tmp_path):
    write_bundle(tmp_path / "b.csv", boiler=False)
    res = fb.run(args(tmp_path / "b.csv", tmp_path / "o"))
    m = res["months"]["2026-04"]
    assert m["boiler_measured_kwh"] is None and m["boiler_flex_eur"] is None
    assert m["ev_measured_kwh"] > 0
    assert res["boiler_measured_from"] is None


def test_outputs_are_written_and_private_inputs_refused(tmp_path):
    write_bundle(tmp_path / "b.csv", boiler=False)
    assert fb.main(
        [
            "--bundle", str(tmp_path / "b.csv"),
            "--calibration", str(EXAMPLE),
            "--out", str(tmp_path / "o"),
            "--jobs", "2",
        ]
    ) == 0  # fmt: skip
    data = json.loads((tmp_path / "o" / "flex_baseline.json").read_text())
    assert "2026-04" in data["months"]
    assert (tmp_path / "o" / "flex_baseline.csv").exists()
    table = (tmp_path / "o" / "flex_baseline.md").read_text()
    assert "| 2026-04 |" in table and "n/a" in table  # boiler sensor absent
    with pytest.raises(PrivacyError):
        fb.run(args(tmp_path / "b.csv", REPO / "benchmarks" / "tmp_out_flex"))
    inside = _BASE / "config" / "tmp_private_cal.json"
    inside.write_text(EXAMPLE.read_text())
    try:
        with pytest.raises(PrivacyError):
            fb.run(args(tmp_path / "b.csv", tmp_path / "o2", cal=inside))
    finally:
        inside.unlink()
