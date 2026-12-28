"""Tests for the benchmark bundle builder. Synthetic data only."""

from __future__ import annotations

import csv
import json
import math
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))
sys.path.insert(0, str(_BASE / "fixtures"))

import build_bundle as bb  # noqa: E402
import disaggregate as dg  # noqa: E402
import make_synthetic as ms  # noqa: E402
import private_results  # noqa: E402

from tools.simulation.privacy import PrivacyError  # noqa: E402

REPO = _BASE.parents[1]
TZ = ZoneInfo("Europe/Amsterdam")


def _build(tmp_path: Path, start: date, days: int, seed: int = 7, five=True):
    data = tmp_path / "data"
    series = ms.make(data, seed=seed, start=start, days=days)
    out = tmp_path / "out"
    report = bb.build(
        data,
        data / "ids.json",
        out,
        data / "five_minute.csv" if five else None,
    )
    return data, out, report, series


def _read(out: Path) -> list[dict]:
    with (out / "bundle_15min.csv").open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# AC-1
@pytest.mark.parametrize(
    ("start", "expected"),
    [
        (date(2026, 3, 28), {date(2026, 3, 29): 92, date(2026, 3, 30): 96}),
        (date(2026, 10, 24), {date(2026, 10, 25): 100, date(2026, 10, 26): 96}),
    ],
)
def test_quarters_per_local_day_including_dst(tmp_path, start, expected):
    _, out, _, _ = _build(tmp_path, start, 4, five=False)
    rows = _read(out)
    counts = Counter(
        datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00"))
        .astimezone(TZ)
        .date()
        for r in rows
    )
    for day, n in expected.items():
        assert counts[day] == n
    stamps = [
        datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")) for r in rows
    ]
    assert all(b - a == timedelta(minutes=15) for a, b in pairwise(stamps))


# AC-1
def test_energy_is_conserved_per_hour(tmp_path):
    _, out, _, series = _build(tmp_path, date(2026, 6, 1), 3, five=False)
    rows = _read(out)
    for col, role in (
        ("pv_kwh", "pv"),
        ("house_load_kwh", "house_load"),
        ("ev_kwh", "ev"),
        ("grid_import_kwh", "grid_import"),
    ):
        per_hour: dict[str, float] = Counter()
        for r in rows:
            per_hour[r["timestamp"][:13]] += float(r[col])
        truth: dict[str, float] = Counter()
        for t, v in series[role].items():
            truth[t.strftime("%Y-%m-%dT%H")] += v
        assert set(per_hour) == set(truth)
        assert all(abs(per_hour[h] - truth[h]) < 0.001 for h in truth)


def test_pv_follows_sun_and_night_hour_is_flat():
    hour = datetime(2026, 6, 21, 10, tzinfo=UTC)
    w = dg.solar_weights(hour)
    assert math.isclose(sum(w), 1.0)
    assert w == tuple(sorted(w))  # sun rising within the morning hour
    night = dg.solar_weights(datetime(2026, 6, 21, 0, tzinfo=UTC))
    assert night == dg.flat_weights()
    assert dg.sin_elevation(datetime(2026, 6, 21, 12, tzinfo=UTC), 52.1, 5.18) > 0.8


