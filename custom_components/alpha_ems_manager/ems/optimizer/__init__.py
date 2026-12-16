"""EMS-NG optimizer subpackage."""

from .margins import effective_hurdle, explain
from .model import (
    ComfortRequirement,
    Problem,
    RawSolution,
    SolveError,
    SolveTimeout,
    StepFlowBounds,
    build_and_solve,
    clamp_exports,
)
from .result import ObjectiveBreakdown, PlanResult, StepPlan, solve_plan
from .terminal import TerminalValue, terminal_from_outlook, terminal_from_scenarios

__all__ = [
    "ComfortRequirement",
    "ObjectiveBreakdown",
    "PlanResult",
    "Problem",
    "RawSolution",
    "SolveError",
    "SolveTimeout",
    "StepFlowBounds",
    "StepPlan",
    "TerminalValue",
    "build_and_solve",
    "clamp_exports",
    "effective_hurdle",
    "explain",
    "solve_plan",
    "terminal_from_outlook",
    "terminal_from_scenarios",
]
