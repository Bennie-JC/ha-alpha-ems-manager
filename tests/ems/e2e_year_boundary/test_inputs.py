"""Tests for the year-boundary e2e inputs: prices, relabel, profiles, loader."""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from tests.ems.e2e_year_boundary import inputs

_ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "fetch_nl_dayahead_prices", _ROOT / "scripts" / "fetch_nl_dayahead_prices.py"
)
fetch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch)

D = dt.date
UTC = dt.UTC


# ---------------------------------------------------------------- AC-1 fixture


def test_manifest_matches_csv_hash_rows_and_metadata():
    manifest = json.loads(inputs.MANIFEST.read_text(encoding="utf-8"))
    raw = inputs.PRICE_CSV.read_bytes()
    assert manifest["sha256"] == hashlib.sha256(raw).hexdigest()
    assert manifest["rows"] == 4 * 96 == len(inputs.load_source_prices())
    assert manifest["file"] == inputs.PRICE_CSV.name
    assert manifest["licence"] == "CC BY 4.0"
    assert manifest["source_url"].startswith(
        "https://api.energy-charts.info/price?bzn=NL"
    )
    assert manifest["fetch_date"]
    assert manifest["period_days"] == ["2026-12-24", "2026-12-27"]


# ---------------------------------------------------------------- AC-2 prices_for


@pytest.mark.parametrize(
    ("target", "source"),
    [
        (D(2026, 12, 31), D(2026, 12, 24)),
        (D(2027, 1, 1), D(2026, 12, 25)),
        (D(2027, 1, 2), D(2026, 12, 26)),
        (D(2027, 1, 3), D(2026, 12, 27)),
    ],
)
def test_prices_for_is_the_source_day_shifted_a_week(target, source):
    got = inputs.prices_for(target)
    src = inputs.load_source_prices()
    assert len(got) == 96
    assert target.weekday() == source.weekday()
    assert list(got.values()) == [src[q] for q in inputs.day_quarters(source)]
    assert list(got) == inputs.day_quarters(target)


def test_prices_for_covers_96_hours_without_gap_or_duplicate():
    keys = []
    for day in inputs.DAY_MAP:
        keys += list(inputs.prices_for(day))
    first = dt.datetime(2026, 12, 30, 23, 0, tzinfo=UTC)
    assert keys[0] == first  # 31-12 00:00 Amsterdam
    assert keys == [first + dt.timedelta(minutes=15 * i) for i in range(384)]


def test_prices_for_rejects_other_days():
    with pytest.raises(ValueError, match="not one of"):
        inputs.prices_for(D(2027, 1, 4))


# ---------------------------------------------------------------- AC-3 relabel


def test_relabel_keeps_prices_on_target_local_date():
    out = inputs.relabel(D(2026, 12, 24), D(2027, 1, 14))
    assert list(out) == inputs.day_quarters(D(2027, 1, 14))
    assert list(out.values()) == list(
        inputs.relabel(D(2026, 12, 24), D(2026, 12, 24)).values()
    )
    assert next(iter(out)).astimezone(inputs.AMS).hour == 0


def test_relabel_refuses_dst_days_and_missing_source():
    table = inputs.load_source_prices()
    with pytest.raises(ValueError, match="96-quarter"):
        inputs.relabel(D(2026, 12, 24), D(2027, 3, 28), table)  # 92-quarter day
    with pytest.raises(ValueError, match="no source price"):
        inputs.relabel(D(2026, 12, 24), D(2026, 12, 31), {})


# ---------------------------------------------------------------- AC-4 profile


def test_synthetic_profile_is_deterministic_and_seed_dependent():
    a = inputs.synthetic_profile(7)
    assert a == inputs.synthetic_profile(7)
    assert a != inputs.synthetic_profile(8)
    assert len(a["load_kwh"]) == len(a["pv_kwh"]) == 384
    assert all(v > 0 for v in a["load_kwh"].values())


def test_synthetic_pv_is_zero_at_night_and_positive_by_day():
    pv = inputs.synthetic_profile(3)["pv_kwh"]
    for slot, kwh in pv.items():
        hour = slot.astimezone(inputs.AMS).hour
        if hour < 8 or hour >= 17:
            assert kwh == 0.0
    assert any(v > 0 for v in pv.values())
    assert max(pv.values()) <= 1.2 * 0.25


# ---------------------------------------------------------------- AC-5 private


