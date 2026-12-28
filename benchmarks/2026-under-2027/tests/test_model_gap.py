"""Tests for model_gap.py. Synthetic weather and a synthetic measured bundle only:
no household data, no network (the KNMI parser reads a fixture text)."""

from __future__ import annotations

import csv
import json
import math
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))

import build_bundle as bb  # noqa: E402
import model_gap as mg  # noqa: E402
import run_benchmark as rb  # noqa: E402

from tools.simulation.privacy import PrivacyError  # noqa: E402

TZ = ZoneInfo("Europe/Amsterdam")
A, B, K = 2.0, 0.5, 0.01
FIRST = datetime(2026, 3, 12, 17, tzinfo=UTC)  # first measured quarter
WX_START = datetime(2025, 12, 31, 23, tzinfo=UTC)
WX_END = datetime(2026, 7, 1, tzinfo=UTC)


def _weather() -> dict:
    """Deterministic weather: temperature varies by day and hour, radiation by sun."""
    wx = {}
    h = WX_START
    while h < WX_END:
        doy = h.timetuple().tm_yday
        temp = (
            8 - 8 * math.cos(2 * math.pi * (doy - 20) / 365) + 3 * math.sin(h.day * 1.7)
        )
        temp += 2 * math.sin(2 * math.pi * (h.hour - 9) / 24)
        sun = max(0.0, math.sin(math.pi * (h.hour - 6) / 12))
        rad = 250 * sun * (0.3 + 0.7 * abs(math.sin(doy * 0.9)))
        wx[h] = (round(temp, 1), round(rad, 2))
        h += mg.HOUR
    return wx


def _profile(h: datetime) -> float:
    """Unnormalised hourly weight: workday and weekend differ."""
    local = h.astimezone(TZ)
    base = 1.0 + (2.0 if 17 <= local.hour <= 20 else 0.0)
    if local.weekday() >= 5:
        base += 1.5 if 10 <= local.hour <= 14 else 0.0
    else:
        base += 1.0 if 7 <= local.hour <= 8 else 0.0
    return base


