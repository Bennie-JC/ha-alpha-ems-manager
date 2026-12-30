"""Tests for scripts/benchmark_forecast.py (synthetic numbers only)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bfc = _load("benchmark_forecast")
bf = bfc.bf

FUNCS = [
    bfc.load_error_by_bucket,
    bfc.pv_error_by_bucket,
    bfc.airco_error_by_bucket,
    bfc.ev_error_by_bucket,
    bfc.price_error_by_bucket,
]


def test_lead_bucket_edges():
    assert bfc.lead_bucket(0) == "h0_1"
    assert bfc.lead_bucket(3) == "h0_1"
    assert bfc.lead_bucket(4) == "h1_6"
    assert bfc.lead_bucket(23) == "h1_6"
    assert bfc.lead_bucket(24) == "h6_24"
    assert bfc.lead_bucket(95) == "h6_24"
    assert bfc.lead_bucket(96) == "h24_plus"
    assert bfc.lead_bucket(-1) is None
    assert bfc.lead_bucket(float("nan")) is None


@pytest.mark.parametrize("fn", FUNCS)
def test_mae_and_bias_per_bucket(fn):
    f = [2.0, 4.0, 1.0, 5.0, 10.0]
    a = [1.0, 6.0, 1.0, 2.0, 7.0]
    lead = [0, 2, 8, 30, 100]
    res = fn(f, a, lead)
    assert res["h0_1"] == {"mae": 1.5, "bias": -0.5, "n": 2}
    assert res["h1_6"] == {"mae": 0.0, "bias": 0.0, "n": 1}
    assert res["h6_24"] == {"mae": 3.0, "bias": 3.0, "n": 1}
    assert res["h24_plus"] == {"mae": 3.0, "bias": 3.0, "n": 1}


@pytest.mark.parametrize("fn", FUNCS)
def test_empty_and_short_input_is_none_not_zero(fn):
    for res in (fn([], [], []), fn([1.0], [1.0], [0])):
        assert set(res) == set(bf.LEAD_BUCKETS)
    res = fn([], [], [])
    assert all(v == {"mae": None, "bias": None, "n": 0} for v in res.values())
    short = fn([1.0], [1.0], [0])
    assert short["h0_1"]["mae"] == 0.0  # real zero error is a number
    assert short["h1_6"]["mae"] is None


def test_bad_pairs_skipped_and_length_mismatch_is_none():
    res = bfc.mae_bias_by_bucket(
        [None, float("nan"), 1.0, 2.0], [1.0, 1.0, None, 1.0], [0, 0, 0, -1]
    )
    assert res["h0_1"]["n"] == 0 and res["h0_1"]["mae"] is None
    res = bfc.mae_bias_by_bucket([1.0, 2.0], [1.0], [0, 0])
    assert all(v["mae"] is None for v in res.values())


def test_block_keys_flat_and_none_for_missing():
    block = bfc.forecast_mae_by_horizon_block({"pv": ([3.0], [1.0], [30])})
    assert len(block) == len(bf.FORECAST_KINDS) * len(bf.LEAD_BUCKETS)
    pat = re.compile(
        f"^(?:{'|'.join(bf.FORECAST_KINDS)})_(?:{'|'.join(bf.LEAD_BUCKETS)})_mae$"
    )
    assert all(pat.match(k) for k in block)
    assert block["pv_h6_24_mae"] == 2.0
    assert block["pv_h0_1_mae"] is None
    assert block["load_h0_1_mae"] is None
    assert bfc.forecast_mae_by_horizon_block(None)["ev_h24_plus_mae"] is None
    with pytest.raises(ValueError, match="unknown forecast"):
        bfc.forecast_mae_by_horizon_block({"wind": ([], [], [])})


def test_row_with_block_passes_validate_row(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"manifest_version": "t-v1", "inputs": []}')
    block = bfc.forecast_mae_by_horizon_block(
        {k: ([1.0, 2.0], [0.5, 2.5], [0, 40]) for k in bf.FORECAST_KINDS}
    )
    row = bf.build_row(
        version="beta.1",
        commit="c" * 40,
        manifest_path=manifest,
        eur_per_year={"s1": 1.5},
        cycles=10.0,
        wear_eur=2.0,
        runtime_s=3.0,
        forecast_mae_by_horizon=block,
    )
    bf.validate_row(row)
    assert row["forecast_mae_by_horizon"] == block
    row["forecast_mae_by_horizon"] = {**block, "pv_h9_mae": 1.0}
    with pytest.raises(ValueError, match="figure name"):
        bf.validate_row(row)
