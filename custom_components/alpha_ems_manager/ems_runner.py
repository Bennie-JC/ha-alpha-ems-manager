"""Shadow runner: plans with the LP next to the legacy plan and never sends.

Read-only by design. It reads the coordinator through the bridge, solves in an
executor job and keeps the last outcome and timings for diagnostics. It has no
import of, and no path to, the dispatch, adapter or control modules.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .ems.optimizer.result import solve_plan
from .ems.planner.loop import PlannerLoop, PlannerOutcome
from .ems.planner.timing import STATUS_ERROR, STATUS_OK, STATUS_TIMEOUT, SolveTimings
from .ems_bridge import OK, build_problem_inputs, snapshot_from_coordinator

_LOGGER = logging.getLogger(__name__)


@dataclass
class ShadowRunner:
    """Holds the planner loop, the last outcome and the solve timings."""

    loop: PlannerLoop = field(
        default_factory=lambda: PlannerLoop(
            lambda p, s: solve_plan(p, time_limit_s=s), 10.0
        )
    )
    timings: SolveTimings = field(default_factory=SolveTimings)
    last_outcome: PlannerOutcome | None = None
    last_reason: str | None = None

    async def async_run(self, coordinator: Any, now: datetime) -> PlannerOutcome | None:
        """Plan once in shadow; returns the outcome, ``None`` without inputs."""
        result = build_problem_inputs(snapshot_from_coordinator(coordinator, now))
        self.last_reason = result.reason
        if result.reason != OK or result.inputs is None:
            return None
        outcome = await coordinator.hass.async_add_executor_job(
            self.loop.step, now, result.inputs
        )
        self.last_outcome = outcome
        if outcome.status != "idle":
            status = (
                outcome.status
                if outcome.status in (STATUS_OK, STATUS_TIMEOUT)
                else STATUS_ERROR
            )
            self.timings.record(outcome.solve_ms, status)
        return outcome
