"""PV forecaster with a per-array, per-bucket learned correction."""

from __future__ import annotations

import importlib
import subprocess
import sys
import textwrap
import types
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

FC_DIR = (
    Path(__file__).resolve().parents[2]
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "forecast"
)


def _load_pkg():
    # The integration's package __init__ needs homeassistant, so the pure forecast
    # directory is loaded as a stand-alone package.
    pkg = types.ModuleType("ems_fc_pv")
    pkg.__path__ = [str(FC_DIR)]
    sys.modules["ems_fc_pv"] = pkg
    return (
        importlib.import_module("ems_fc_pv.pv"),
        importlib.import_module("ems_fc_pv.types"),
    )


_pv, _types = _load_pkg()
ArrayCorrection = _pv.ArrayCorrection
PvForecaster = _pv.PvForecaster
ForecastSeries = _types.ForecastSeries

TZ = UTC
HOURS = {"morning": 8, "midday": 12, "afternoon": 17}


def _feed(corr, day, ratios, fc=1.0, array="east"):
    for bucket, hour in HOURS.items():
        ts = datetime(day.year, day.month, day.day, hour, tzinfo=TZ)
        corr.update(array, ts, fc * ratios[bucket], fc)
    corr.close_day(day)


def _ts(bucket, day=date(2026, 6, 1)):
    return datetime(day.year, day.month, day.day, HOURS[bucket], tzinfo=TZ)


def test_constant_ratio_converges():
    corr = ArrayCorrection()
    for d in range(10):
        _feed(corr, date(2026, 6, 1) + timedelta(days=d), dict.fromkeys(HOURS, 1.2))
    for b in HOURS:
        assert corr.factor("east", _ts(b)) == pytest.approx(1.2, rel=0.03)


def test_morning_only_bias():
    corr = ArrayCorrection()
    ratios = {"morning": 1.2, "midday": 1.0, "afternoon": 1.0}
    for d in range(10):
        _feed(corr, date(2026, 6, 1) + timedelta(days=d), ratios)
    assert corr.factor("east", _ts("morning")) > 1.1
    assert corr.factor("east", _ts("midday")) == pytest.approx(1.0, abs=0.01)
    assert corr.factor("east", _ts("afternoon")) == pytest.approx(1.0, abs=0.01)


def test_small_forecast_skipped():
    corr = ArrayCorrection()
    _feed(corr, date(2026, 6, 1), dict.fromkeys(HOURS, 3.0), fc=0.19)
    assert corr.factor("east", _ts("morning")) == 1.0


@pytest.mark.parametrize("ratio", [0.0, 10.0])
def test_factor_clamped(ratio):
    corr = ArrayCorrection(alpha=1.0)
    for d in range(5):
        _feed(corr, date(2026, 6, 1) + timedelta(days=d), dict.fromkeys(HOURS, ratio))
        for b in HOURS:
            assert 0.5 <= corr.factor("east", _ts(b)) <= 1.5
    assert corr.factor("east", _ts("morning")) == (0.5 if ratio == 0 else 1.5)


def _series(p10, p50, p90):
    return ForecastSeries(
        issued_at=datetime(2026, 6, 1, 0, tzinfo=TZ),
        start=datetime(2026, 6, 1, 8, tzinfo=TZ),
        step_minutes=15,
        p10=tuple(p10),
        p50=tuple(p50),
        p90=tuple(p90),
    )


def _arrays():
    return {
        "east": _series([0.1, 0.2, 0.0], [0.3, 0.5, 0.2], [0.6, 0.9, 0.5]),
        "west": _series([0.0, 0.1, 0.1], [0.2, 0.4, 0.3], [0.5, 0.8, 0.4]),
    }


@pytest.mark.parametrize("rho", [0.0, 0.5, 1.0])
def test_combine_ordering(rho):
    corr = ArrayCorrection()
    out = PvForecaster.combine(_arrays(), corr, rho=rho)
    for lo, mid, hi in zip(out.p10, out.p50, out.p90, strict=True):
        assert 0.0 <= lo <= mid <= hi


def test_combine_rho_one_sums_p10_and_scales():
    corr = ArrayCorrection(alpha=1.0)
    _feed(corr, date(2026, 5, 31), {"morning": 1.3, "midday": 1.0, "afternoon": 1.0})
    arrays = _arrays()
    out = PvForecaster.combine(arrays, corr, rho=1.0)
    for i in range(3):
        ts = arrays["east"].start + timedelta(minutes=15 * i)
        exp = arrays["east"].p10[i] * corr.factor("east", ts) + arrays["west"].p10[i]
        assert out.p10[i] == pytest.approx(exp, abs=1e-9)
        assert out.p50[i] == pytest.approx(
            arrays["east"].p50[i] * 1.3 + arrays["west"].p50[i]
        )


def test_combine_rejects_misaligned():
    arrays = _arrays()
    arrays["west"] = _series([0.0], [0.1], [0.2])
    with pytest.raises(ValueError, match="align"):
        PvForecaster.combine(arrays, ArrayCorrection())


def test_roundtrip_exact():
    corr = ArrayCorrection(alpha=0.25)
    for d in range(3):
        _feed(
            corr,
            date(2026, 6, 1) + timedelta(days=d),
            {"morning": 1.17, "midday": 0.9, "afternoon": 1.3},
        )
    corr.update("west", _ts("midday", date(2026, 6, 10)), 0.7, 0.9)  # pending
    data = corr.to_dict()
    again = ArrayCorrection.from_dict(data)
    assert again.to_dict() == data
    assert again.alpha == 0.25
    for b in HOURS:
        assert again.factor("east", _ts(b)) == corr.factor("east", _ts(b))
    again.close_day(date(2026, 6, 10))
    corr.close_day(date(2026, 6, 10))
    assert again.to_dict() == corr.to_dict()


def test_imports_without_homeassistant():
    code = textwrap.dedent(
        f"""
        import importlib, sys, types
        sys.modules["homeassistant"] = None
        pkg = types.ModuleType("fc")
        pkg.__path__ = [{str(FC_DIR)!r}]
        sys.modules["fc"] = pkg
        m = importlib.import_module("fc.pv")
        assert m.PvForecaster
        assert not [k for k in sys.modules if k.startswith("homeassistant.")]
        """
    )
    res = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize("rho", [0.0, 0.8, 1.0])
def test_single_array_scales_the_bands_and_rho_is_irrelevant(rho):
    corr = ArrayCorrection(alpha=1.0)
    ratios = {"morning": 1.25, "midday": 1.0, "afternoon": 1.0}
    _feed(corr, date(2026, 5, 31), ratios, array="total")
    series = _series([0.1, 0.2, 0.0], [0.3, 0.5, 0.2], [0.6, 0.9, 0.5])
    out = PvForecaster.combine({"total": series}, corr, rho=rho)
    # All three quarters start in the morning bucket.
    assert out.p10 == pytest.approx(tuple(v * 1.25 for v in series.p10))
    assert out.p50 == pytest.approx(tuple(v * 1.25 for v in series.p50))
    assert out.p90 == pytest.approx(tuple(v * 1.25 for v in series.p90))


def test_empty_correction_leaves_a_single_array_unchanged():
    series = _series([0.1, 0.2, 0.0], [0.3, 0.5, 0.2], [0.6, 0.9, 0.5])
    out = PvForecaster.combine({"total": series}, ArrayCorrection())
    assert (out.p10, out.p50, out.p90) == (series.p10, series.p50, series.p90)
    assert ArrayCorrection().to_dict()["factors"] == {}
