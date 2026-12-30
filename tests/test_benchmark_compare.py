"""Tests for `benchmark_fixed.py compare` (synthetic rows, no household data)."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "benchmark_fixed", ROOT / "scripts/benchmark_fixed.py"
)
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)

MONTHS = [f"2026-{m:02d}" for m in range(1, 13)]


def _row(version="A", s3=900.0, s0=1200.0, s1=1000.0):
    return {
        "version": version,
        "commit": "c" * 7,
        "manifest_hash": "m" * 8,
        "manifest_version": 3,
        "eur_per_year": {"S0": s0, "S1": s1, "S3": s3},
        "cycles": {"S0": 0.0, "S1": 100.0, "S3": 150.0},
        "wear_eur": {"S0": 0.0, "S1": 20.0, "S3": 30.0},
        "net_before_wear_eur_per_year": {"S0": s0, "S1": s1 - 20.0, "S3": s3 - 30.0},
        "dc_kwh_charged": {"S0": 0.0, "S1": 900.0, "S3": 1000.0},
        "dc_kwh_discharged": {"S0": 0.0, "S1": 800.0, "S3": 900.0},
        "net_eur_by_month": {
            "S0": None,
            "S1": None,
            "S3": dict.fromkeys(MONTHS, 1.0),
        },
        "regime": "regime-x",
        "input_hashes": {"load": "h1", "price": "h2"},
        "runtime_s": 12.5,
        "harness_commit": "h" * 7,
    }


def _write(tmp_path, *rows):
    path = tmp_path / "history.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def _cell(text, label):
    line = next(x for x in text.splitlines() if x.startswith(f"| {label}"))
    return [c.strip() for c in line.strip("|").split("|")]


def test_happy_path_contains_all_parts():
    text = bf.compare_rows(_row("A"), _row("B", s3=850.0))
    for needle in (
        "Strategy: S3",
        "Regime: regime-x",
        "Other regimes: not available",
        "Net energy cost before wear",
        "Net energy cost including wear",
        "Cycles",
        "Wear (EUR)",
        "DC kWh charged",
        "DC kWh discharged",
        "Net per month 2026-01",
        "Net per quarter 2026-Q1",
        "Advantage versus no battery (S0)",
        "Advantage versus self-consumption (S1)",
        "Manifest hash: mmmmmmmm -> mmmmmmmm",
        "Manifest version: 3 -> 3",
        "- load: h1 -> h1",
        "- price: h2 -> h2",
        "Runtime (s)",
    ):
        assert needle in text


def test_delta_is_to_minus_from_both_signs():
    higher = bf.compare_rows(_row("A", s3=900.0), _row("B", s3=950.0))
    assert _cell(higher, "Net energy cost including wear")[3] == "+50.0000"
    lower = bf.compare_rows(_row("A", s3=900.0), _row("B", s3=850.0))
    assert _cell(lower, "Net energy cost including wear")[3] == "-50.0000"


def test_wording_never_return_or_savings():
    text = bf.compare_rows(_row("A"), _row("B")).lower()
    assert "return" not in text
    assert "savings" not in text
    assert "lower is better" in text


def test_basis_labels_and_constants():
    assert bf.ASSUMED_FIELDS == (
        "wear_eur",
        "eur_per_year",
        "net_before_wear_eur_per_year",
        "net_eur_by_month",
        "net_eur_by_quarter",
    )
    assert bf.MEASURED_FIELDS == (
        "cycles",
        "dc_kwh_charged",
        "dc_kwh_discharged",
        "runtime_s",
    )
    text = bf.compare_rows(_row("A"), _row("B"))
    assert _cell(text, "Wear (EUR)")[4] == "assumed (wear tariff)"
    assert _cell(text, "Net energy cost including wear")[4] == "assumed (wear tariff)"
    assert _cell(text, "Net per quarter 2026-Q1")[4] == "assumed (wear tariff)"
    assert _cell(text, "Cycles")[4] == "measured"
    assert _cell(text, "DC kWh charged")[4] == "measured"
    assert _cell(text, "Runtime (s)")[4] == "measured"


def test_null_values_print_not_available():
    a, b = _row("A"), _row("B")
    b["dc_kwh_charged"] = None
    b["net_eur_by_month"] = None
    a["net_eur_by_month"] = None
    text = bf.compare_rows(a, b)
    assert _cell(text, "DC kWh charged")[2:4] == ["not available"] * 2
    assert _cell(text, "Net per month")[1:4] == ["not available"] * 3


def test_quarter_sums_and_null_month():
    a, b = _row("A"), _row("B")
    a["net_eur_by_month"]["S3"].update({"2026-01": 1.5, "2026-02": 2.0})
    b["net_eur_by_month"]["S3"]["2026-05"] = None
    text = bf.compare_rows(a, b)
    q1 = _cell(text, "Net per quarter 2026-Q1")
    assert q1[1] == "4.5000" and q1[2] == "3.0000"
    q2 = _cell(text, "Net per quarter 2026-Q2")
    assert q2[1] == "3.0000" and q2[2] == "not available"
    assert q2[3] == "not available"


def test_advantage_sign_and_basis():
    text = bf.compare_rows(_row("A", s3=900.0), _row("B", s3=1100.0))
    s0 = _cell(text, "Advantage versus no battery")
    s1 = _cell(text, "Advantage versus self-consumption")
    # cost(reference) - cost(strategy): positive when the strategy is cheaper
    assert s0[1] == "300.0000" and s0[2] == "100.0000"
    assert s1[1] == "100.0000" and s1[2] == "-100.0000"
    assert "cost(S1) - cost(S3)" in s1[0]
    # basis: eur_per_year (net cost including wear), not the before-wear field
    row = _row("A", s3=900.0)
    row["net_before_wear_eur_per_year"] = {"S0": 1, "S1": 1, "S3": 1}
    assert bf.advantage_eur_per_year(row, "S1", "S3") == 100.0


def test_advantage_not_available_without_s0_or_s1():
    a, b = _row("A"), _row("B")
    del a["eur_per_year"]["S0"]
    del b["eur_per_year"]["S1"]
    text = bf.compare_rows(a, b)
    assert _cell(text, "Advantage versus no battery")[1] == "not available"
    assert _cell(text, "Advantage versus self-consumption")[2] == "not available"


def test_strategy_default_and_explicit():
    a, b = _row("A"), _row("B")
    assert "Strategy: S3" in bf.compare_rows(a, b)
    text = bf.compare_rows(a, b, strategy="S1")
    assert "Strategy: S1" in text
    assert _cell(text, "Net energy cost including wear")[1] == "1000.0000"
    assert _cell(text, "Net per month")[1:4] == ["not available"] * 3


@pytest.mark.parametrize("field", ["eur_per_year", "cycles", "wear_eur"])
def test_missing_strategy_refused(field):
    a, b = _row("A"), _row("B")
    del b[field]["S3"]
    with pytest.raises(bf.BenchmarkError) as exc:
        bf.compare_rows(a, b)
    assert f"strategy S3 missing in {field} of row B" in str(exc.value)


def test_unknown_strategy_refused():
    with pytest.raises(bf.BenchmarkError, match="strategy S9 missing"):
        bf.compare_rows(_row("A"), _row("B"), strategy="S9")


def test_refuse_manifest_hash_and_allow():
    a, b = _row("A"), _row("B")
    b["manifest_hash"] = "n" * 8
    with pytest.raises(bf.BenchmarkError, match="manifest_hash"):
        bf.compare_rows(a, b)
    b["input_hashes"]["price"] = "h9"
    text = bf.compare_rows(a, b, allow_manifest_change=True)
    assert "MANIFEST CHANGED: mmmmmmmm -> nnnnnnnn" in text
    assert "Differing input roles: price" in text
    assert "MANIFEST CHANGED" not in bf.compare_rows(a, _row("C"))


def test_refuse_input_role():
    a, b = _row("A"), _row("B")
    b["input_hashes"]["price"] = "h9"
    with pytest.raises(bf.BenchmarkError, match="input_hashes differ for role price"):
        bf.compare_rows(a, b)
    # the flag does not lift an input difference under an equal manifest
    with pytest.raises(bf.BenchmarkError, match="input_hashes"):
        bf.compare_rows(a, b, allow_manifest_change=True)


def test_refuse_regime_even_with_flag():
    a, b = _row("A"), _row("B")
    b["regime"] = "other"
    b["manifest_hash"] = "n" * 8
    with pytest.raises(bf.BenchmarkError, match="regime"):
        bf.compare_rows(a, b)
    with pytest.raises(bf.BenchmarkError, match="regime"):
        bf.compare_rows(a, b, allow_manifest_change=True)


@pytest.mark.parametrize("field", ["regime", "input_hashes"])
def test_old_row_without_field_refused(field):
    a, b = _row("A"), _row("B")
    del b[field]
    with pytest.raises(bf.BenchmarkError, match=field):
        bf.compare_rows(a, b)


def test_cli_missing_version_and_output(tmp_path, capsys):
    path = _write(tmp_path, _row("A"), _row("B", s3=850.0))
    rc = bf.main(["compare", "--from", "A", "--to", "Z", "--history", str(path)])
    assert rc == 1
    assert "no history row for version Z" in capsys.readouterr().out
    out = tmp_path / "out.md"
    rc = bf.main(
        [
            "compare",
            "--from",
            "A",
            "--to",
            "B",
            "--history",
            str(path),
            "--output",
            str(out),
        ]
    )
    stdout = capsys.readouterr().out
    assert rc == 0
    assert out.read_text() == stdout
    assert "Strategy: S3" in stdout


def test_cli_latest_row_per_version_and_refusal_exit(tmp_path, capsys):
    newer = _row("A", s3=700.0)
    bad = copy.deepcopy(_row("B"))
    bad["regime"] = "other"
    path = _write(tmp_path, _row("A"), newer, bad)
    assert bf.load_version_row(path, "A")["eur_per_year"]["S3"] == 700.0
    rc = bf.main(["compare", "--from", "A", "--to", "B", "--history", str(path)])
    assert rc == 1
    assert "regime" in capsys.readouterr().out


def test_cli_strategy_option(tmp_path, capsys):
    path = _write(tmp_path, _row("A"), _row("B"))
    rc = bf.main(
        [
            "compare",
            "--from",
            "A",
            "--to",
            "B",
            "--strategy",
            "S1",
            "--history",
            str(path),
        ]
    )
    assert rc == 0
    assert "Strategy: S1" in capsys.readouterr().out
