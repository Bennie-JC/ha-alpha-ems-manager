"""Audit report: destination guard, day = sum of quarters, golden run (SYNTHETIC)."""

import json
import math
from pathlib import Path

import pytest
from twin import audit_private_run as apr
from twin import audit_report as rep

REPO = Path(__file__).resolve().parents[3]
TERMS = {
    "vat": 0.21,
    "purchase_margin_eur_kwh": 0.02,
    "export_adjustment_eur_kwh": -0.01,
    "feed_in_fee_eur_kwh": 0.005,
    "export_tax_refund_eur_kwh": 0.0,
    "export_floor_fraction": 0.0,
    "energy_tax_eur_kwh": {"2026": 0.1, "2027": 0.11},
    "rules_from": "2027-01-01",
}


def _write_snapshot(d: Path, day: str = "2026-06-01") -> None:
    """One full synthetic day; the EMS never uses the battery and forecasts load low."""
    import pandas as pd

    idx = pd.date_range(day, periods=96, freq="15min", tz="Europe/Amsterdam")
    h = idx.hour + idx.minute / 60
    spot = [0.02 if x < 6 else 0.30 if 17 <= x < 21 else 0.10 for x in h]
    pv = [0.6 if 10 <= x < 15 else 0.0 for x in h]
    stats = pd.DataFrame(
        {
            "start": [t.isoformat() for t in idx],
            "pv_kwh": pv,
            "load_kwh": 0.25,
            "grid_import_kwh": [max(0.25 - p, 0.0) for p in pv],
            "grid_export_kwh": [max(p - 0.25, 0.0) for p in pv],
        }
    )
    stats.to_csv(d / "statistics.csv", index=False)
    pd.DataFrame(
        {
            "time": [t.isoformat() for t in idx],
            "battery_soc_pct": 50.0,
            "price_eur_kwh": spot,
        }
    ).to_csv(d / "history.csv", index=False)
    records = [
        {
            "time": t.isoformat(),
            "decision": "idle",
            "target_w": 0,
            "pv_forecast_kwh": p,
            "load_forecast_kwh": 0.25 if i % 2 else 0.60,
            "price_forecast_eur_kwh": s + 0.01,
        }
        for i, (t, p, s) in enumerate(zip(idx, pv, spot, strict=True))
    ]
    # the used prices are the rebuilt ones, except for one wrong evening quarter
    from twin import audit_prices as ap
    from twin.audit_loader import load_snapshot_dir

    (d / "diagnostics.json").write_text(json.dumps({"records": records}))
    (d / "states.json").write_text(json.dumps({"states": {"a": 1}}))
    frame, _ = load_snapshot_dir(d)
    actual = ap.rebuild_prices(frame, ap.parse_terms(TERMS))
    for i, r in enumerate(records):
        r["import_eur_kwh_used"] = float(actual["import_eur_kwh_actual"].iloc[i])
        r["export_eur_kwh_used"] = float(actual["export_eur_kwh_actual"].iloc[i])
        r["price_forecast_eur_kwh"] = r["import_eur_kwh_used"] + 0.01
    records[72]["import_eur_kwh_used"] += 0.05
    (d / "diagnostics.json").write_text(json.dumps({"records": records}))
    (d / "states.json").write_text(json.dumps({"states": {"a": 1}}))


