"""Contract comparison building blocks (pure)."""

from .lp_rerun import LpRerunResult, run_contract_lp, stored_energy_correction_eur
from .netting import netting_credit, netting_fraction
from .sensitivity import (
    ContractCase,
    ScenarioRange,
    conflict_sensitivity,
    scale_volatility,
    volatility_sensitivity,
)
from .simulator import ComponentResult, SimulationResult, simulate_annual_cost

__all__ = [
    "ComponentResult",
    "ContractCase",
    "LpRerunResult",
    "ScenarioRange",
    "SimulationResult",
    "conflict_sensitivity",
    "netting_credit",
    "netting_fraction",
    "run_contract_lp",
    "scale_volatility",
    "simulate_annual_cost",
    "stored_energy_correction_eur",
    "volatility_sensitivity",
]
