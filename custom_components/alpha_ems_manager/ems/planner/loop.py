"""Realtime planner loop: when to replan and a never-raising solve step.

Pure and clock-injected: wall time (``now``) and the monotonic ``clock`` that
measures the solve are passed in. No Home Assistant imports.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from ..assets.airco import AircoLoad
from ..assets.boiler_buffer import BoilerBufferLoad
from ..assets.ev import EvCharger
from ..optimizer.model import Problem, SolveError, SolveTimeout
from ..optimizer.result import PlanResult
from ..optimizer.solver import highspy_available

_LOGGER = logging.getLogger(__name__)

# Reason of the plan-level marker when the plan was solved without the boiler.
BOILER_INFEASIBLE = "boiler_infeasible"
AIRCO_INFEASIBLE = "airco_infeasible"
EV_INFEASIBLE = "ev_infeasible"
# Last resort: the plan could only be solved without the grid import cap.
IMPORT_LIMIT_INFEASIBLE = "import_limit_infeasible"
IMPORT_LIMIT = "import_limit"

# Cumulative retry ladder after an infeasible LP: (device key, reason, load
# type). The last step (battery only) drops every remaining load as well.
_LADDER: tuple[tuple[str, str, type], ...] = (
    ("boiler", BOILER_INFEASIBLE, BoilerBufferLoad),
    ("airco", AIRCO_INFEASIBLE, AircoLoad),
    ("ev", EV_INFEASIBLE, EvCharger),
)

QUARTER = "quarter"
PRICE_SET = "price_set"
SOC_DEVIATION = "soc_deviation"
FORECAST = "forecast"
SEASON = "season"
EV_DEVIATION = "ev_deviation"
INITIAL = "initial"

# Event triggers (not the quarter boundary) fire at most once per this window.
DEBOUNCE_S = 60.0
SOC_DEVIATION_KWH = 0.5
# Safety net: measured solve time above this factor of the limit is a timeout.
TIMEOUT_FACTOR = 1.5
_QUARTER_S = 900

SolveFn = Callable[[Problem, float], PlanResult]


@dataclass(frozen=True)
class PlannerInputs:
    problem: Problem
    soc_kwh: float
    expected_soc_kwh: float | None
    price_set_id: str
    forecast_stamp: datetime
    # Shorter problem solved once when ``problem`` times out (extended horizon).
    fallback_problem: Problem | None = None


@dataclass(frozen=True)
class LastPlan:
    """What the previous replan attempt saw."""

    at: datetime
    price_set_id: str
    forecast_stamp: datetime


@dataclass(frozen=True)
class PlannerOutcome:
    """``status``: ok | timeout | infeasible | error | no_solver | idle.

    ``idle`` means no trigger fired and nothing was solved.
    """

    plan: PlanResult | None
    status: str
    solve_ms: float
    trigger: str | None
    # Exception type name for ``error``, else None.
    detail: str | None = None
    # True when the plan comes from the fallback problem after a timeout.
    horizon_fallback: bool = False
    # Idle only: seconds left of the debounce window when an event was held back.
    retry_after_s: float | None = None
    # True when the LP was infeasible with the boiler and this plan comes from
    # a retry without it; ``boiler_dropped_reason`` is then ``boiler_infeasible``.
    boiler_dropped: bool = False
    boiler_dropped_reason: str | None = None
    # Devices removed from the problem of the successful retry, cumulative in
    # ladder order (boiler, airco, ev). It lists what was removed, not a proven
    # cause: a later step may have been the one that fixed the plan.
    dropped_devices: tuple[str, ...] = ()
    dropped_reasons: dict[str, str] = field(default_factory=dict)


def _without_loads(problem: Problem, types: tuple[type, ...]) -> Problem | None:
    """Copy of ``problem`` without loads of ``types``, or None when none match."""
    kept = tuple(m for m in problem.loads if not isinstance(m, types))
    if len(kept) == len(problem.loads):
        return None
    return replace(problem, loads=kept)


def _present(problem: Problem) -> set[str]:
    return {
        k
        for k, _why, kind in _LADDER
        if any(isinstance(m, kind) for m in problem.loads)
    }


def _without_boiler(problem: Problem) -> Problem | None:
    """Copy of ``problem`` without the boiler load, or None when it has none."""
    return _without_loads(problem, (BoilerBufferLoad,))


def _quarter_index(t: datetime) -> int:
    midnight = t.replace(hour=0, minute=0, second=0, microsecond=0)
    day = (midnight - datetime(1970, 1, 1, tzinfo=midnight.tzinfo)).days
    return day * 96 + int((t - midnight) / timedelta(seconds=_QUARTER_S))


def should_replan(
    now: datetime, last: LastPlan | None, events: Iterable[str]
) -> str | None:
    """Return the trigger name that fires now, or None.

    A quarter boundary always fires; other events are debounced to one per
    ``DEBOUNCE_S`` after the previous replan attempt.
    """
    if last is None:
        return INITIAL
    if _quarter_index(now) != _quarter_index(last.at):
        return QUARTER
    events = tuple(events)
    if not events or (now - last.at).total_seconds() < DEBOUNCE_S:
        return None
    return events[0]


def debounce_remaining_s(
    now: datetime, last: LastPlan | None, events: Iterable[str]
) -> float | None:
    """Seconds until a debounced event may fire, or None when none is held back."""
    if last is None or _quarter_index(now) != _quarter_index(last.at):
        return None
    if not tuple(events):
        return None
    remaining = DEBOUNCE_S - (now - last.at).total_seconds()
    return remaining if remaining > 0 else None


def _detect_events(last: LastPlan | None, inputs: PlannerInputs) -> list[str]:
    if last is None:
        return []
    found = []
    if inputs.price_set_id != last.price_set_id:
        found.append(PRICE_SET)
    if (
        inputs.expected_soc_kwh is not None
        and abs(inputs.soc_kwh - inputs.expected_soc_kwh) > SOC_DEVIATION_KWH
    ):
        found.append(SOC_DEVIATION)
    if inputs.forecast_stamp > last.forecast_stamp:
        found.append(FORECAST)
    return found


class PlannerLoop:
    def __init__(
        self,
        solve_fn: SolveFn,
        time_limit_s: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        highspy_available: Callable[[], bool] = highspy_available,
    ) -> None:
        self._solve_fn = solve_fn
        self._time_limit_s = time_limit_s
        self._clock = clock
        self._highspy_available = highspy_available
        self._last: LastPlan | None = None

    def should_replan(
        self, now: datetime, last: LastPlan | None, events: Iterable[str]
    ) -> str | None:
        return should_replan(now, last, events)

    def _retry_without_devices(
        self, problem: Problem
    ) -> tuple[PlanResult | None, tuple[str, ...]]:
        """Solve cumulative variants without boiler, airco, EV, then battery only.

        When the problem has an import cap, a final variant also drops the cap.

        Stops at the first success; a variant that removes nothing new is
        skipped without a solve. Returns ``(None, ())`` when none succeeds.
        """
        current = problem
        removed: list[str] = []
        variants: list[tuple[str | None, Problem | None]] = []
        for key, _why, kind in _LADDER:
            current = _without_loads(current, (kind,)) or current
            variants.append((key, current if key in _present(problem) else None))
        # Battery only: also removes any other remaining load.
        variants.append((None, replace(current, loads=()) if current.loads else None))
        if problem.max_import_kw is not None:
            # Last resort: battery only and without the import cap.
            variants.append(
                (
                    IMPORT_LIMIT,
                    replace(current, loads=(), max_import_kw=None),
                )
            )
        for key, variant in variants:
            if key == IMPORT_LIMIT or (key is not None and key in _present(problem)):
                removed.append(key)
            if variant is None:
                continue
            _LOGGER.warning(
                "Planner solve infeasible; retrying without %s",
                ", ".join(removed) or "other loads",
            )
            plan = self._try_solve(variant)
            if plan is not None:
                return plan, tuple(removed)
        return None, ()

    def _try_solve(self, problem: Problem) -> PlanResult | None:
        try:
            return self._solve_fn(problem, self._time_limit_s)
        except Exception:
            return None

    def step(
        self,
        now: datetime,
        inputs: PlannerInputs,
        events: Iterable[str] = (),
    ) -> PlannerOutcome:
        """Replan when a trigger fires; never raises.

        ``events`` are extra externally detected event names; price, SoC and
        forecast events are derived from ``inputs`` against the last replan.
        """
        all_events = [*_detect_events(self._last, inputs), *events]
        trigger = self.should_replan(now, self._last, all_events)
        if trigger is None:
            retry = debounce_remaining_s(now, self._last, all_events)
            return PlannerOutcome(None, "idle", 0.0, None, retry_after_s=retry)
        if not self._highspy_available():
            return PlannerOutcome(None, "no_solver", 0.0, trigger)
        t0 = self._clock()
        plan: PlanResult | None = None
        detail: str | None = None
        horizon_fallback = False
        dropped: tuple[str, ...] = ()
        try:
            plan = self._solve_fn(inputs.problem, self._time_limit_s)
            status = "ok"
        except SolveTimeout:
            status = "timeout"
            if inputs.fallback_problem is not None:
                t0 = self._clock()
                try:
                    plan = self._solve_fn(inputs.fallback_problem, self._time_limit_s)
                    status, horizon_fallback = "ok", True
                except SolveTimeout:
                    pass
                except SolveError:
                    status = "infeasible"
                except Exception as exc:
                    status, detail = "error", type(exc).__name__
        except SolveError:
            status = "infeasible"
            t0 = self._clock()
            plan, dropped = self._retry_without_devices(inputs.problem)
            if plan is not None:
                status = "ok"
        except Exception as exc:
            status, detail = "error", type(exc).__name__
        solve_ms = (self._clock() - t0) * 1000.0
        if status == "ok" and solve_ms > TIMEOUT_FACTOR * self._time_limit_s * 1000.0:
            status, plan = "timeout", None
        # A failed attempt only moves the debounce clock; the price and forecast
        # baseline stays that of the last successful plan, so the events persist.
        if status == "ok":
            self._last = LastPlan(now, inputs.price_set_id, inputs.forecast_stamp)
        elif self._last is None:
            self._last = LastPlan(now, "", datetime.min.replace(tzinfo=now.tzinfo))
        else:
            self._last = LastPlan(
                now, self._last.price_set_id, self._last.forecast_stamp
            )
        reasons = {key: why for key, why, _t in _LADDER if key in dropped}
        if IMPORT_LIMIT in dropped:
            reasons[IMPORT_LIMIT] = IMPORT_LIMIT_INFEASIBLE
        boiler_dropped = status == "ok" and "boiler" in dropped
        return PlannerOutcome(
            plan if status == "ok" else None,
            status,
            solve_ms,
            trigger,
            detail,
            horizon_fallback,
            boiler_dropped=boiler_dropped,
            boiler_dropped_reason=BOILER_INFEASIBLE if boiler_dropped else None,
            dropped_devices=dropped if status == "ok" else (),
            dropped_reasons=reasons if status == "ok" else {},
        )
