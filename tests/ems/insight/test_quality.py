"""Forecast quality metrics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.insight import quality
from custom_components.alpha_ems_manager.ems.insight.quality import (
    bias,
    coverage,
    mae_by_lead,
    quality_report,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
Q = timedelta(minutes=15)


def mk(n, p10, p50, p90, issued=T0, start=T0):
    return ForecastSeries(issued, start, 15, (p10,) * n, (p50,) * n, (p90,) * n)


def acts(values, start=T0):
    return [(start + i * Q, v) for i, v in enumerate(values)]


def test_coverage_exact_800_of_1000():
    s = [mk(1000, 1.0, 2.0, 3.0)]
    a = acts([2.0] * 800 + [9.0] * 200)
    assert coverage(s, a) == 0.8


@pytest.mark.parametrize("edge", [1.0, 3.0])
def test_coverage_edges_inclusive(edge):
    s = [mk(100, 1.0, 2.0, 3.0)]
    assert coverage(s, acts([edge] * 100)) == 1.0


def test_bias_constant_minus_12_percent():
    s = [mk(100, 0.0, 0.88, 2.0)]
    assert bias(s, acts([1.0] * 100)) == pytest.approx(-0.12, abs=1e-9)


def test_bias_zero_actuals_is_none():
    assert bias([mk(100, 0.0, 1.0, 2.0)], acts([0.0] * 100)) is None


def test_start_before_issued_raises():
    s = mk(100, 0, 1, 2, issued=T0 + Q, start=T0)
    with pytest.raises(ValueError, match="not causal"):
        coverage([s], acts([1.0] * 100))
    with pytest.raises(ValueError, match="not causal"):
        mae_by_lead([s], acts([1.0] * 100))


def test_start_equal_issued_scores_all_matching():
    s = mk(100, 0, 1, 2)
    a = acts([1.0] * 60)
    assert quality_report([s], a, min_n=10).n == 60


def test_too_few_pairs():
    r = quality_report([mk(50, 0, 1, 2)], acts([1.0] * 50))
    assert (r.coverage, r.bias, r.n, r.calibrated) == (None, None, 50, False)


def test_mae_increases_with_lead():
    # 4 hours = 16 quarters; error = 0.1 * (lead_hours + 1); 30 issues per bucket.
    series, actual = [], []
    for k in range(30):
        issued = T0 + k * timedelta(hours=4)
        series.append(
            ForecastSeries(
                issued,
                issued,
                15,
                (0.0,) * 16,
                tuple(1.0 + 0.1 * (i // 4 + 1) for i in range(16)),
                (9.0,) * 16,
            )
        )
        actual += [(issued + i * Q, 1.0) for i in range(16)]
    m = mae_by_lead(series, sorted(actual))
    vals = [m[h] for h in range(4)]
    assert all(v is not None for v in vals)
    assert vals == sorted(vals) and len(set(vals)) == 4


def test_report_by_lead_uses_own_min_n():
    # 24 issues give 96 pairs at lead 0; lead 1 gets 5 * 4 + 3 = 23 pairs.
    series, actual = [], []
    for k in range(24):
        issued = T0 + k * timedelta(hours=2)
        n = 8 if k < 5 else 7 if k == 5 else 4
        series.append(mk(n, 0.0, 1.0, 2.0, issued, issued))
        actual += [(issued + i * Q, 1.0) for i in range(n)]
    r = quality_report(series, sorted(actual), min_n=500)
    assert r.coverage is None and not r.calibrated
    assert r.by_lead[0] == 0.0
    assert r.by_lead[1] is None  # 23 pairs


def test_calibrated():
    s = [mk(100, 1.0, 2.0, 3.0)]
    r = quality_report(s, acts([2.0] * 80 + [9.0] * 20))
    assert r.coverage == 0.8 and r.calibrated


def test_no_homeassistant_import():
    src = Path(quality.__file__).read_text()
    assert "homeassistant" not in src


def _pairs(lead: int, n: int, error: float = 2.0):
    return [(lead, 10.0 + error, 10.0)] * n


def test_temperature_mae_by_lead_buckets() -> None:
    from custom_components.alpha_ems_manager.ems.insight.quality import (
        temperature_mae_by_lead,
    )

    out = temperature_mae_by_lead(_pairs(1, 24, 2.0) + _pairs(4, 23, 5.0))
    assert out == {"3h": 2.0, "6h": None}


def test_temperature_mae_skips_incomplete_pairs() -> None:
    from custom_components.alpha_ems_manager.ems.insight.quality import (
        temperature_mae_by_lead,
    )

    junk = [(1, None, 10.0), (1, 12.0, None), (1, float("nan"), 1.0), (-1, 1.0, 1.0)]
    out = temperature_mae_by_lead(_pairs(1, 24, 1.0) + junk)
    assert out == {"3h": 1.0}
    assert temperature_mae_by_lead(junk) == {}


def test_load_r2() -> None:
    from custom_components.alpha_ems_manager.ems.insight.quality import load_r2

    assert load_r2([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == 1.0
    assert load_r2([1.0, 2.0, 3.0], [2.0, 2.0, 2.0]) == 0.0
    assert load_r2([1.0], [1.0]) is None
    assert load_r2([2.0, 2.0], [2.0, 2.0]) is None