# AC-2
def test_base_load_never_negative_and_clipping_counted(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    stats = json.loads((data / "statistics.json").read_text())
    # push the EV counter above the house load for three hours
    for row in stats["sensor.example_ev_energy"][5:8]:
        row["change"] = row["change"] + 50.0
    (data / "statistics.json").write_text(json.dumps(stats))
    report = bb.build(data, data / "ids.json", tmp_path / "out")
    rows = _read(tmp_path / "out")
    assert all(float(r["base_load_kwh"]) >= 0 for r in rows)
    assert report["clipped_hours"] == 3
    assert report["clipped_kwh"] > 3 * 40


def test_main_prints_clip_report_line(tmp_path, capsys):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    rc = bb.main(
        [
            "--data",
            str(data),
            "--config",
            str(data / "ids.json"),
            "--out",
            str(tmp_path / "out"),
        ]
    )
    assert rc == 0
    assert "base_load_clipped: 0 hours" in capsys.readouterr().out


def test_negative_counter_change_is_clipped_and_counted(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    stats = json.loads((data / "statistics.json").read_text())
    stats["sensor.example_boiler_energy"][3]["change"] = -2.0
    (data / "statistics.json").write_text(json.dumps(stats))
    report = bb.build(data, data / "ids.json", tmp_path / "out")
    assert report["negative_changes"] == [{"role": "boiler", "rows": 1}]


# AC-3
def test_out_inside_git_tree_is_refused(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    inside = REPO / "benchmarks" / "2026-under-2027" / "unused-out"
    with pytest.raises(PrivacyError):
        bb.build(data, data / "ids.json", inside)
    assert not inside.exists()
    rc = bb.main(
        ["--data", str(data), "--config", str(data / "ids.json"), "--out", str(inside)]
    )
    assert rc == 2
    assert not inside.exists()


def test_data_and_config_inside_git_tree_are_refused(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    with pytest.raises(PrivacyError):
        bb.build(_BASE / "fixtures", data / "ids.json", tmp_path / "o1")
    with pytest.raises(PrivacyError):
        bb.build(data, _BASE / "tests" / "ids.json", tmp_path / "o2")


# AC-4
def test_margin_known_error_handcrafted():
    hour = datetime(2026, 6, 21, 10, tzinfo=UTC)
    # quarters 1,1,1,5 kWh as 3 five-minute slots each: flat split gives 2 each
    per_quarter = [1.0, 1.0, 1.0, 5.0]
    five = {hour + timedelta(minutes=5 * i): per_quarter[i // 3] / 3 for i in range(12)}
    rep = dg.margin_report(
        {"load": {hour: 8.0}},
        {"load": five},
        {"load": lambda h: dg.flat_weights()},
    )
    s = rep["series"][0]
    assert s["quarters_compared"] == 4
    assert math.isclose(s["mae_kwh"], 1.5)  # |2-1|*3 + |2-5| over 4
    assert math.isclose(s["max_abs_error_kwh"], 3.0)
    assert math.isclose(s["rmse_kwh"], math.sqrt((1 + 1 + 1 + 9) / 4))
    assert math.isclose(s["mean_quarter_kwh"], 2.0)
    assert math.isclose(s["mae_pct"], 75.0)


def test_margin_report_on_synthetic_fixture_matches_independent_error(tmp_path):
    _, out, report, series = _build(tmp_path, date(2026, 6, 1), 2)
    pv = next(s for s in report["margin"]["series"] if s["role"] == "pv")
    # independent recomputation straight from the generated 5-minute truth
    errs = []
    for t in sorted(series["pv"]):
        if t.minute % 15:
            continue
        q = sum(series["pv"][t + timedelta(minutes=5 * i)] for i in range(3))
        h = t.replace(minute=0)
        hour_sum = sum(series["pv"][h + timedelta(minutes=5 * i)] for i in range(12))
        est = hour_sum * dg.solar_weights(h)[t.minute // 15]
        errs.append(abs(est - q))
    assert pv["quarters_compared"] == len(errs)
    assert math.isclose(pv["mae_kwh"], sum(errs) / len(errs), rel_tol=1e-9)
    assert pv["mae_kwh"] > 0
    written = json.loads((out / "margin_report.json").read_text())
    assert written == report["margin"]


def test_margin_not_available_without_five_minute_data(tmp_path):
    report = _build(tmp_path, date(2026, 6, 1), 1, five=False)[2]
    assert report["margin"]["status"] == "not_available"


def test_margin_skips_incomplete_hours():
    hour = datetime(2026, 6, 21, 10, tzinfo=UTC)
    five = {hour + timedelta(minutes=5 * i): 0.1 for i in range(11)}
    rep = dg.margin_report(
        {"x": {hour: 1.2}}, {"x": five}, {"x": lambda h: dg.flat_weights()}
    )
    assert rep["series"][0]["hours_compared"] == 0


# coverage and gaps
def test_gaps_are_excluded_and_reported_per_quarter(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=2)
    stats = json.loads((data / "statistics.json").read_text())
    del stats["sensor.example_pv_energy"][10:14]  # 4 missing hours
    del stats["sensor.example_boiler_energy"][20:22]
    (data / "statistics.json").write_text(json.dumps(stats))
    report = bb.build(data, data / "ids.json", tmp_path / "out")
    cov = {c["role"]: c for c in report["coverage"]}
    assert cov["pv"]["hours_missing"] == 4
    assert cov["pv"]["gap_runs"] == 1
    assert cov["pv"]["longest_gap_hours"] == 4
    assert cov["boiler"]["hours_missing"] == 2
    assert cov["pv"]["quarter"][0]["period"] == "2026-Q2"
    assert report["rows"] == (48 - 4) * 4


def test_missing_required_role_is_an_error(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    cfg = json.loads((data / "ids.json").read_text())
    cfg["entities"] = {k: v for k, v in cfg["entities"].items() if v["role"] != "pv"}
    (data / "ids.json").write_text(json.dumps(cfg))
    with pytest.raises(bb.BuildError):
        bb.build(data, data / "ids.json", tmp_path / "out")


def test_unit_conversion_wh(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    cfg = json.loads((data / "ids.json").read_text())
    cfg["entities"]["sensor.example_pv_energy"]["unit"] = "Wh"
    (data / "ids.json").write_text(json.dumps(cfg))
    stats = json.loads((data / "statistics.json").read_text())
    baseline = bb.build(tmp_path / "data", data / "ids.json", tmp_path / "o")
    del baseline
    pv_wh_total = sum(r["change"] for r in stats["sensor.example_pv_energy"]) / 1000
    rows = _read(tmp_path / "o")
    assert math.isclose(
        sum(float(r["pv_kwh"]) for r in rows), pv_wh_total, abs_tol=0.01
    )


def test_temperature_interpolates_and_missing_is_empty(tmp_path):
    weather = tmp_path / "w.csv"
    weather.write_text(
        "timestamp_utc,temperature_2m\n2026-06-01T00:00:00Z,10.0\n2026-06-01T01:00:00Z,14.0\n"
    )
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    report = bb.build(data, data / "ids.json", tmp_path / "out", weather_path=weather)
    rows = _read(tmp_path / "out")
    assert [r["temp_c"] for r in rows[:4]] == [
        "10.000000",
        "11.000000",
        "12.000000",
        "13.000000",
    ]
    assert rows[4]["temp_c"] == "14.000000"
    assert rows[5]["temp_c"] == ""
    assert report["temp_missing_rows"] == len(rows) - 5


# manifest and outputs
def test_manifest_matches_schema_and_hashes(tmp_path):
    _, out, report, _ = _build(tmp_path, date(2026, 6, 1), 1)
    manifest = json.loads((out / "data-manifest.json").read_text())
    schema = json.loads((_BASE / "config" / "data-manifest.schema.json").read_text())
    assert set(schema["required"]) <= set(manifest) <= set(schema["properties"])
    assert set(manifest["outputs"][0]) == set(
        schema["properties"]["outputs"]["items"]["required"]
    )
    import hashlib

    digest = hashlib.sha256((out / "bundle_15min.csv").read_bytes()).hexdigest()
    assert manifest["outputs"][0]["sha256"] == digest
    assert manifest["outputs"][0]["rows"] == report["rows"] == 96
    assert "sensor." not in (out / "report.json").read_text()
    assert "sensor." not in (out / "data-manifest.json").read_text()


def test_overlapping_snapshots_are_deduplicated(tmp_path):
    data = tmp_path / "data"
    ms.make(data / "a", start=date(2026, 6, 1), days=1)
    ms.make(data / "b", start=date(2026, 6, 1), days=2)
    report = bb.build(data, data / "a" / "ids.json", tmp_path / "out")
    assert report["duplicate_rows"] == 24 * len(ms.ENTITIES)
    assert report["rows"] == 48 * 4


# AC-5 / AC-6
def test_fixture_is_seeded_and_deterministic(tmp_path):
    ms.make(tmp_path / "a", seed=3, days=1)
    ms.make(tmp_path / "b", seed=3, days=1)
    ms.make(tmp_path / "c", seed=4, days=1)
    a = (tmp_path / "a" / "statistics.json").read_bytes()
    assert a == (tmp_path / "b" / "statistics.json").read_bytes()
    assert a != (tmp_path / "c" / "statistics.json").read_bytes()


def test_committed_files_have_only_generic_ids():
    cfg = json.loads((_BASE / "config" / "statistic_ids.example.json").read_text())
    assert all(i.startswith("sensor.example_") for i in cfg["entities"])
    assert bb.read_mapping(_BASE / "config" / "statistic_ids.example.json")
    for path in _BASE.rglob("*"):
        if path == Path(__file__):
            continue  # this file names the needles
        if path.is_file() and path.suffix in {".py", ".json", ".md"}:
            text = path.read_text(encoding="utf-8")
            assert "/inputs/" not in text, path
            assert "ha-snapshot" not in text, path
            assert "duckdns" not in text, path


def test_no_custom_components_change_vs_main():
    """No commit of this benchmark changes the integration (custom_components)."""
    assert private_results.benchmark_commits_touching("custom_components") == []


def test_scale_calibrates_and_bad_scale_is_rejected(tmp_path):
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    stats = json.loads((data / "statistics.json").read_text())
    total = sum(r["change"] for r in stats["sensor.example_pv_energy"])
    cfg = json.loads((data / "ids.json").read_text())
    cfg["entities"]["sensor.example_pv_energy"]["scale"] = 0.5
    (data / "ids.json").write_text(json.dumps(cfg))
    bb.build(data, data / "ids.json", tmp_path / "o")
    got = sum(float(r["pv_kwh"]) for r in _read(tmp_path / "o"))
    assert math.isclose(got, total / 2, abs_tol=0.01)
    cfg["entities"]["sensor.example_pv_energy"]["scale"] = 0
    (data / "ids.json").write_text(json.dumps(cfg))
    with pytest.raises(bb.BuildError):
        bb.build(data, data / "ids.json", tmp_path / "o2")


# Derived house load (energy balance) --------------------------------------
BAT_CHARGE = "sensor.example_battery_charge"
BAT_DISCHARGE = "sensor.example_battery_discharge"
HOUSE = "sensor.example_house_energy"
IMPORT = "sensor.example_grid_import"
EXPORT = "sensor.example_grid_export"
PV = "sensor.example_pv_energy"
JUNE = "2026-06"


def _patched_fixture(tmp_path: Path, edits: dict, battery: dict | None = None):
    """One synthetic June day; ``edits`` maps (entity, hour index) to a new change.

    ``battery`` maps (role, hour index) to kWh; both battery entities are added to
    the mapping with 0 kWh in every other hour.
    """
    data = tmp_path / "data"
    ms.make(data, start=date(2026, 6, 1), days=1)
    stats = json.loads((data / "statistics.json").read_text())
    for (ident, i), value in edits.items():
        stats[ident][i]["change"] = value
    ids = json.loads((data / "ids.json").read_text())
    for ident, role in (
        (BAT_CHARGE, "battery_charge"),
        (BAT_DISCHARGE, "battery_discharge"),
    ):
        ids["entities"][ident] = {"role": role, "unit": "kWh"}
        stats[ident] = [
            {**row, "change": (battery or {}).get((role, i), 0.0)}
            for i, row in enumerate(stats[PV])
        ]
    (data / "statistics.json").write_text(json.dumps(stats))
    (data / "ids.json").write_text(json.dumps(ids))
    return data, stats


def _hour_sum(rows: list[dict], col: str, i: int) -> float:
    return sum(float(r[col]) for r in rows[4 * i : 4 * i + 4])


def _month(out: Path) -> dict:
    manifest = json.loads((out / "data-manifest.json").read_text())
    assert manifest["months"] == json.loads((out / "report.json").read_text())["months"]
    return manifest["months"][JUNE]


# AC-1
def test_default_load_is_derived_from_the_balance_and_never_negative(tmp_path):
    # evening hour: the house meter reads negative while the battery exports
    data, stats = _patched_fixture(
        tmp_path, {(HOUSE, 20): -6.0}, {("battery_discharge", 20): 5.0}
    )
    out = tmp_path / "out"
    bb.build(data, data / "ids.json", out)
    rows = _read(out)
    assert all(float(r["house_load_kwh"]) >= 0 for r in rows)
    expected = (
        sum(stats[e][20]["change"] for e in (IMPORT, PV))
        - stats[EXPORT][20]["change"]
        + 5.0
    )
    assert expected > 0
    assert _hour_sum(rows, "house_load_kwh", 20) == pytest.approx(expected, abs=1e-4)
    # the metered value stays visible as a diagnostic
    assert _hour_sum(rows, "house_metered_kwh", 20) == pytest.approx(-6.0, abs=1e-4)
    month = _month(out)
    assert month["metered_negative_hours"] == 1
    assert month["load_clipped_hours"] == 0
    assert month["residual_over_1kwh_hours"] == 1
    assert month["residual_max_abs_kwh"] == pytest.approx(6.0 + expected, abs=1e-4)


# AC-1, AC-2
def test_derived_below_zero_is_clipped_and_counted(tmp_path):
    # a night hour that exports 5 kWh without PV or battery: balance is -5 kWh
    data, _ = _patched_fixture(tmp_path, {(IMPORT, 2): 0.0, (EXPORT, 2): 5.0})
    out = tmp_path / "out"
    bb.build(data, data / "ids.json", out)
    rows = _read(out)
    assert all(float(r["house_load_kwh"]) >= 0 for r in rows)
    assert _hour_sum(rows, "house_load_kwh", 2) == 0.0
    month = _month(out)
    assert month["load_clipped_hours"] == 1
    assert month["load_clipped_kwh"] == pytest.approx(5.0, abs=1e-6)


# AC-2
def test_spike_hour_is_replaced_not_dropped_and_counted(tmp_path):
    data, _ = _patched_fixture(tmp_path, {(HOUSE, 10): 4653.0})
    out = tmp_path / "out"
    report = bb.build(data, data / "ids.json", out)
    rows = _read(out)
    assert report["rows"] == len(rows) == 96  # no quarter lost
    truth = ms.truth(7, date(2026, 6, 1), 1)
    true_house = sum(
        truth["house_load"][t] for t in truth["house_load"] if t.hour == 10
    )
    assert _hour_sum(rows, "house_load_kwh", 10) == pytest.approx(true_house, abs=1e-4)
    assert max(float(r["house_load_kwh"]) for r in rows) < 10
    month = _month(out)
    assert month["spike_hours_replaced"] == 1
    # the spike does not poison the residual statistics
    assert month["residual_max_abs_kwh"] < 1e-6


# AC-2
def test_minus_80_kwh_hour_gives_non_negative_load_and_is_counted(tmp_path):
    data, _ = _patched_fixture(tmp_path, {(HOUSE, 13): -80.6})
    out = tmp_path / "out"
    report = bb.build(data, data / "ids.json", out)
    rows = _read(out)
    assert report["rows"] == 96
    assert all(float(r["house_load_kwh"]) >= 0 for r in rows)
    assert _hour_sum(rows, "house_metered_kwh", 13) == pytest.approx(-80.6, abs=1e-4)
    month = _month(out)
    assert month["metered_negative_hours"] == 1
    assert month["spike_hours_replaced"] == 0
    assert month["residual_max_abs_kwh"] > 80


def test_metered_source_option_uses_the_clipped_meter(tmp_path):
    data, _ = _patched_fixture(tmp_path, {(HOUSE, 13): -80.6, (HOUSE, 10): 2.0})
    out = tmp_path / "out"
    bb.build(data, data / "ids.json", out, load_source="metered")
    rows = _read(out)
    assert _hour_sum(rows, "house_load_kwh", 13) == 0.0
    assert _hour_sum(rows, "house_load_kwh", 10) == pytest.approx(2.0, abs=1e-4)
    month = _month(out)
    assert month["load_clipped_hours"] == 1
    assert month["load_clipped_kwh"] == pytest.approx(80.6, abs=1e-4)
    assert json.loads((out / "report.json").read_text())["load_source"] == "metered"


def test_cli_default_is_derived_and_flag_selects_metered(tmp_path, capsys):
    data, _ = _patched_fixture(tmp_path, {})
    for flag, name in (([], "derived"), (["--load-source", "metered"], "metered")):
        out = tmp_path / name
        rc = bb.main(
            [
                "--data",
                str(data),
                "--config",
                str(data / "ids.json"),
                "--out",
                str(out),
                *flag,
            ]
        )
        assert rc == 0
        assert json.loads((out / "report.json").read_text())["load_source"] == name


def test_hour_without_grid_data_falls_back_to_the_meter_and_is_counted(tmp_path):
    data, stats = _patched_fixture(tmp_path, {})
    stats[IMPORT].pop(4)
    (data / "statistics.json").write_text(json.dumps(stats))
    out = tmp_path / "out"
    bb.build(data, data / "ids.json", out)
    rows = _read(out)
    assert _hour_sum(rows, "house_load_kwh", 4) == pytest.approx(
        stats[HOUSE][4]["change"], abs=1e-4
    )
    assert _month(out)["metered_fallback_hours"] == 1


def test_derived_source_without_grid_roles_is_refused(tmp_path):
    data, _ = _patched_fixture(tmp_path, {})
    ids = json.loads((data / "ids.json").read_text())
    ids["entities"] = {
        k: v for k, v in ids["entities"].items() if v["role"] != "grid_export"
    }
    (data / "ids.json").write_text(json.dumps(ids))
    with pytest.raises(bb.BuildError, match="grid_import and grid_export"):
        bb.build(data, data / "ids.json", tmp_path / "out")
    bb.build(data, data / "ids.json", tmp_path / "out2", load_source="metered")


def _drop_roles(data: Path, roles: set[str]) -> None:
    ids = json.loads((data / "ids.json").read_text())
    ids["entities"] = {
        k: v for k, v in ids["entities"].items() if v["role"] not in roles
    }
    (data / "ids.json").write_text(json.dumps(ids))


# AC-1
@pytest.mark.parametrize(
    "missing",
    [
        {"battery_charge"},
        {"battery_discharge"},
        {"battery_charge", "battery_discharge"},
    ],
)
def test_derived_load_refuses_a_mapping_without_battery_roles(tmp_path, missing):
    data, _ = _patched_fixture(tmp_path, {})
    _drop_roles(data, missing)
    out = tmp_path / "out"
    with pytest.raises(bb.BuildError, match="battery roles") as exc:
        bb.build(data, data / "ids.json", out)
    for role in missing:
        assert role in str(exc.value)
    assert not (out / "bundle_15min.csv").exists()
    # through the CLI: refused, exit code 2
    rc = bb.main(
        ["--data", str(data), "--config", str(data / "ids.json"), "--out", str(out)]
    )
    assert rc == 2


# AC-1
def test_opt_out_builds_and_records_the_missing_battery_roles(tmp_path):
    data, _ = _patched_fixture(tmp_path, {})
    _drop_roles(data, {"battery_charge", "battery_discharge"})
    out = tmp_path / "out"
    report = bb.build(data, data / "ids.json", out, allow_missing_battery_roles=True)
    manifest = json.loads((out / "data-manifest.json").read_text())
    expected = ["battery_charge", "battery_discharge"]
    assert report["battery_roles_missing"] == expected
    assert manifest["battery_roles_missing"] == expected
    # without the opt-out nothing is recorded as missing
    full, _ = _patched_fixture(tmp_path / "full", {})
    ok = bb.build(full, full / "ids.json", tmp_path / "out_full")
    assert ok["battery_roles_missing"] == []
    # the opt-out flag on the CLI
    rc = bb.main(
        [
            "--data",
            str(data),
            "--config",
            str(data / "ids.json"),
            "--out",
            str(tmp_path / "out_cli"),
            "--allow-missing-battery-roles",
        ]
    )
    assert rc == 0


# AC-1
def test_hour_with_missing_battery_value_falls_back_and_is_counted(tmp_path):
    data, stats = _patched_fixture(
        tmp_path, {(HOUSE, 6): 2.0}, {("battery_discharge", 6): 1.0}
    )
    stats[BAT_DISCHARGE].pop(6)  # mapped role, but no value for this hour
    (data / "statistics.json").write_text(json.dumps(stats))
    out = tmp_path / "out"
    bb.build(data, data / "ids.json", out)
    rows = _read(out)
    # metered value (2.0), not the balance with the battery taken as 0
    assert _hour_sum(rows, "house_load_kwh", 6) == pytest.approx(2.0, abs=1e-4)
    month = _month(out)
    assert month["battery_missing_hours"] == 1
    assert month["metered_fallback_hours"] == 1
    assert month["residual_over_1kwh_hours"] == 0
