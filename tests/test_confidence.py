"""Learning confidence.

These tests assert *principles* rather than exact percentages: that the score is
bounded, that it grows with history, and that each quality component can pull it
down independently. Pinning the precise output of the formula would make future
tuning impossible, which is the opposite of useful.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.confidence import compute_confidence
from custom_components.alpha_ems_manager.const import SLOTS_PER_DAY

from .synthetic import flat_day, history

REFERENCE = date(2026, 8, 17)

#: Day counts used to assert monotonic growth.
GROWTH_LADDER = (0, 2, 7, 30, 90, 180, 365)


def score(records, reference=REFERENCE, balance=None) -> float:
    """Return just the percentage, for readability."""
    return compute_confidence(records, reference, balance).percent


def perfect(days: int) -> list:
    """Return ``days`` of complete, perfectly consistent history."""
    return history(REFERENCE, days, 10.0)


# -- bounds ------------------------------------------------------------------


@pytest.mark.parametrize("days", GROWTH_LADDER)
def test_the_score_is_always_within_zero_and_one_hundred(days: int) -> None:
    """The published percentage is clamped, whatever the inputs."""
    assert 0.0 <= score(perfect(days)) <= 100.0


def test_no_history_scores_zero() -> None:
    """A brand-new installation claims nothing."""
    assert score([]) == pytest.approx(0.0)


def test_a_single_day_is_still_very_low() -> None:
    """One day of data is not a model."""
    assert score(perfect(1)) < 10.0


# -- growth ------------------------------------------------------------------


def test_confidence_grows_monotonically_with_history() -> None:
    """More good days never lowers the score."""
    scores = [score(perfect(days)) for days in GROWTH_LADDER]
    assert scores == sorted(scores)
    # And it genuinely moves, rather than being flat.
    assert scores[-1] > scores[0] + 50


@pytest.mark.parametrize(
    ("fewer", "more"), [(0, 2), (2, 7), (7, 30), (30, 90), (90, 180)]
)
def test_each_step_up_the_ladder_raises_confidence(fewer: int, more: int) -> None:
    """Every documented milestone is strictly better than the one before."""
    assert score(perfect(more)) > score(perfect(fewer))


def test_the_documented_milestones_land_in_sensible_bands() -> None:
    """Qualitative behaviour matches what the README promises.

    Wide bands on purpose: they encode "very low / usable / good / strong"
    rather than the exact output of the current formula.
    """
    assert score(perfect(2)) < 15.0  # very low
    assert 10.0 < score(perfect(7)) < 40.0  # an initial usable model
    assert 40.0 < score(perfect(30)) < 80.0  # moderate to good
    assert score(perfect(90)) > 80.0  # strong
    assert score(perfect(365)) > 90.0  # mature


# -- quality components ------------------------------------------------------


def test_poor_quarter_coverage_lowers_confidence() -> None:
    """Ninety days of gappy data must not look like ninety days of good data.

    This is the case the formula exists to prevent: a high day count alone
    cannot buy a high score.
    """
    good = perfect(90)
    gappy = history(REFERENCE, 90, 10.0, accepted_intervals=int(SLOTS_PER_DAY * 0.82))

    assert score(gappy) < score(good)


def test_high_variance_lowers_confidence() -> None:
    """An erratic household is genuinely harder to forecast."""
    steady = perfect(60)
    erratic = [
        flat_day(REFERENCE - timedelta(days=offset), 2.0 if offset % 2 else 20.0)
        for offset in range(1, 61)
    ]

    assert score(erratic) < score(steady)


def test_stale_data_lowers_confidence() -> None:
    """A model that stopped receiving data loses confidence over time."""
    current = perfect(60)
    stale = [
        flat_day(REFERENCE - timedelta(days=offset), 10.0) for offset in range(30, 90)
    ]

    assert score(stale) < score(current)


def test_good_energy_balance_helps_and_bad_balance_hurts() -> None:
    """The optional balance check moves the score in the expected direction."""
    records = perfect(60)
    healthy = score(records, balance=1.0)
    unhealthy = score(records, balance=0.1)

    assert unhealthy < healthy


def test_a_missing_balance_signal_is_not_a_penalty() -> None:
    """Users without a full sensor set are not permanently marked down.

    With no balance samples the component is dropped and the remaining weights
    renormalise, so the score sits between the good and bad balance cases rather
    than being dragged toward zero.
    """
    records = perfect(60)
    absent = score(records, balance=None)

    assert score(records, balance=0.1) < absent
    assert absent <= score(records, balance=1.0)


def test_incomplete_days_do_not_count_toward_learned_days() -> None:
    """A day that never gathered enough quarters is not a learned day."""
    thin = history(REFERENCE, 30, 10.0, accepted_intervals=20)
    breakdown = compute_confidence(thin, REFERENCE)

    assert breakdown.learned_days == 0
    assert breakdown.percent == pytest.approx(0.0)


# -- breakdown ---------------------------------------------------------------


def test_the_breakdown_explains_the_score() -> None:
    """Every component is reported so diagnostics can show the derivation."""
    breakdown = compute_confidence(perfect(45), REFERENCE, balance_score=0.9)

    assert breakdown.learned_days == 45
    assert 0.0 <= breakdown.maturity <= 1.0
    assert 0.0 <= breakdown.quality <= 1.0
    assert breakdown.coverage == pytest.approx(1.0)
    assert breakdown.balance == pytest.approx(0.9)
    assert breakdown.percent == pytest.approx(
        100.0 * breakdown.maturity * breakdown.quality
    )


def test_the_breakdown_serialises_for_diagnostics() -> None:
    """``as_dict`` produces plain JSON-safe values."""
    payload = compute_confidence(perfect(10), REFERENCE).as_dict()

    assert set(payload) == {
        "percent",
        "basis",
        "learned_days",
        "maturity",
        "coverage",
        "recency",
        "stability",
        "balance",
        "quality",
        "measured_coverage",
    }
    for key, value in payload.items():
        if key == "basis":
            continue
        assert value is None or isinstance(value, (int, float))


def test_diagnostics_basis_names_maturity_and_percent_is_unchanged() -> None:
    """AC-2/AC-3: the label is added; ``percent`` is still maturity x quality."""
    breakdown = compute_confidence(perfect(10), REFERENCE)
    payload = breakdown.as_dict()

    assert "learning maturity" in payload["basis"]
    assert payload["percent"] == round(breakdown.percent, 1)
    assert breakdown.percent == pytest.approx(
        100.0 * breakdown.maturity * breakdown.quality
    )


class _FakeTrend:
    def __init__(self, windows):
        self._windows = windows

    def summary(self, _now):
        return {"quantities": {"load": {"f": self._windows}}, "active": {"load": "f"}}


def test_reliability_sensor_labels_its_basis_and_keeps_its_value() -> None:
    """AC-1/AC-3: state = 100 - |bias_pct| of the named window; basis shown."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor

    n = sensor.FORECAST_RELIABILITY_MIN_SAMPLES
    windows = {"7d": {"n": 1, "bias_pct": 5.0}, "30d": {"n": n, "bias_pct": -50.46}}
    coord = SimpleNamespace(forecast_error_trend=_FakeTrend(windows))

    attrs = sensor._forecast_reliability_attributes(coord)

    assert attrs["window"] == "30d"
    assert attrs["bias_pct"] == -50.46
    assert attrs["basis"] == "100 - |load forecast bias %|"
    assert sensor._forecast_reliability(coord) == round(
        100.0 - abs(attrs["bias_pct"]), 1
    )
    assert sensor._forecast_reliability(coord) == 49.5


