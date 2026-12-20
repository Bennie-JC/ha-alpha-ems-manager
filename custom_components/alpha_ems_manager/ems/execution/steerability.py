"""Shadow measurement of the quarters of an LP plan that cannot be steered.

No Home Assistant import, no I/O, no clock. ``count_non_steerable`` only reads
the plan and its quarter rows and returns counts; nothing is fed back to the
LP and no command depends on it. Aggregates only: no timestamps, prices or ids.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from ..optimizer.result import PlanResult
from .executability import PlanLimits, check_plan
from .translate import STEP, STEP_H, RowSpec, _floor_quarter


@dataclass(frozen=True)
class NonSteerableStats:
    """Counts for the quarters of one plan.

    ``violations_by_code`` counts ``check_plan`` violations per ``ViolationCode``
    value; ``not_executable_by_reason`` counts rows per translate reason.
    ``steerable_quarters`` are the rows with neither.
    """

    total_quarters: int
    steerable_quarters: int
    violations_by_code: dict[str, int] = field(default_factory=dict)
    not_executable_by_reason: dict[str, int] = field(default_factory=dict)
    #: Rows whose plain hold is not executed as a hold but whose action is
    #: executable (the floor holds it, or it self-consumes), per cause. Not
    #: counted as non-steerable by themselves.
    hold_reason_by_reason: dict[str, int] = field(default_factory=dict)

    @property
    def non_steerable_quarters(self) -> int:
        return self.total_quarters - self.steerable_quarters

    @property
    def non_steerable_share(self) -> float:
        if self.total_quarters <= 0:
            return 0.0
        return self.non_steerable_quarters / self.total_quarters

    def as_dict(self) -> dict[str, object]:
        """Ints, floats and closed-enum strings only."""
        return {
            "total_quarters": self.total_quarters,
            "steerable_quarters": self.steerable_quarters,
            "non_steerable_quarters": self.non_steerable_quarters,
            "non_steerable_share": self.non_steerable_share,
            "violations_by_code": dict(self.violations_by_code),
            "not_executable_by_reason": dict(self.not_executable_by_reason),
            "hold_reason_by_reason": dict(self.hold_reason_by_reason),
        }


def count_non_steerable(
    plan: PlanResult,
    rows: Iterable[RowSpec],
    limits: PlanLimits | None,
    anchor,
) -> NonSteerableStats:
    """Count the non-steerable quarters among ``rows`` of ``plan``.

    ``anchor`` is the time step 0 of the plan was anchored to. Rows that
    already ended may be missing from ``rows``; violations on steps without a
    row are not counted. ``limits=None`` skips ``check_plan`` (no violations).
    """
    rows = tuple(rows)
    first = _floor_quarter(anchor)
    step_of = {r.start: round((r.start - first) / STEP) for r in rows}
    row_steps = set(step_of.values())
    violation_steps: set[int] = set()
    by_code: Counter[str] = Counter()
    if limits is not None:
        prices = [0.0] * len(plan.steps)
        for v in check_plan(plan, limits, prices, STEP_H):
            if v.step in row_steps:
                by_code[str(v.code.value)] += 1
                violation_steps.add(v.step)
    by_reason: Counter[str] = Counter(
        r.not_executable for r in rows if r.not_executable
    )
    by_hold_reason: Counter[str] = Counter(r.hold_reason for r in rows if r.hold_reason)
    steerable = sum(
        1
        for r in rows
        if not r.not_executable and step_of[r.start] not in violation_steps
    )
    return NonSteerableStats(
        total_quarters=len(rows),
        steerable_quarters=steerable,
        violations_by_code=dict(by_code),
        not_executable_by_reason=dict(by_reason),
        hold_reason_by_reason=dict(by_hold_reason),
    )
