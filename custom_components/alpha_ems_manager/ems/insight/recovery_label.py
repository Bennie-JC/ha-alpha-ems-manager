"""Label the grid charge of the reserve-recovery budget (pure Python).

A planned grid charge that starts below the emergency floor and fits inside
the recovery shortfall is a reserve-recovery buy. The label is derived from
the plan alone (its SoC trajectory); no optimizer internals are used.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..optimizer.result import PlanResult


@dataclass(frozen=True)
class RecoveryContext:
    """Floor and shortfall (kWh) of the recovery, and the SoC at plan start."""

    floor_kwh: float
    shortfall_kwh: float
    soc_start_kwh: float
    #: Recovery mode of the plan (``normal``, ``elevated_risk``, ``outage_imminent``).
    mode: str | None = None


@dataclass(frozen=True)
class RecoveryStep:
    """Budget left for this step before it charges (kWh) and the budget itself."""

    budget_kwh: float
    remaining_kwh: float


def classify_recovery(
    result: PlanResult, ctx: RecoveryContext, eps_kwh: float = 1e-3
) -> tuple[RecoveryStep | None, ...]:
    """One entry per step: a ``RecoveryStep`` for a recovery charge, else ``None``.

    A step is a recovery step when it grid-charges, starts below the floor and
    the shortfall is not yet used up by earlier recovery charges.
    """
    out: list[RecoveryStep | None] = []
    used = 0.0
    soc_before = ctx.soc_start_kwh
    for s in result.steps:
        remaining = ctx.shortfall_kwh - used
        if (
            s.grid_charge_kwh > eps_kwh
            and soc_before < ctx.floor_kwh - eps_kwh
            and remaining > eps_kwh
        ):
            out.append(RecoveryStep(ctx.shortfall_kwh, remaining))
            used += min(s.grid_charge_kwh, remaining)
        else:
            out.append(None)
        soc_before = s.soc_kwh
    return tuple(out)
