"""Regression: load champion bias and MAE on a synthetic 14-day fixture.

Everything is generated from a seed (no data file, no household data). The
fixture has a base profile, an airco role active on some days only, a boiler
role with weekday/weekend means and one holiday on which the boiler is idle.
The issued load is the legacy baseline with the airco already removed
(``learned_base_subtract_airco`` on), so it still holds the boiler.

The new rule is the real ``learned.record_issued_champion``. The old rule is
``_old_champion`` below: a test-only copy of the former unconditional flat
subtraction of every flexible role (never imported by source). Both are scored
with the real ``score`` and ``ErrorTrend``.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_ROLES,
    CONF_LEARNED_BASE_SUBTRACT_AIRCO,
)
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    LEGACY_BASIS,
    ErrorTrend,
)
from custom_components.alpha_ems_manager.ems.forecast.score import score
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_history import role_quarter_means
from custom_components.alpha_ems_manager.ems_runtime import learned
from custom_components.alpha_ems_manager.storage import DayRecord

SEED = 5285
Q = 96
DAY0 = date(2026, 3, 30)  # a Monday
WARM = 14  # history days before the first scored day (typed means need 14)
LEGACY_DAYS = 5  # scored days tagged legacy (old rule), before the 14 eval days
EVAL_DAYS = 14
TOTAL = WARM + LEGACY_DAYS + EVAL_DAYS
HOLIDAY = date(2026, 4, 27)  # King's Day, a Monday inside the eval days
AIRCO_ON = {0, 2, 3, 6, 8, 9, 11, 13, 14, 16, 17, 20, 22, 23, 25, 28, 30}
ROLES = ("airco", "boiler")


def _r3(value: float) -> float:
    return round(value, 3)


def _build_fixture():
    """Per day: (base actual, boiler, airco, issued forecast of the baseline)."""
    rng = random.Random(SEED)
    days = []
    for i in range(TOTAL):
        day = DAY0 + timedelta(days=i)
        base, boiler, airco, issued = [], [], [], []
        weekend = day.weekday() >= 5
        for q in range(Q):
            hour = q / 4
            level = 0.12 + 0.08 * (6 <= hour < 9) + 0.10 * (17 <= hour < 22)
            b = _r3(level * (1.1 if weekend else 1.0))
            heat = 0.0
            if day == HOLIDAY:
                heat = 0.0
            elif weekend:
                heat = 0.9 if 8 <= hour < 10 else 0.0
            else:
                heat = 0.5 if 5 <= hour < 6.5 else 0.0
            ac = 0.3 if (i in AIRCO_ON and 11 <= hour < 18) else 0.0
            base.append(b)
            boiler.append(_r3(heat / 4 if heat else 0.0))
            airco.append(ac)
            # the issued baseline holds base + boiler (airco already removed)
            noise = 1.0 + rng.uniform(-0.04, 0.04)
            issued.append(_r3((b + boiler[-1]) * noise))
        days.append((day, base, boiler, airco, issued))
    return days


FIXTURE = _build_fixture()


def _record(i: int) -> DayRecord:
    day, base, boiler, airco, _ = FIXTURE[i]
    return DayRecord(
        day=day,
        tz_key="UTC",
        interval_count=Q,
        measured=[_r3(b + r + a) for b, r, a in zip(base, boiler, airco, strict=True)],
        role_kwh={"boiler": list(boiler), "airco": list(airco)},
    )


HISTORY = [_record(i) for i in range(TOTAL)]


def _starts(i: int) -> list[datetime]:
    midnight = datetime.combine(FIXTURE[i][0], datetime.min.time(), tzinfo=UTC)
    return [midnight + timedelta(minutes=15 * q) for q in range(Q)]


def _coord():
    return SimpleNamespace(
        entry=SimpleNamespace(
            data={},
            options={
                CONF_DEVICE_ROLES: {
                    "sensor.synth_ac": "airco",
                    "sensor.synth_b": "boiler",
                },
                CONF_LEARNED_BASE_SUBTRACT_AIRCO: True,
            },
        ),
        ems_learned=LearnedState(),
        ems_store=SimpleNamespace(async_save=lambda s: None),
        _ems_issued_load={},
        _ems_issued_champion={},
        _ems_issued_challenger={},
    )


def _new_champion(i: int) -> list[float]:
    """The real recorder on day ``i`` with the history of the days before."""
    coord = _coord()
    issued = dict(zip(_starts(i), FIXTURE[i][4], strict=True))
    with patch.object(learned, "learned_days", return_value=HISTORY[:i]):
        learned.record_issued_champion(coord, issued, UTC)
    return [coord._ems_issued_champion[s] for s in _starts(i)]


def _old_champion(i: int) -> list[float]:
    """Test-only copy of the old rule: flat means of every flexible role,
    subtracted unconditionally (also the airco the baseline already removed)."""
    means = {role: role_quarter_means(HISTORY[:i], role) for role in ROLES}
    return [
        max(0.0, value - sum(means[role][q] for role in ROLES))
        for q, value in enumerate(FIXTURE[i][4])
    ]


def _score_day(i: int, series: list[float]):
    start = _starts(i)[0]
    forecast = ForecastSeries(
        issued_at=start - timedelta(hours=1),
        start=start,
        step_minutes=15,
        p10=tuple(series),
        p50=tuple(series),
        p90=tuple(series),
    )
    return score(forecast, FIXTURE[i][1])


def _trend(rule, first: int, last: int, basis: str | None, fid: str) -> ErrorTrend:
    trend = ErrorTrend()
    for i in range(first, last + 1):
        trend.record("load", fid, FIXTURE[i][0], _score_day(i, rule(i)), basis=basis)
    return trend


EVAL_FIRST = WARM + LEGACY_DAYS
EVAL_LAST = TOTAL - 1
TODAY = FIXTURE[EVAL_LAST][0]


@pytest.fixture(scope="module")
def new_trend() -> ErrorTrend:
    return _trend(
        _new_champion, EVAL_FIRST, EVAL_LAST, learned.CHAMPION_BASIS_TAG, "champion"
    )


@pytest.fixture(scope="module")
def old_trend() -> ErrorTrend:
    return _trend(_old_champion, EVAL_FIRST, EVAL_LAST, None, "old")


def _views(trend: ErrorTrend, fid: str):
    return trend.summary(TODAY)["quantities"]["load"][fid]


def test_fixture_is_generated_in_code_from_a_seed():
    assert len(FIXTURE) == TOTAL
    assert all(len(d[1]) == len(d[4]) == Q for d in FIXTURE)
    assert _build_fixture() == FIXTURE
    # idle and active airco days, a weekend boiler difference and a holiday
    assert any(i not in AIRCO_ON for i in range(EVAL_FIRST, TOTAL))
    assert any(i in AIRCO_ON for i in range(EVAL_FIRST, TOTAL))
    assert sum(FIXTURE[EVAL_FIRST + 1][2]) != sum(FIXTURE[EVAL_FIRST + 3][2])
    holiday = next(d for d in FIXTURE if d[0] == HOLIDAY)
    assert sum(holiday[2]) == 0.0


def test_new_rule_bias_is_within_ten_percent(new_trend):
    view = _views(new_trend, "champion")
    assert view["7d"]["days"] == 7
    assert view["30d"]["days"] == EVAL_DAYS
    assert abs(view["7d"]["bias_pct"]) <= 10.0
    assert abs(view["30d"]["bias_pct"]) <= 10.0


def test_new_rule_mae_is_lower_than_old_rule(new_trend, old_trend):
    new = _views(new_trend, "champion")
    old = _views(old_trend, "old")
    assert new["7d"]["mae"] < old["7d"]["mae"]
    assert new["30d"]["mae"] < old["30d"]["mae"]


def test_old_rule_breaks_the_bias_bound(old_trend):
    view = _views(old_trend, "old")
    assert abs(view["7d"]["bias_pct"]) > 10.0
    assert abs(view["30d"]["bias_pct"]) > 10.0


def test_mixed_basis_window_excludes_the_legacy_days():
    trend = ErrorTrend()
    for i in range(WARM, EVAL_FIRST):
        trend.record(
            "load",
            "champion",
            FIXTURE[i][0],
            _score_day(i, _old_champion(i)),
            basis=LEGACY_BASIS,
        )
    for i in range(EVAL_FIRST, TOTAL):
        trend.record(
            "load",
            "champion",
            FIXTURE[i][0],
            _score_day(i, _new_champion(i)),
            basis=learned.CHAMPION_BASIS_TAG,
        )
    view = _views(trend, "champion")
    assert view["30d"]["days"] == EVAL_DAYS
    assert view["30d"]["days_excluded_other_basis"] == LEGACY_DAYS
    assert view["7d"]["days_excluded_other_basis"] == 0
    # the legacy days do not leak into the pooled bias
    assert view["30d"]["bias_pct"] == pytest.approx(
        _views(
            _trend(_new_champion, EVAL_FIRST, EVAL_LAST, "x", "champion"), "champion"
        )["30d"]["bias_pct"]
    )
