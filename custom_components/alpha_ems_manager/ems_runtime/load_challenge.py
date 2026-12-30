"""Daily load-forecast scorer feeding the challenger gate (pure, no I/O).

One completed day of quarter values (actual, champion forecast, challenger
forecast) becomes a ``challenger.DailyInput`` and moves the gate. The
forecasts must be the ones issued before each quarter's actual was known;
nothing here recomputes them. The module itself has no Home Assistant import
(importing it still runs the package __init__, which does). The accumulator
is JSON-safe so it can live in ``LearnedState.extra["load_score_day"]`` later.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from ..ems.forecast import challenger
from ..ems.forecast.error_trend import (
    LOAD_CHALLENGER_ID,
    LOAD_CHAMPION_ID,
    LOAD_CHAMPION_IMMATURE_ID,
    LOAD_CHAMPION_MATURE_ID,
    ErrorTrend,
)
from ..ems.forecast.score import ForecastScore, score
from ..ems.forecast.state import LearnedState
from ..ems.forecast.types import ForecastSeries

_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


@dataclass
class LoadScoreDay:
    """Quarter values of one day, in kWh per quarter, in time order."""

    day: date
    actual: list[float] = field(default_factory=list)
    champion: list[float] = field(default_factory=list)
    challenger: list[float] = field(default_factory=list)
    # Trend-only day under flexible loads: the challenger column holds NaN for
    # quarters without a challenger. Unmarked days never yield challenger samples.
    split: bool = False
    # Parallel to ``actual``: whether the learner bucket was mature when the
    # quarter was scored. Empty for a day stored before the split existed.
    mature: list[bool] = field(default_factory=list)

    def add(
        self,
        actual_kwh: float,
        champion_kwh: float,
        challenger_kwh: float,
        mature: bool | None = None,
    ) -> None:
        """Append one quarter; use NaN for a value that is not known."""
        if mature is not None:
            self.mature.append(bool(mature))
        self.actual.append(float(actual_kwh))
        self.champion.append(float(champion_kwh))
        self.challenger.append(float(challenger_kwh))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "day": self.day.isoformat(),
            "actual": list(self.actual),
            "champion": list(self.champion),
            "challenger": list(self.challenger),
        }
        if self.split:
            out["split"] = True
        if self.mature:
            out["mature"] = list(self.mature)
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> LoadScoreDay:
        return cls(
            day=date.fromisoformat(raw["day"]),
            actual=[_num(v) for v in raw["actual"]],
            champion=[_num(v) for v in raw["champion"]],
            challenger=[_num(v) for v in raw["challenger"]],
            split=raw.get("split") is True,
            mature=[v is True for v in raw.get("mature") or []],
        )

    def scores_split(self) -> tuple[ForecastScore | None, ForecastScore | None]:
        """Champion and challenger score, each on its own finite quarters.

        The challenger side is None for a day without the ``split`` marker
        (its challenger column is a copy of the champion) and for ragged series.
        """
        if not len(self.actual) == len(self.champion) == len(self.challenger):
            return None, None
        return (
            _side_score(self.actual, self.champion),
            _side_score(self.actual, self.challenger) if self.split else None,
        )

    def scores(self) -> tuple[ForecastScore, ForecastScore] | None:
        """Champion and challenger score on the quarters valid for all series.

        None when the series are ragged or no quarter is valid.
        """
        if not len(self.actual) == len(self.champion) == len(self.challenger):
            return None
        rows = [
            r
            for r in zip(self.actual, self.champion, self.challenger, strict=True)
            if not any(math.isnan(v) for v in r)
        ]
        if not rows:
            return None
        actual = [r[0] for r in rows]
        champ, chall = (_series([r[i] for r in rows]) for i in (1, 2))
        return score(champ, actual), score(chall, actual)

    def to_daily_input(self) -> challenger.DailyInput | None:
        """Gate input of the day; None resets the gate streak.

        A missing day is not a better day, so ragged or empty series give None.
        """
        scored = self.scores()
        if scored is None:
            return None
        s_champ, s_chall = scored
        return challenger.DailyInput(
            day=self.day,
            champion_mae_kwh=s_champ.mae_kwh,
            challenger_mae_kwh=s_chall.mae_kwh,
            champion_n=s_champ.n,
            challenger_n=s_chall.n,
            champion_bias_pct=s_champ.bias_pct,
            challenger_bias_pct=s_chall.bias_pct,
            record=not self.split,
        )


def _num(value: Any) -> float:
    """Stored number to float; a JSON null (a serialised NaN) is NaN."""
    return math.nan if value is None else float(value)


def _side_score(actual: list[float], forecast: list[float]) -> ForecastScore | None:
    rows = [
        (a, f)
        for a, f in zip(actual, forecast, strict=True)
        if not (math.isnan(a) or math.isnan(f))
    ]
    if not rows:
        return None
    return score(_series([f for _, f in rows]), [a for a, _ in rows])


def _series(values: list[float]) -> ForecastSeries:
    """Point forecast as a degenerate series (only the P50 is scored for MAE)."""
    t = tuple(values)
    return ForecastSeries(_EPOCH, _EPOCH, 15, t, t, t)


def advance_gate(state: LearnedState, accumulator: LoadScoreDay) -> LearnedState:
    """New state with the gate advanced by the completed day.

    A day with fewer than ``MIN_SCORED_STEPS`` valid quarters (or ragged
    series) is not scored: the state is returned unchanged. The next scored
    day is then no longer contiguous with ``last_day``, so the gate itself
    resets the streak at that point.
    """
    day_input = accumulator.to_daily_input()
    if day_input is None or min(day_input.champion_n, day_input.challenger_n) < (
        challenger.MIN_SCORED_STEPS
    ):
        return state
    gate = challenger.update(challenger.read_gate(state), day_input, accumulator.day)
    return challenger.with_gate(state, gate)


def record_trend(
    trend: ErrorTrend, accumulator: LoadScoreDay, *, basis: str | None = None
) -> bool:
    """Record both forecasters' scores of the completed day in the error trend.

    Uses the same scores as the gate and the same minimum of valid quarters;
    returns whether anything was recorded.
    """
    scored = accumulator.scores()
    if scored is None or min(s.n for s in scored) < challenger.MIN_SCORED_STEPS:
        return False
    s_champ, s_chall = scored
    trend.record("load", LOAD_CHAMPION_ID, accumulator.day, s_champ, basis=basis)
    trend.record("load", LOAD_CHALLENGER_ID, accumulator.day, s_chall, basis=basis)
    record_maturity_trend(trend, accumulator, basis=basis)
    return True


def record_champion_trend(
    trend: ErrorTrend, accumulator: LoadScoreDay, *, basis: str | None = None
) -> bool:
    """Record only the champion's score of a day that had no challenger.

    Same minimum of valid quarters as ``record_trend``; the gate is not involved.
    """
    scored = accumulator.scores()
    if scored is None or scored[0].n < challenger.MIN_SCORED_STEPS:
        return False
    trend.record("load", LOAD_CHAMPION_ID, accumulator.day, scored[0], basis=basis)
    record_maturity_trend(trend, accumulator, basis=basis)
    return True


def record_trend_split(
    trend: ErrorTrend, accumulator: LoadScoreDay, *, basis: str | None = None
) -> bool:
    """Record each side of a trend-only day that has enough own quarters.

    The champion counts every quarter it was scored on, the challenger only
    its own; a side below ``MIN_SCORED_STEPS`` is not recorded. Returns whether
    anything was recorded.
    """
    s_champ, s_chall = accumulator.scores_split()
    recorded = False
    if s_champ is not None and s_champ.n >= challenger.MIN_SCORED_STEPS:
        trend.record("load", LOAD_CHAMPION_ID, accumulator.day, s_champ, basis=basis)
        recorded = True
    if s_chall is not None and s_chall.n >= challenger.MIN_SCORED_STEPS:
        trend.record("load", LOAD_CHALLENGER_ID, accumulator.day, s_chall, basis=basis)
        recorded = True
    record_maturity_trend(trend, accumulator, basis=basis)
    return recorded


def record_maturity_trend(
    trend: ErrorTrend, accumulator: LoadScoreDay, *, basis: str | None = None
) -> None:
    """Record the champion split by learner maturity (observation only).

    Mature quarters go under ``LOAD_CHAMPION_MATURE_ID`` (same minimum of valid
    quarters as the main record), immature ones under
    ``LOAD_CHAMPION_IMMATURE_ID`` without a minimum: their count is the number
    of skipped quarters. Nothing is recorded for a day without a mask of the
    same length as its series (stored before the split existed).
    """
    n = len(accumulator.actual)
    if not n or len(accumulator.mature) != n or len(accumulator.champion) != n:
        return
    for flag, forecaster_id, minimum in (
        (True, LOAD_CHAMPION_MATURE_ID, challenger.MIN_SCORED_STEPS),
        (False, LOAD_CHAMPION_IMMATURE_ID, 1),
    ):
        picked = [
            (a, c)
            for a, c, m in zip(
                accumulator.actual,
                accumulator.champion,
                accumulator.mature,
                strict=True,
            )
            if m is flag
        ]
        side = _side_score([a for a, _ in picked], [c for _, c in picked])
        if side is not None and side.n >= minimum:
            trend.record("load", forecaster_id, accumulator.day, side, basis=basis)
