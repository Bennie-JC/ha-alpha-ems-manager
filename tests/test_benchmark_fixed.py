"""Unit tests for scripts/benchmark_fixed.py (synthetic fixture only)."""

from __future__ import annotations

import hashlib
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

SECRET = "SECRET-CONTENT-123"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def fx(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.csv").write_text(SECRET + "a")
    (inputs / "b.csv").write_text(SECRET + "b")
    manifest = {
        "manifest_version": "t-v1",
        "harness": {"commit": "h" * 40},
        "inputs": [
            {"file_name": n, "sha256": _sha((SECRET + n[0]).encode())}
            for n in ("a.csv", "b.csv")
        ],
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    return mpath, inputs, manifest


def _row(mpath):
    return bf.build_row(
        version="beta.1",
        commit="c" * 40,
        manifest_path=mpath,
        eur_per_year={"s1": 1.5},
        cycles=10.0,
        wear_eur=2.0,
        runtime_s=3.0,
    )


def test_verify_ok(fx):
    mpath, inputs, _ = fx
    assert bf.verify_inputs(mpath, inputs) == []


def test_verify_changed_byte_names_file(fx):
    mpath, inputs, _ = fx
    (inputs / "b.csv").write_text(SECRET + "X")
    problems = bf.verify_inputs(mpath, inputs)
    assert len(problems) == 1 and problems[0].startswith("differs: b.csv")


def test_verify_missing(fx):
    mpath, inputs, _ = fx
    (inputs / "a.csv").unlink()
    assert bf.verify_inputs(mpath, inputs) == ["missing: a.csv"]


def test_verify_ambiguous(fx):
    mpath, inputs, _ = fx
    (inputs / "sub").mkdir()
    (inputs / "sub" / "a.csv").write_text(SECRET + "a")
    problems = bf.verify_inputs(mpath, inputs)
    assert len(problems) == 1
    assert problems[0].startswith("ambiguous: a.csv")
    assert "sub/a.csv" in problems[0]


def test_verify_only_in_subdirectory_passes(fx):
    mpath, inputs, _ = fx
    (inputs / "sub").mkdir()
    (inputs / "a.csv").rename(inputs / "sub" / "a.csv")
    assert bf.verify_inputs(mpath, inputs) == []


def test_duplicate_file_name_rejected_before_hashing(fx, monkeypatch):
    mpath, inputs, manifest = fx
    manifest["inputs"].append(dict(manifest["inputs"][0]))
    mpath.write_text(json.dumps(manifest))
    monkeypatch.setattr(
        bf, "file_sha256", lambda p: pytest.fail("hashed before rejection")
    )
    problems = bf.verify_inputs(mpath, inputs)
    assert problems == ["duplicate file_name in manifest: a.csv"]


def test_manifest_hash_key_order_and_value_change(fx, tmp_path):
    mpath, _, manifest = fx
    reordered = tmp_path / "m2.json"
    reordered.write_text(json.dumps(dict(reversed(list(manifest.items())))))
    assert bf.manifest_hash(mpath) == bf.manifest_hash(reordered)
    manifest["manifest_version"] = "t-v2"
    changed = tmp_path / "m3.json"
    changed.write_text(json.dumps(manifest))
    assert bf.manifest_hash(mpath) != bf.manifest_hash(changed)


def test_build_row_has_all_fields(fx):
    row = _row(fx[0])
    assert set(row) == set(bf.ROW_FIELDS)
    assert row["manifest_hash"] == bf.manifest_hash(fx[0])
    assert row["manifest_version"] == "t-v1"
    assert row["harness_commit"] == "h" * 40


def test_append_row_creates_and_appends(fx, tmp_path):
    mpath = fx[0]
    hist = tmp_path / "history.jsonl"
    first = _row(mpath)
    bf.append_row(first, hist, mpath)
    first_line = hist.read_text().splitlines(keepends=True)[0]
    second = dict(first, version="beta.2")
    bf.append_row(second, hist, mpath)
    lines = hist.read_text().splitlines(keepends=True)
    assert len(lines) == 2 and all(line.endswith("\n") for line in lines)
    assert lines[0] == first_line
    assert json.loads(lines[0]) == first
    assert json.loads(lines[1])["version"] == "beta.2"


def test_append_row_stale_hash_refused(fx, tmp_path):
    mpath = fx[0]
    hist = tmp_path / "history.jsonl"
    bf.append_row(_row(mpath), hist, mpath)
    before = hist.read_bytes()
    with pytest.raises(ValueError, match="manifest_hash"):
        bf.append_row(dict(_row(mpath), manifest_hash="0" * 64), hist, mpath)
    assert hist.read_bytes() == before


def test_append_row_stale_hash_creates_nothing(fx, tmp_path):
    hist = tmp_path / "history.jsonl"
    with pytest.raises(ValueError, match="manifest_hash"):
        bf.append_row(dict(_row(fx[0]), manifest_hash="0" * 64), hist, fx[0])
    assert not hist.exists()


def test_cli_verify_exit_codes_and_no_content(fx, capsys):
    mpath, inputs, _ = fx
    args = ["verify", "--manifest", str(mpath), "--inputs-dir", str(inputs)]
    assert bf.main(args) == 0
    (inputs / "b.csv").write_text(SECRET + "X")
    assert bf.main(args) == 1
    out = capsys.readouterr().out
    assert "b.csv" in out and SECRET not in out


def test_cli_manifest_hash_prints_hash(fx, capsys):
    assert bf.main(["manifest-hash", "--manifest", str(fx[0])]) == 0
    assert capsys.readouterr().out.strip() == bf.manifest_hash(fx[0])


def test_no_append_subcommand():
    parser = bf.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["append"])


def test_history_file_is_empty_and_default_path():
    assert (ROOT / bf.DEFAULT_HISTORY).read_bytes() == b""


# --- row schema, figure names and validate_row (#5213) ---------------------


def _full_row(mpath, **blocks):
    return bf.build_row(
        version="beta.1",
        commit="c" * 40,
        manifest_path=mpath,
        eur_per_year={"S3": 1.5, "S0": 3.0},
        cycles={"S3": 10.0, "S0": 0.0},
        wear_eur={"S3": 2.0, "S0": 0.0},
        runtime_s=3.0,
        dc_kwh_charged={"S3": 100.0, "S0": 0.0},
        dc_kwh_discharged={"S3": 90.0, "S0": 0.0},
        net_eur_by_month={"S3": {"2026-01": 1.0}, "S0": {"2026-01": 2.0}},
        **blocks,
    )


def test_build_row_records_schema_and_null_blocks(fx):
    row = _row(fx[0])
    assert row["row_schema"] == bf.ROW_SCHEMA
    for block in bf.BLOCK_KEYS:
        assert row[block] is None
    bf.validate_row(row)


def test_build_row_accepts_blocks(fx):
    row = _full_row(
        fx[0],
        missed_eur_by_cause={"forecast_error": 1.0},
        forecast_mae_by_horizon={"pv_h6_24_mae": 0.2},
        learning={"airco_effect_eur": 3.0, "airco_degradation": 0.1},
        levels={"realised_eur_per_year": 5.0},
    )
    bf.validate_row(row)
    assert row["levels"] == {"realised_eur_per_year": 5.0}


def test_old_row_validates_and_appends(fx, tmp_path):
    old = {k: v for k, v in _row(fx[0]).items() if k not in bf.BLOCK_KEYS}
    del old["row_schema"]
    bf.validate_row(old)
    bf.append_row(old, tmp_path / "h.jsonl", fx[0])
    assert json.loads((tmp_path / "h.jsonl").read_text()) == old


def test_current_row_with_nested_fields_validates(fx):
    bf.validate_row(_full_row(fx[0]))


def test_append_row_validates(fx, tmp_path):
    bad = dict(_row(fx[0]), levels=[1])
    hist = tmp_path / "h.jsonl"
    with pytest.raises(ValueError, match="levels"):
        bf.append_row(bad, hist, fx[0])
    assert not hist.exists()


def test_unknown_block_rejected(fx):
    with pytest.raises(ValueError, match="unknown fields"):
        bf.validate_row(dict(_row(fx[0]), household={"a": 1}))


@pytest.mark.parametrize(
    "value", [[1, 2], {"levels_x": {"a": 1}}, {"2026-01-01": [1]}], ids=str
)
def test_block_shape_rejected(fx, value):
    with pytest.raises(ValueError, match="learning"):
        bf.validate_row(dict(_row(fx[0]), learning=value))


def test_block_nested_dict_rejected(fx):
    with pytest.raises(ValueError, match="levels"):
        bf.validate_row(dict(_row(fx[0]), levels={"a": {"b": 1}}))


def test_block_per_day_dict_rejected(fx):
    day = {"2026-01-01": 1.0}
    with pytest.raises(ValueError, match="not a known figure"):
        bf.validate_row(dict(_row(fx[0]), missed_eur_by_cause=day))


def test_block_scalar_and_flat_dict_pass(fx):
    bf.validate_row(dict(_row(fx[0]), levels=1.5))
    bf.validate_row(dict(_row(fx[0]), levels={"simulated_eur_per_year": 1.0}))


@pytest.mark.parametrize(
    ("block", "key"),
    [
        ("forecast_mae_by_horizon", "load_h0_1_rmse"),
        ("forecast_mae_by_horizon", "wind_h0_1_mae"),
        ("missed_eur_by_cause", "Bad-Cause"),
        ("levels", "other"),
    ],
)
def test_unknown_key_in_block_rejected(fx, block, key):
    with pytest.raises(ValueError, match="not a known figure"):
        bf.validate_row(dict(_row(fx[0]), **{block: {key: 1.0}}))


def test_known_key_in_block_accepted(fx):
    row = dict(_row(fx[0]), forecast_mae_by_horizon={"pv_h6_24_mae": 0.1})
    bf.validate_row(row)


def test_nested_dict_in_strategy_figure_rejected(fx):
    row = dict(_row(fx[0]), cycles={"S3": {"2026-01-01": 1}})
    with pytest.raises(ValueError, match="cycles"):
        bf.validate_row(row)


def test_match_figure():
    assert (
        bf.match_figure("forecast_mae_by_horizon.pv_h6_24_mae")
        == "forecast_mae_by_horizon.<forecast>_<lead_bucket>_mae"
    )
    assert bf.match_figure("dc_kwh_charged") == "dc_kwh_charged"
    assert bf.match_figure("learning.ev_effect_eur") == "learning.<item>_effect_eur"
    assert bf.match_figure("nope") is None
    assert bf.match_figure("levels.x") is None


def test_figure_value(fx):
    row = _full_row(fx[0], levels={"realised_eur_per_year": 5.0})
    assert bf.figure_value(row, "levels.realised_eur_per_year") == 5.0
    assert bf.figure_value(row, "eur_per_year") == 1.5
    assert bf.figure_value(row, "dc_kwh_charged") == 100.0
    assert bf.figure_value(row, "runtime_s") == 3.0
    assert bf.figure_value(row, "missed_eur_by_cause.x") is None
    assert bf.figure_value(row, "unknown") is None


def test_build_row_marks_corrected_only_with_overlay_days(fx):
    plain = _row(fx[0])
    assert plain["corrected"] is None
    row = bf.build_row(
        version="beta.1",
        commit="c" * 40,
        manifest_path=fx[0],
        eur_per_year={"s1": 1.5},
        cycles=10.0,
        wear_eur=2.0,
        runtime_s=3.0,
        overlay_days=["2026-12-15"],
    )
    assert row["corrected"] is True
    bf.validate_row(row)
    assert {k: v for k, v in row.items() if k != "corrected"} == {
        k: v for k, v in plain.items() if k != "corrected"
    }


def test_read_overlay_days_lists_days_and_never_raises(tmp_path):
    good = tmp_path / "o.json"
    good.write_text(
        '{"entries": [{"day": "2026-12-16"}, {"day": "2026-12-15"}, 3]}',
        encoding="utf-8",
    )
    assert bf.read_overlay_days(good) == ["2026-12-15", "2026-12-16"]
    assert bf.read_overlay_days(None) == []
    assert bf.read_overlay_days(tmp_path / "none.json") == []
    good.write_text("{", encoding="utf-8")
    assert bf.read_overlay_days(good) == []
