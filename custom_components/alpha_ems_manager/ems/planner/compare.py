"""DP versus LP plan comparison, adjusted for the end state of charge.

Two strategies that end with different SoC distort a plain cost comparison,
so the record always carries both end SoCs and the LP objective, and offers
an SoC-adjusted delta at a caller-documented value per kWh. This compares two
plans (the DP uses the legacy efficiency, the LP uses bands); it is never a
bound. The adapter from the legacy ``EconomicPlan`` lives in the bridge.
"""

from __future__ import annotations

from collections.abc import Sequence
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


@dataclass(frozen=True)
class ComparisonRecord:
    dp_cost_eur: float
    lp_cost_eur: float
    delta_eur: float
    lp_objective_eur: float
    dp_end_soc_kwh: float
    lp_end_soc_kwh: float
    soc_adjusted_delta_eur: float
    first_action_agrees: bool


def summary_from_plan(plan: PlanResult) -> PlanSummary:
    """Map the per-step grid and battery fields of an LP plan."""
    return PlanSummary(
        grid_import_kwh=tuple(s.import_kwh for s in plan.steps),
        grid_export_kwh=tuple(s.export_kwh for s in plan.steps),
        battery_charge_kwh=tuple(s.charge_ac_kwh for s in plan.steps),
        battery_discharge_kwh=tuple(s.discharge_ac_kwh for s in plan.steps),
        end_soc_kwh=plan.end_soc_kwh,
    )


def _cost(
    imp: Sequence[float],
    exp: Sequence[float],
    import_price: Sequence[float],
    export_price: Sequence[float],
) -> float:
    return sum(
        ip * i - ep * e
        for ip, ep, i, e in zip(import_price, export_price, imp, exp, strict=True)
    )


def compare_plans(
    dp: PlanSummary,
    lp: PlanResult,
    import_price: Sequence[float],
    export_price: Sequence[float],
    soc_value_eur_per_kwh: float,
) -> ComparisonRecord:
    """Compare a DP plan with an LP plan; ``delta = dp_cost - lp_cost``."""
    lp_sum = summary_from_plan(lp)
    n = len(lp_sum.grid_import_kwh)
    lengths = {
        "dp grid_import": len(dp.grid_import_kwh),
        "dp grid_export": len(dp.grid_export_kwh),
        "dp battery_charge": len(dp.battery_charge_kwh),
        "dp battery_discharge": len(dp.battery_discharge_kwh),
        "import_price": len(import_price),
        "export_price": len(export_price),
    }
    bad = {k: v for k, v in lengths.items() if v != n}
    if bad:
        raise ValueError(f"all sequences must have the LP plan length {n}, got {bad}")
    dp_cost = _cost(dp.grid_import_kwh, dp.grid_export_kwh, import_price, export_price)
    lp_cost = _cost(
        lp_sum.grid_import_kwh, lp_sum.grid_export_kwh, import_price, export_price
    )
    delta = dp_cost - lp_cost
    agrees = True
    if n:
        dp_net = dp.battery_charge_kwh[0] - dp.battery_discharge_kwh[0]
        lp_net = lp_sum.battery_charge_kwh[0] - lp_sum.battery_discharge_kwh[0]
        agrees = abs(dp_net - lp_net) <= FIRST_ACTION_TOLERANCE_KWH + 1e-12
    return ComparisonRecord(
        dp_cost_eur=dp_cost,
        lp_cost_eur=lp_cost,
        delta_eur=delta,
        lp_objective_eur=lp.breakdown.total_eur,
        dp_end_soc_kwh=dp.end_soc_kwh,
        lp_end_soc_kwh=lp.end_soc_kwh,
        soc_adjusted_delta_eur=delta
        + (lp.end_soc_kwh - dp.end_soc_kwh) * soc_value_eur_per_kwh,
        first_action_agrees=agrees,
    )