def _write_bundle(path: Path, wx: dict, end: datetime) -> None:
    """Measured quarters from FIRST to ``end`` that follow a/b/k exactly."""
    days: dict = {}
    for h in wx:
        days.setdefault(h.astimezone(TZ).date(), []).append(h)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(bb.COLUMNS)
        h = FIRST
        while h < end:
            d = h.astimezone(TZ).date()
            span = days[d]
            weights = [_profile(x) for x in span]
            hdd = max(0.0, mg.HDD_BASE_C - sum(wx[x][0] for x in span) / len(span))
            load_h = (A + B * hdd) * _profile(h) / sum(weights)
            pv_h = K * wx[h][1]
            for q in range(4):
                w.writerow(
                    [
                        (h + q * timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        f"{pv_h / 4:.6f}",
                        f"{load_h / 4:.6f}",
                        f"{load_h / 4:.6f}",
                        f"{load_h / 4:.6f}",
                        "0.000000",
                        "0.000000",
                        "0.000000",
                        "0.100000",
                        "0.000000",
                        "5.000000",
                    ]
                )
            h += mg.HOUR


@pytest.fixture(scope="module")
def fx(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("gap")
    wx = _weather()
    bundle = tmp / "bundle_15min.csv"
    _write_bundle(bundle, wx, datetime(2026, 6, 30, tzinfo=UTC))
    weather = tmp / "wx.csv"
    mg.write_weather(weather, wx)
    return {"tmp": tmp, "wx": wx, "bundle": bundle, "weather": weather}


# KNMI parser -------------------------------------------------------------
KNMI_FIXTURE = """\
# BRON: ROYAL NETHERLANDS METEOROLOGICAL INSTITUTE (KNMI)
# STN      LON(east)   LAT(north)     ALT(m)  NAME
# 260:         5.177       52.100       1.90  DE BILT
# YYYYMMDD = datum
# HH       = tijd (UT), 1..24
# T        = temperatuur (0.1 graden Celsius)
# Q        = globale straling (J/cm2)

# STN,YYYYMMDD,   HH,   T,   Q
  260,20260101,    1,  -15,    0
  260,20260101,    2,  -20,    0
  260,20260101,   12,   35,   42
  260,20260101,   24,   12,    0
  260,20260102,    1,     ,    3
  260,20260102,    2,   10,
  260,20260102,    3,   abc,    1
  260,20260102,   25,   10,    1
  260,20260102,    5,   10,   -4
"""


def test_knmi_parser_handles_fixture():
    wx = mg.parse_knmi(KNMI_FIXTURE)
    # HH is hour-ending: HH=1 is the hour starting 00:00 UTC, HH=24 starts 23:00.
    assert wx[datetime(2026, 1, 1, 0, tzinfo=UTC)] == (-1.5, 0.0)
    assert wx[datetime(2026, 1, 1, 1, tzinfo=UTC)] == (-2.0, 0.0)
    assert wx[datetime(2026, 1, 1, 11, tzinfo=UTC)] == (3.5, 42.0)
    assert wx[datetime(2026, 1, 1, 23, tzinfo=UTC)] == (1.2, 0.0)
    # empty T or Q, a non-number, HH=25 and a negative radiation are skipped
    assert len(wx) == 4


def test_weather_csv_round_trip(tmp_path):
    wx = mg.parse_knmi(KNMI_FIXTURE)
    mg.write_weather(tmp_path / "w.csv", wx)
    assert mg.read_weather_csv(tmp_path / "w.csv") == wx


# fit ------------------------------------------------------------------------
def test_fit_recovers_known_parameters(fx):
    hours, first = mg.read_bundle_hours(fx["bundle"])
    assert first == FIRST
    m = mg.fit(hours, fx["wx"], TZ)
    assert m["a"] == pytest.approx(A, rel=1e-3)
    assert m["b"] == pytest.approx(B, rel=1e-3)
    assert m["k"] == pytest.approx(K, rel=1e-3)
    assert m["sd"] < 1e-3
    assert sum(m["shape"][(False, i)] for i in range(24)) == pytest.approx(1.0)
    assert sum(m["shape"][(True, i)] for i in range(24)) == pytest.approx(1.0)
    # the partial first day (12 March, from 17:00) is not a full day: not used
    assert m["n_days"] == len(mg.full_days(hours, fx["wx"], TZ))
    assert datetime(2026, 3, 12, 20, tzinfo=UTC).astimezone(
        TZ
    ).date() not in mg.full_days(hours, fx["wx"], TZ)


def test_cold_days_get_more_weight():
    assert mg.is_cold(datetime(2026, 11, 3).date())
    assert mg.is_cold(datetime(2026, 12, 3).date())
    assert mg.is_cold(datetime(2026, 3, 13).date())
    assert not mg.is_cold(datetime(2026, 3, 12).date())
    assert not mg.is_cold(datetime(2026, 7, 1).date())
    xs, ys = [0.0, 1.0, 2.0], [0.0, 1.0, 5.0]
    flat = mg.wols(xs, ys, [1, 1, 1])
    heavy = mg.wols(xs, ys, [1, 1, 10])
    assert heavy[1] > flat[1]  # the heavy point pulls the slope up


def test_fit_refuses_too_little_data(fx):
    with pytest.raises(mg.ModelError):
        mg.fit({}, fx["wx"], TZ)


def test_cv_error_is_zero_on_exact_data_and_nonzero_on_noise(fx):
    hours, _ = mg.read_bundle_hours(fx["bundle"])
    cv = mg.cross_validate(hours, fx["wx"], TZ)
    assert {"2026-03", "2026-04", "2026-05", "2026-06"} <= set(cv)
    for r in cv.values():
        assert abs(r["load_err_pct"]) < 0.1
        assert abs(r["pv_err_pct"]) < 0.1
    noisy = {
        h: (pv * (1.3 if h.month == 5 else 1.0), ld) for h, (pv, ld) in hours.items()
    }
    cv2 = mg.cross_validate(noisy, fx["wx"], TZ)
    # May has 30% too much PV; leaving it out predicts the true level: about -23%
    assert cv2["2026-05"]["pv_err_pct"] == pytest.approx(-100 * 0.3 / 1.3, abs=1.0)
    assert mg.mean_abs(cv2, "pv_err_pct") > mg.mean_abs(cv, "pv_err_pct")


# merge ----------------------------------------------------------------------
def _read(path: Path) -> list[dict]:
    return list(csv.DictReader(path.open(encoding="utf-8")))


def test_gap_rows_are_flagged_and_never_mixed_with_measured(fx, tmp_path):
    rep = mg.run(fx["bundle"], fx["weather"], tmp_path / "o")
    rows = _read(tmp_path / "o" / "bundle_model_15min.csv")
    measured = _read(fx["bundle"])
    sim = [r for r in rows if r["simulated"] == "1"]
    meas = [r for r in rows if r["simulated"] == "0"]
    assert len(sim) == rep["modelled_quarters"] > 0
    assert len(meas) == len(measured)
    # modelled rows are exactly the quarters before the first measured one
    first_meas = datetime.fromisoformat(meas[0]["timestamp"].replace("Z", "+00:00"))
    assert first_meas == FIRST
    assert sim[0]["timestamp"] == "2025-12-31T23:00:00Z"
    assert sim[-1]["timestamp"] == "2026-03-12T16:45:00Z"
    assert [r["simulated"] for r in rows] == ["1"] * len(sim) + ["0"] * len(meas)
    stamps = [r["timestamp"] for r in rows]
    assert len(set(stamps)) == len(stamps) and stamps == sorted(stamps)
    # measured lines are untouched apart from the appended flag
    for got, want in zip(meas, measured, strict=True):
        assert {k: got[k] for k in bb.COLUMNS} == want
    # modelled values recover the exact synthetic truth (the fixture follows the model)
    # local day 10 Feb 2026 = 2026-02-09T23:00Z to 2026-02-10T23:00Z
    day = [
        r
        for r in sim
        if "2026-02-09T23:00:00Z" <= r["timestamp"] < "2026-02-10T23:00:00Z"
    ]
    assert len(day) == 96
    wx = fx["wx"]
    span = [datetime(2026, 2, 9, 23, tzinfo=UTC) + i * mg.HOUR for i in range(24)]
    hdd = max(0.0, 18 - sum(wx[x][0] for x in span) / 24)
    assert sum(float(r["house_load_kwh"]) for r in day) == pytest.approx(
        A + B * hdd, rel=2e-3
    )
    # EV/boiler/airco are not modelled, grid and metered columns stay empty
    assert sim[0]["ev_kwh"] == "0.000000" and sim[0]["grid_import_kwh"] == ""
    assert sim[0]["house_metered_kwh"] == ""
    assert rep["modelled"] is True


def test_exclude_flag_gives_the_measured_bundle_unchanged(fx, tmp_path):
    rep = mg.run(fx["bundle"], fx["weather"], tmp_path / "o", modelled="exclude")
    out = tmp_path / "o" / "bundle_model_15min.csv"
    assert out.read_bytes() == fx["bundle"].read_bytes()
    assert rep["modelled"] is False and rep["modelled_quarters"] == 0
    assert "simulated" not in out.read_text().splitlines()[0]
    manifest = json.loads((tmp_path / "o" / "model-manifest.json").read_text())
    assert manifest["outputs"][0]["simulated_rows"] == 0
    assert manifest["outputs"][0]["start"] == "2026-03-12T17:00:00Z"


def test_cli_include_and_exclude(fx, tmp_path):
    base = ["run", "--bundle", str(fx["bundle"]), "--weather", str(fx["weather"])]
    assert mg.main([*base, "--out", str(tmp_path / "i")]) == 0
    assert mg.main([*base, "--out", str(tmp_path / "e"), "--modelled", "exclude"]) == 0
    assert (
        "simulated"
        in (tmp_path / "i" / "bundle_model_15min.csv").read_text().splitlines()[0]
    )
    assert (tmp_path / "e" / "bundle_model_15min.csv").read_bytes() == fx[
        "bundle"
    ].read_bytes()


def test_report_has_uncertainty_totals_and_passes_privacy_check(fx, tmp_path):
    rep = mg.run(fx["bundle"], fx["weather"], tmp_path / "o")
    saved = json.loads((tmp_path / "o" / "model_report.json").read_text())
    assert saved == json.loads(json.dumps(rep))
    assert set(rep["totals"]) == {"2026-01", "2026-02", "2026-03"}
    for t in rep["totals"].values():
        assert t["house_kwh"] > 0 and t["pv_kwh"] > 0
    assert rep["uncertainty"]["load_err_pct"] is not None
    assert rep["uncertainty"]["pv_err_pct"] is not None
    assert {"pv_err_pct", "load_err_pct"} <= set(rep["cv"]["2026-04"])
    assert rep["fit"]["k_pv_kwh_per_jcm2"] == pytest.approx(K, rel=1e-3)
    hours = (FIRST - datetime(2025, 12, 31, 23, tzinfo=UTC)) / mg.HOUR
    assert rep["modelled_quarters"] == int(hours) * 4


def test_manifest_follows_schema(fx, tmp_path):
    mg.run(fx["bundle"], fx["weather"], tmp_path / "o")
    manifest = json.loads((tmp_path / "o" / "model-manifest.json").read_text())
    schema = json.loads((_BASE / "config" / "data-manifest.schema.json").read_text())
    assert set(schema["required"]) <= set(manifest) <= set(schema["properties"])
    props = schema["properties"]["outputs"]["items"]["properties"]
    out = manifest["outputs"][0]
    assert (
        set(schema["properties"]["outputs"]["items"]["required"])
        <= set(out)
        <= set(props)
    )
    assert out["simulated_rows"] > 0
    assert out["rows"] > out["simulated_rows"]


def test_refusals(fx, tmp_path):
    with pytest.raises(
        mg.ModelError
    ):  # gap start not before the first measured quarter
        mg.run(
            fx["bundle"],
            fx["weather"],
            tmp_path / "a",
            gap_start="2026-03-12T17:00:00Z",
        )
    with pytest.raises(PrivacyError):  # out inside the git tree
        mg.run(fx["bundle"], fx["weather"], _BASE / "out_model_refused")
    with pytest.raises(mg.ModelError):  # unknown mode
        mg.run(fx["bundle"], fx["weather"], tmp_path / "c", modelled="both")
    merged = tmp_path / "m"
    mg.run(fx["bundle"], fx["weather"], merged)
    with pytest.raises(mg.ModelError):
        mg.run(merged / "bundle_model_15min.csv", fx["weather"], tmp_path / "d")
    # weather that stops before the modelled period: refused, not guessed
    short = {h: v for h, v in fx["wx"].items() if h >= datetime(2026, 2, 1, tzinfo=UTC)}
    mg.write_weather(tmp_path / "short.csv", short)
    with pytest.raises(mg.ModelError):
        mg.run(fx["bundle"], tmp_path / "short.csv", tmp_path / "e")


def test_fetch_refuses_out_inside_git_tree():
    with pytest.raises(PrivacyError):
        mg.fetch_knmi("2025123124", "2026010124", _BASE / "knmi_refused.csv")


# runner: flag in results ---------------------------------------------------
def test_runner_flags_modelled_months(fx, tmp_path):
    mg.run(fx["bundle"], fx["weather"], tmp_path / "o")
    bundle = rb.read_bundle(tmp_path / "o" / "bundle_model_15min.csv")
    starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    cal = rb.st.load_calibration(_BASE / "config" / "calibration.example.json")
    jobs = {j["month"]: j for j in rb.build_jobs(bundle, starts, market, cal, None, 13)}
    assert jobs["2026-01"]["modelled_quarters"] == len(jobs["2026-01"]["idx"])
    assert 0 < jobs["2026-03"]["modelled_quarters"] < len(jobs["2026-03"]["idx"])
    assert jobs["2026-04"]["modelled_quarters"] == 0


def test_runner_results_carry_modelled_flag_and_totals(fx, tmp_path, monkeypatch):
    mg.run(fx["bundle"], fx["weather"], tmp_path / "o")
    monkeypatch.setattr(rb, "STRATEGY_NAMES", ("S0", "R"))
    monkeypatch.setattr(rb, "run_month", lambda job: _stub_month(job))
    args = _runner_args(tmp_path)
    res = rb.run(args)
    by = {m["month"]: m for m in res["monthly"]}
    assert by["2026-01"]["modelled"] is True and by["2026-02"]["modelled"] is True
    assert by["2026-03"]["modelled"] is True and by["2026-04"]["modelled"] is False
    assert by["2026-01"]["house_kwh"] > 0 and by["2026-01"]["pv_kwh"] >= 0
    # a modelled month is never a headline month; it is in the full-year view
    assert not by["2026-01"]["headline"]
    assert res["annual"]["modelled"]["S0"]["months"] == 3  # Jan, Feb, Mar
    assert (
        res["annual"]["measured_only"]["S0"]["months"] == 2
    )  # Apr, May (June is cut off)
    assert res["annual"]["full_year"]["S0"]["months"] == 5


def _stub_month(job):
    zero = dict.fromkeys(rb.SUM_KEYS, 0.0)
    row = {**zero, "end_soc_equal": True}
    return {
        "month": job["month"],
        "avg_import_price_eur_kwh": 0.0,
        "strategies": {n: dict(row) for n in rb.STRATEGY_NAMES},
    }


def _runner_args(tmp_path):
    import argparse

    return argparse.Namespace(
        bundle=str(tmp_path / "o" / "bundle_model_15min.csv"),
        calibration=str(_BASE / "config" / "calibration.example.json"),
        prices=str(rb.DEFAULT_PRICES),
        out=str(tmp_path / "ro"),
        sensor_start=None,
        jobs=1,
        fixed_monthly=None,
        price_known_hour=13,
    )