def _write_private(folder: Path) -> Path:
    path = folder / inputs.PRIVATE_FILE
    lines = ["timestamp_utc,load_kwh,pv_kwh"]
    for n in range(96 * 2):
        stamp = dt.datetime(2026, 12, 20, tzinfo=UTC) + dt.timedelta(minutes=15 * n)
        lines.append(f"{stamp:%Y-%m-%dT%H:%M:%SZ},0.1,0.05")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_private_loader_unset_env_returns_none():
    assert inputs.load_private_summary({}) is None


def test_private_loader_gives_aggregates_only(tmp_path, monkeypatch):
    # tmp_path is outside any git tree
    monkeypatch.setattr(inputs, "inside_git_tree", lambda p: False)
    path = _write_private(tmp_path)
    summary = inputs.load_private_summary({inputs.PRIVATE_ENV: str(tmp_path)})
    assert summary == {
        "rows": 192,
        "days": 2,
        "load_kwh_total": 19.2,
        "pv_kwh_total": 9.6,
        "load_kwh_per_day": 9.6,
        "pv_kwh_per_day": 4.8,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    text = json.dumps(summary)
    assert "2026-12-20T" not in text and "timestamp" not in text
    assert all(not isinstance(v, (list, dict)) for v in summary.values())


def test_private_loader_refuses_path_inside_git_tree():
    with pytest.raises(PermissionError):
        inputs.load_private_summary({inputs.PRIVATE_ENV: str(_ROOT / "tests")})


def test_private_manifest_has_file_rows_period_sha256(tmp_path):
    path = _write_private(tmp_path)
    manifest = inputs.private_manifest(path)
    assert set(manifest) == {"file", "rows", "period", "sha256"}
    assert manifest["rows"] == 192 and manifest["file"] == inputs.PRIVATE_FILE
    assert manifest["period"] == ["2026-12-20T00:00:00Z", "2026-12-21T23:45:00Z"]


# ---------------------------------------------------------------- AC-6 no home data


def test_fixture_dir_holds_only_price_csv_and_manifest():
    names = {p.name for p in inputs.FIXTURES.iterdir()}
    assert names == {inputs.PRICE_CSV.name, inputs.MANIFEST.name}
    assert "synthetic" not in inputs.PRICE_CSV.name


def test_gitignore_covers_private_input_patterns():
    text = (_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "tests/ems/e2e_year_boundary/private/" in text
    assert "history*.csv" in text
    probe = subprocess.run(
        [
            "git",
            "check-ignore",
            "-q",
            "tests/ems/e2e_year_boundary/private/history.csv",
        ],
        cwd=_ROOT,
    )
    assert probe.returncode == 0


# ------------------------------------------------------ fetch script (stubbed)


def _payload(days: int = 4, step: int = 900, unit: str = "EUR / MWh"):
    first = 1798066800
    n = days * 96
    return {
        "license_info": "CC BY 4.0 test",
        "unix_seconds": [first + step * i for i in range(n)],
        "price": [10.0 + i for i in range(n)],
        "unit": unit,
    }


def test_fetch_script_writes_csv_and_manifest_from_stub(tmp_path):
    body = json.dumps(_payload()).encode()
    csv_path, manifest_path = fetch.run(
        D(2026, 12, 24), D(2026, 12, 27), tmp_path, D(2026, 12, 27), lambda url: body
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["rows"] == 384
    assert manifest["sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    first = inputs.load_source_prices(csv_path)
    assert first[dt.datetime(2026, 12, 23, 23, 0, tzinfo=UTC)] == pytest.approx(0.010)


@pytest.mark.parametrize(
    "payload",
    [_payload(step=3600), _payload(days=3), _payload(unit="EUR / kWh")],
)
def test_fetch_script_refuses_hourly_short_or_wrong_unit(payload, tmp_path):
    with pytest.raises(fetch.FetchError):
        fetch.run(
            D(2026, 12, 24),
            D(2026, 12, 27),
            tmp_path,
            D(2026, 12, 27),
            lambda url: json.dumps(payload).encode(),
        )
    assert list(tmp_path.iterdir()) == []


def test_fetch_script_refuses_null_prices(tmp_path):
    payload = _payload()
    payload["price"][5] = None
    with pytest.raises(fetch.FetchError, match="null"):
        fetch.parse_response(payload, D(2026, 12, 24), D(2026, 12, 27))
