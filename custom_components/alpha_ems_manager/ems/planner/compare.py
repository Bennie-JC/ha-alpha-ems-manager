"""Plan summaries: per-step energy of an LP plan, windowing and SoC valuation."""

from __future__ import annotations

from dataclasses import dataclass

from ..optimizer.result import PlanResult

FIRST_ACTION_TOLERANCE_KWH = 0.05


@dataclass(frozen=True)
class PlanSummary:
    grid_import_kwh: tuple[float, ...]
    grid_export_kwh: tuple[float, ...]
    battery_charge_kwh: tuple[float, ...]
    battery_discharge_kwh: tuple[float, ...]
    end_soc_kwh: float
    #: End-of-step energy per step; empty when the source cannot provide it.
    soc_kwh: tuple[float, ...] = ()


def summary_from_plan(plan: PlanResult) -> PlanSummary:
    """Map the per-step grid and battery fields of an LP plan."""
    return PlanSummary(
        grid_import_kwh=tuple(s.import_kwh for s in plan.steps),
        grid_export_kwh=tuple(s.export_kwh for s in plan.steps),
        battery_charge_kwh=tuple(s.charge_ac_kwh for s in plan.steps),
        battery_discharge_kwh=tuple(s.discharge_ac_kwh for s in plan.steps),
        end_soc_kwh=plan.end_soc_kwh,
        soc_kwh=tuple(s.soc_kwh for s in plan.steps),
    )


def window_summary(s: PlanSummary, start: int, n: int) -> PlanSummary:
    """Slice ``n`` steps from ``start``; the end SoC is that of the window end."""
    if not s.soc_kwh or start < 0 or n < 1 or start + n > len(s.soc_kwh):
        raise ValueError("window outside the plan or no per-step energy")
    sl = slice(start, start + n)
    return PlanSummary(
        grid_import_kwh=s.grid_import_kwh[sl],
        grid_export_kwh=s.grid_export_kwh[sl],
        battery_charge_kwh=s.battery_charge_kwh[sl],
        battery_discharge_kwh=s.battery_discharge_kwh[sl],
        end_soc_kwh=s.soc_kwh[start + n - 1],
        soc_kwh=s.soc_kwh[sl],
    )


def soc_adjustment(
    soc_end_kwh: float, soc_end_reference_kwh: float, soc_value_eur_per_kwh: float
) -> float:
    """Value of ending above (positive) or below the reference energy."""
    return (soc_end_kwh - soc_end_reference_kwh) * soc_value_eur_per_kwh
