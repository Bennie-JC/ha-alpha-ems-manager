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

    def add(
        self, actual_kwh: float, champion_kwh: float, challenger_kwh: float
    ) -> None:
        """Append one quarter; use NaN for a value that is not known."""
        self.actual.append(float(actual_kwh))
        self.champion.append(float(champion_kwh))
        self.challenger.append(float(challenger_kwh))

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "actual": list(self.actual),
            "champion": list(self.champion),
            "challenger": list(self.challenger),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> LoadScoreDay:
        return cls(
            day=date.fromisoformat(raw["day"]),
            actual=[float(v) for v in raw["actual"]],
            champion=[float(v) for v in raw["champion"]],
            challenger=[float(v) for v in raw["challenger"]],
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
        )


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


def record_trend(trend: ErrorTrend, accumulator: LoadScoreDay) -> bool:
    """Record both forecasters' scores of the completed day in the error trend.

    Uses the same scores as the gate and the same minimum of valid quarters;
    returns whether anything was recorded.
    """
    scored = accumulator.scores()
    if scored is None or min(s.n for s in scored) < challenger.MIN_SCORED_STEPS:
        return False
    s_champ, s_chall = scored
    trend.record("load", LOAD_CHAMPION_ID, accumulator.day, s_champ)
    trend.record("load", LOAD_CHALLENGER_ID, accumulator.day, s_chall)
    return True


def record_champion_trend(trend: ErrorTrend, accumulator: LoadScoreDay) -> bool:
    """Record only the champion's score of a day that had no challenger.

    Same minimum of valid quarters as ``record_trend``; the gate is not involved.
    """
    scored = accumulator.scores()
    if scored is None or scored[0].n < challenger.MIN_SCORED_STEPS:
        return False
    trend.record("load", LOAD_CHAMPION_ID, accumulator.day, scored[0])
    return True
