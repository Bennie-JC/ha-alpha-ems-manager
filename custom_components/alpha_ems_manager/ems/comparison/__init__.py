"""Contract comparison building blocks (pure)."""

from .lp_rerun import LpRerunResult, run_contract_lp, stored_energy_correction_eur
from .netting import netting_credit, netting_fraction
from .simulator import ComponentResult, SimulationResult, simulate_annual_cost

__all__ = [
    "ComponentResult",
    "LpRerunResult",
    "SimulationResult",
    "netting_credit",
    "netting_fraction",
    "run_contract_lp",
    "simulate_annual_cost",
    "stored_energy_correction_eur",
]
