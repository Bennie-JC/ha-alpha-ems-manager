"""Contract comparison building blocks (pure)."""

from .netting import netting_credit, netting_fraction
from .simulator import ComponentResult, SimulationResult, simulate_annual_cost

__all__ = [
    "ComponentResult",
    "SimulationResult",
    "netting_credit",
    "netting_fraction",
    "simulate_annual_cost",
]