@pytest.fixture
def snap(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    _write_snapshot(d)
    t = tmp_path / "terms.json"
    t.write_text(json.dumps(TERMS))
    return d, t


def test_out_inside_repo_is_refused_with_nothing_written(snap):
    out = REPO / "experiments" / "twin" / "audit_report_probe_out"
    with pytest.raises(ValueError, match="git work tree"):
        rep.write_report({"days": []}, out, snap[0])
    assert not out.exists()


def test_out_inside_data_dir_is_refused_with_nothing_written(snap):
    out = snap[0] / "report_out"
    with pytest.raises(ValueError, match="data directory"):
        rep.write_report({"days": []}, out, snap[0])
    assert not out.exists()


def test_cli_with_out_inside_repo_creates_nothing(snap):
    out = REPO / "experiments" / "twin" / "audit_report_probe_cli"
    with pytest.raises(SystemExit, match="git work tree"):
        apr.main(["--data", str(snap[0]), "--out", str(out), "--terms", str(snap[1])])
    assert not out.exists()


def test_check_output_is_not_the_guard_of_the_report(tmp_path):
    """Per-quarter lists are refused by ``check_output`` by design; the writer's
    guard is the destination, so a long list is written outside the repo."""
    from twin.private_run import check_output

    report = {
        "costly_quarters": [
            {
                "quarter_start": "q",
                "class": "wrong_price",
                "regret_vs_hindsight_eur": 0.1,
            }
        ]
        * 40,
        "days": [],
        "totals_per_class": {},
        "uncertainty_by_track": {},
    }
    with pytest.raises(ValueError, match="list of 40"):
        check_output(report)
    data = tmp_path / "data"
    data.mkdir()
    paths = rep.write_report(report, tmp_path / "out", data)
    assert [p.name for p in paths] == ["report.json", "report.md"]
    assert len(json.loads(paths[0].read_text())["costly_quarters"]) == 40


def test_day_difference_is_the_sum_of_its_quarters(snap):
    from twin import audit_classify as ac
    from twin import audit_hindsight as ah
    from twin import audit_prices as ap
    from twin.audit_flows import reconstruct_flows
    from twin.audit_loader import load_snapshot_dir

    frame, _ = load_snapshot_dir(snap[0])
    flows = reconstruct_flows(frame)
    parity = ap.check_price_parity(frame, ap.load_terms(snap[1]))
    quarters, days = ah.hindsight_audit(frame, flows, parity)
    classified = ac.classify_quarters(frame, flows, parity, quarters)
    report = rep.build_report(quarters, days, classified)
    day = report["days"][0]
    assert day["status"] == "checked" and day["quarters"] == 96
    for c in ah.COST_COLUMNS:
        assert day[c] == pytest.approx(quarters[c].sum(), abs=1e-5)
    assert day["regret_vs_hindsight_eur"] == pytest.approx(
        day["actual_cost_eur"] - day["hindsight_cost_eur"], abs=1e-5
    )
    assert day["gain_vs_selfcons_eur"] == pytest.approx(
        day["selfcons_cost_eur"] - day["actual_cost_eur"], abs=1e-5
    )
    totals = report["totals_per_class"]
    assert sum(t["quarters"] for t in totals.values()) == len(report["costly_quarters"])


def test_report_carries_strategy_totals_in_json_and_markdown(snap, tmp_path):
    out = tmp_path / "out"
    apr.main(["--data", str(snap[0]), "--out", str(out), "--terms", str(snap[1])])
    r = json.loads((out / "report.json").read_text())
    t = r["strategy_totals"]
    day = r["days"][0]
    assert list(t["year"]) == ["2026"] and list(t["month"]) == ["2026-06"]
    for s, col in (
        ("actual", "actual_cost_eur"),
        ("hindsight", "hindsight_cost_eur"),
        ("selfcons", "selfcons_cost_eur"),
    ):
        assert t["month"]["2026-06"][s]["cost_eur"] == pytest.approx(day[col], abs=1e-5)
    md = (out / "report.md").read_text()
    assert "## Totals per strategy (month)" in md
    assert "| 2026 | actual |" in md


def test_golden_end_to_end_report_is_stable(snap, tmp_path):
    out = tmp_path / "out"
    assert (
        apr.main(["--data", str(snap[0]), "--out", str(out), "--terms", str(snap[1])])
        == 0
    )
    assert sorted(p.name for p in out.iterdir()) == [
        "audit_load_summary.json",
        "report.json",
        "report.md",
    ]
    first = (out / "report.json").read_text()
    out2 = tmp_path / "out2"
    apr.main(["--data", str(snap[0]), "--out", str(out2), "--terms", str(snap[1])])
    assert (out2 / "report.json").read_text() == first
    r = json.loads(first)
    assert r["days"][0]["day"] == "2026-06-01"
    assert math.isclose(
        r["days"][0]["regret_vs_hindsight_eur"], GOLDEN["regret"], abs_tol=1e-4
    )
    assert {k: v["quarters"] for k, v in r["totals_per_class"].items()} == GOLDEN[
        "classes"
    ]
    md = (out / "report.md").read_text()
    assert "| 2026-06-01 | checked | 96 |" in md
    assert "Forecast uncertainty per track" in md


GOLDEN = {
    "regret": 1.729013,
    "classes": {
        "wrong_price": 1,
        "sign_error": 0,
        "consumption_forecast_error": 2,
        "ev_forecast_error": 0,
        "unnecessary_buy": 0,
        "forecast_uncertainty": 3,
    },
}