def _scored_trend(days: list[date], bias_pct: float):
    """A real ErrorTrend with one full scored day (96 quarters) per given day."""
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    trend = ErrorTrend()
    trend.set_active("load", "f")
    for day in days:
        _record_day(trend, day, bias_pct)
    return trend


def _record_day(trend, day: date, bias_pct: float) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore

    score = ForecastScore(
        mae_kwh=0.1,
        bias_pct=bias_pct,
        pinball_p10=0.0,
        pinball_p50=0.0,
        pinball_p90=0.0,
        coverage_p10_p90=0.8,
        n=96,
        actual_kwh=10.0,
    )
    assert trend.record("load", "f", day, score)


def _at(monkeypatch, moment: datetime) -> None:
    from custom_components.alpha_ems_manager import sensor

    monkeypatch.setattr(sensor.dt_util, "now", lambda: moment)


def test_reliability_changes_only_when_a_day_closes(monkeypatch) -> None:
    """AC-1: stable through the day (intraday time passes), moves on day close."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor

    today = date(2026, 12, 20)
    trend = _scored_trend([today - timedelta(days=1)], 40.0)
    coord = SimpleNamespace(forecast_error_trend=trend)

    seen = set()
    for hour in (0, 6, 12, 23):
        _at(monkeypatch, datetime(2026, 12, 20, hour, 15))
        seen.add(sensor._forecast_reliability(coord))
    assert seen == {60.0}

    # The day closes: its score is recorded and the figure moves.
    _record_day(trend, today, 10.0)
    _at(monkeypatch, datetime(2026, 12, 20, 23, 45))
    assert sensor._forecast_reliability(coord) == 75.0
    assert sensor._forecast_reliability_attributes(coord)["samples_7d"] == 192


def test_reliability_after_restart_equals_the_persisted_trend_value(
    monkeypatch,
) -> None:
    """AC-2: the trend is persisted, so a restart restores the same value."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    today = date(2026, 12, 20)
    trend = _scored_trend([today - timedelta(days=1)], 40.0)
    _at(monkeypatch, datetime(2026, 12, 20, 9, 0))
    before = sensor._forecast_reliability(SimpleNamespace(forecast_error_trend=trend))

    restored = ErrorTrend.from_dict(trend.to_dict())
    after_coord = SimpleNamespace(forecast_error_trend=restored)

    assert before == 60.0
    assert sensor._forecast_reliability(after_coord) == before
    assert sensor._forecast_reliability_attributes(after_coord)["window"] == "7d"


def test_reliability_after_a_restart_with_no_stored_trend_is_unknown(
    monkeypatch,
) -> None:
    """AC-2: an empty or corrupt stored trend gives unknown with the basis kept."""
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import sensor
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        ErrorTrend,
    )

    _at(monkeypatch, datetime(2026, 12, 20, 9, 0))
    coord = SimpleNamespace(forecast_error_trend=ErrorTrend.from_dict(None))

    assert sensor._forecast_reliability(coord) is None
    assert sensor._forecast_reliability_attributes(coord)["basis"] == (
        "100 - |load forecast bias %|"
    )
