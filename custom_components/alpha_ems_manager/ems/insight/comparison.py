"""Strategy comparison on equal terms: SoC-adjusted net return (pure)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from .accounting import StepFlow, StepPrice, net_return

_BASELINE_TOLERANCE_KWH = 1e-6


@dataclass(frozen=True)
class StrategyRun:
    """Flows of one strategy; the end SoC is the last flow's ``soc_end_kwh``."""

    name: str
    flows: Sequence[StepFlow]
    soc_start_kwh: float
    source: Literal["measured", "simulated"]

    @property
    def end_soc_kwh(self) -> float:
        return self.flows[-1].soc_end_kwh if self.flows else self.soc_start_kwh


@dataclass(frozen=True)
class Comparison:
    a_net_eur: float
    b_net_eur: float
    delta_eur: float
    a_end_soc_kwh: float
    b_end_soc_kwh: float
    soc_price_eur_kwh: float
    label: Literal["measured", "shadow-estimate"]


def _check_same_baseline(a: StrategyRun, b: StrategyRun) -> None:
    if len(a.flows) != len(b.flows):
        raise ValueError("runs must have the same number of steps")
    for i, (fa, fb) in enumerate(zip(a.flows, b.flows, strict=True)):
        if (
            abs(fa.load_kwh - fb.load_kwh) > _BASELINE_TOLERANCE_KWH
            or abs(fa.pv_kwh - fb.pv_kwh) > _BASELINE_TOLERANCE_KWH
        ):
            raise ValueError(f"runs differ in load/PV at step {i}")


def compare(
    a: StrategyRun,
    b: StrategyRun,
    prices: Sequence[StepPrice],
    wear_eur_per_dc_kwh: float,
    stored_value_eur_kwh: float,
) -> Comparison:
    """Compare two strategies on the same prices; ``delta = a_net - b_net``.

    Each net return is SoC-adjusted at ``stored_value_eur_kwh``, which is returned
    as ``soc_price_eur_kwh`` together with both end SoC values.
    """
    _check_same_baseline(a, b)
    na = net_return(
        a.flows, prices, wear_eur_per_dc_kwh, a.soc_start_kwh, stored_value_eur_kwh
    )
    nb = net_return(
        b.flows, prices, wear_eur_per_dc_kwh, b.soc_start_kwh, stored_value_eur_kwh
    )
    label: Literal["measured", "shadow-estimate"] = (
        "measured"
        if a.source == "measured" and b.source == "measured"
        else "shadow-estimate"
    )
    return Comparison(
        a_net_eur=na.total_eur,
        b_net_eur=nb.total_eur,
        delta_eur=na.total_eur - nb.total_eur,
        a_end_soc_kwh=a.end_soc_kwh,
        b_end_soc_kwh=b.end_soc_kwh,
        soc_price_eur_kwh=stored_value_eur_kwh,
        label=label,
    )
