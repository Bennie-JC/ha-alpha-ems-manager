import json
import shutil

import numpy as np
import pandas as pd
import pytest

from twin.calibration import EXAMPLE_PATH, NONE_LABEL, apply_load, battery_params, load_calibration
from twin.run import main

IDX = pd.date_range("2025-01-01", "2025-04-01", freq="15min", tz="Europe/Amsterdam", inclusive="left")


def _write(tmp_path, **cfg):
    p = tmp_path / "cal.json"
    p.write_text(json.dumps(cfg))
    return p


def test_example_is_generic_and_labelled_none():
    cal = load_calibration(EXAMPLE_PATH)
    assert cal.label == NONE_LABEL and not cal.is_real
    assert len(cal.monthly_daily_kwh) == 12 and abs(sum(cal.block_share) - 1) < 1e-9


def test_real_file_is_labelled_with_its_sha256(tmp_path):
    import hashlib

    p = _write(tmp_path, monthly_mean_daily_load_kwh=[9.0] * 12)
    cal = load_calibration(p)
    assert cal.label == hashlib.sha256(p.read_bytes()).hexdigest() and cal.is_real


def test_validation(tmp_path):
    with pytest.raises(ValueError, match="12 positive"):
        load_calibration(_write(tmp_path, monthly_mean_daily_load_kwh=[9.0] * 11))
    with pytest.raises(ValueError, match="summing to 1"):
        load_calibration(_write(tmp_path, block_load_share=[0.2] * 6))
    with pytest.raises(ValueError, match="unknown calibration keys"):
        load_calibration(_write(tmp_path, address="x"))
    with pytest.raises(ValueError, match="battery fields"):
        load_calibration(_write(tmp_path, battery={"nope": 1}))


def test_apply_load_hits_monthly_and_block_targets_and_adds_ev(tmp_path):
    base = np.random.default_rng(0).uniform(0.2, 1.0, len(IDX))
    share = [0.1, 0.1, 0.2, 0.2, 0.3, 0.1]
    monthly = [6.0, 12.0, 9.0] + [9.0] * 9
    cal = load_calibration(_write(tmp_path, monthly_mean_daily_load_kwh=monthly, block_load_share=share))
    out = apply_load(IDX, base, cal)
    local = IDX.tz_localize(None)
    for m, target in ((1, 6.0), (2, 12.0), (3, 9.0)):
        sel = local.month == m
        assert out[sel].sum() * 0.25 / (sel.sum() / 96) == pytest.approx(target, rel=1e-6)
    blocks = np.array([out[local.hour // 4 == b].sum() for b in range(6)]) / out.sum()
    np.testing.assert_allclose(blocks, share, atol=0.02)  # monthly rescale shifts shares slightly
    ev = load_calibration(_write(tmp_path, ev={"kwh_per_event": 20.0, "events_per_month": [3] * 12}))
    with_ev = apply_load(IDX, base, ev)
    assert (with_ev - base).sum() * 0.25 == pytest.approx(3 * 3 * 20.0)  # 3 months x 3 events
    assert apply_load(IDX, base, None) is base


def test_battery_override_and_infinite_band_edge(tmp_path):
    cal = load_calibration(_write(tmp_path, battery={"capacity_kwh": 12.0, "charge_eff_bands": [[1.0, 0.9], [None, 0.95]]}))
    b = battery_params(cal)
    assert b.capacity_kwh == 12.0 and b.charge_eff_bands[-1] == (float("inf"), 0.95)
    assert battery_params(None).capacity_kwh == 10.0


def test_cli_records_calibration_and_refuses_real_calibration_inside_repo(tmp_path):
    args = ["--data", "synthetic", "--year", "2025", "--strategies", "no_battery,self_consumption"]
    main(args + ["--out", str(tmp_path / "plain")])
    assert json.loads((tmp_path / "plain" / "summary.json").read_text())["calibration"] == "none/example"
    ex = tmp_path / "example.json"
    shutil.copy(EXAMPLE_PATH, ex)
    main(args + ["--calibration", str(ex), "--out", str(tmp_path / "ex")])
    assert json.loads((tmp_path / "ex" / "summary.json").read_text())["calibration"] == "none/example"
    real = _write(tmp_path, monthly_mean_daily_load_kwh=[9.0] * 12)
    main(args + ["--calibration", str(real), "--out", str(tmp_path / "real")])
    label = json.loads((tmp_path / "real" / "summary.json").read_text())["calibration"]
    assert label == load_calibration(real).label != NONE_LABEL
    with pytest.raises(SystemExit, match="privacy"):
        main(args + ["--calibration", str(real), "--out", "results/should-not-exist"])
