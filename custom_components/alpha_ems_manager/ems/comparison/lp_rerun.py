"""Per-contract LP re-run on a rolling horizon (pure Python).

A plan made for contract A and valued under contract B underestimates B, so
the existing LP (``solve_plan``) runs again for every contract with that
contract's own per-quarter import and export prices. The prices arrive as
plain arguments: this module imports no tariff calculator and no rule table
(only the netting end date, to set the approximation flag).

The run is split into windows of ``window_steps`` quarters (default one day),
never one multi-year problem. The end SoC of window n is the start SoC of
window n + 1. Each window may carry a ``TerminalValue`` for the energy left
in the battery at its end. Window boundaries still bias the result (the LP
cannot see past a window); the terminal value and the stored-energy
correction limit that bias but do not remove it.

Labels:

* ``approximation`` is True while net metering is active on the first day of
  the run. The netting credit cannot be expressed as per-quarter prices, so
  the LP is an approximation under those rules.
* ``bound`` is ``"near_upper_bound"`` when the prices are known per quarter in
  advance (perfect foresight) but the LP physics are not proven identical to
  the simulator's, and ``"upper_bound"`` only when the caller states they are
  (``same_physics=True``).

Stored-energy correction: windows end with different SoC for different
contracts. ``corrected_objective_eur`` removes the terminal credit from the
objective and then values the net change in stored energy (end SoC minus
start SoC) at the fixed price ``STORED_ENERGY_PRICE_EUR_KWH``, so contracts
that finish with more or less energy compare fairly. The objective is a cost:
lower is better.

Flexible loads (EV, boiler, airco): ``load_factories`` are called per window
with ``(lo, hi)`` and return the ``LoadModule`` sized to that window; the
caller owns the slicing. A load whose need spans past a window is solved per
window (window bias): a labelled approximation, like the battery windows.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from ..assets.battery import BatterySpec
from ..assets.load import LoadModule
from ..assets.pv import InverterSpec
from ..optimizer.model import Problem, clamp_exports
from ..optimizer.result import StepPlan, solve_plan
from ..optimizer.solver import highspy_available
from ..optimizer.terminal import TerminalValue
from ..tariffs.rules import DUTCH_RULES, RuleSet, netting_active_at

#: Fixed price (EUR per DC kWh) at which a difference in stored energy is
#: valued by ``stored_energy_correction_eur``. A documented constant, not a
#: forecast: it only makes contracts with different end SoC comparable.
STORED_ENERGY_PRICE_EUR_KWH = 0.10

#: Default window: one day of quarter-hours.
DEFAULT_WINDOW_STEPS = 96

STATUS_OK = "ok"
STATUS_UNAVAILABLE = "unavailable"
REASON_NO_SOLVER = "solver_unavailable"

BOUND_UPPER = "upper_bound"
BOUND_NEAR_UPPER = "near_upper_bound"


@dataclass(frozen=True, slots=True)
class LpRerunResult:
    """Outcome of one contract run. ``steps`` holds the flows for the simulator."""

    status: str  # "ok" or "unavailable"
    reason: str | None
    objective_eur: float  # summed window objectives (cost, incl. terminal credit)
    terminal_eur: float  # summed terminal credit inside objective_eur (<= 0)
    end_soc_kwh: float
    start_soc_kwh: float
    clamped_steps: int
    windows: int
    max_window_steps: int  # largest Problem.steps built
    window_end_soc_kwh: tuple[float, ...]
    window_start_soc_kwh: tuple[float, ...]
    steps: tuple[StepPlan, ...]  # flows over the whole run, step re-indexed
    approximation: bool
    bound: str
    corrected_objective_eur: float
    note: str
    #: Energy per flexible load (kWh, by load name) over all windows.
    load_kwh: dict[str, float] = field(default_factory=dict)


def stored_energy_correction_eur(
    start_soc_kwh: float,
    end_soc_kwh: float,
    price_eur_kwh: float = STORED_ENERGY_PRICE_EUR_KWH,
) -> float:
    """Value of the stored-energy gain over a run, to subtract from a cost.

    Positive when the run ends with more energy than it started with.
    """
    return (end_soc_kwh - start_soc_kwh) * price_eur_kwh


def _unavailable(reason: str, soc0: float, approximation: bool, bound: str):
    return LpRerunResult(
        status=STATUS_UNAVAILABLE,
        reason=reason,
        objective_eur=0.0,
        terminal_eur=0.0,
        end_soc_kwh=soc0,
        start_soc_kwh=soc0,
        clamped_steps=0,
        windows=0,
        max_window_steps=0,
        window_end_soc_kwh=(),
        window_start_soc_kwh=(),
        steps=(),
        approximation=approximation,
        bound=bound,
        corrected_objective_eur=0.0,
        note=_note(approximation, bound),
    )


def _note(approximation: bool, bound: str) -> str:
    parts = []
    if approximation:
        parts.append(
            "approximation: the annual netting credit cannot be expressed as "
            "per-quarter LP prices"
        )
    parts.append(f"{bound}: rolling windows with perfect foresight per window")
    return "; ".join(parts)


def run_contract_lp(
    import_prices: Sequence[float],
    export_prices: Sequence[float],
    load_kwh: Sequence[float],
    pv_kwh: Sequence[float],
    battery: BatterySpec,
    inverter: InverterSpec,
    soc0_kwh: float,
    *,
    step_h: float = 0.25,
    window_steps: int = DEFAULT_WINDOW_STEPS,
    terminal: TerminalValue | None = None,
    max_export_kw: float | None = None,
    start_date: date | None = None,
    rules: RuleSet = DUTCH_RULES,
    same_physics: bool = False,
    time_limit_s: float | None = None,
    stored_energy_price_eur_kwh: float = STORED_ENERGY_PRICE_EUR_KWH,
    load_factories: Sequence[Callable[[int, int], LoadModule]] = (),
) -> LpRerunResult:
    """Run the LP window by window for one contract's price series.

    Export prices are clamped to the import price first (``clamp_exports``);
    the number of clamped quarters is reported. Without ``highspy`` the result
    has status ``unavailable`` and nothing raises. ``start_date`` (first day
    of the run) decides the approximation flag; without it the flag is False.
    Each factory in ``load_factories`` is called per window ``[lo, hi)``; none
    is called when the solver is unavailable.
    """
    n = len(import_prices)
    if not (len(export_prices) == len(load_kwh) == len(pv_kwh) == n):
        raise ValueError("all series must have the same length")
    if window_steps < 1:
        raise ValueError("window_steps must be >= 1")
    approximation = start_date is not None and netting_active_at(start_date, rules)
    bound = BOUND_UPPER if same_physics else BOUND_NEAR_UPPER
    if not highspy_available():
        return _unavailable(REASON_NO_SOLVER, soc0_kwh, approximation, bound)

    exports, clamped = clamp_exports(import_prices, export_prices)
    soc = soc0_kwh
    objective = terminal_eur = 0.0
    starts: list[float] = []
    ends: list[float] = []
    steps: list[StepPlan] = []
    largest = 0
    load_energy: dict[str, float] = {}
    for lo in range(0, n, window_steps):
        hi = min(lo + window_steps, n)
        # block_arbitrage stays False: historical comparison, never dispatched.
        problem = Problem(
            steps=hi - lo,
            step_h=step_h,
            import_price=list(import_prices[lo:hi]),
            export_price=exports[lo:hi],
            load_kwh=list(load_kwh[lo:hi]),
            pv_kwh=list(pv_kwh[lo:hi]),
            battery=battery,
            inverter=inverter,
            soc0_kwh=soc,
            # Retrospective: the configured cap, never the live export gate.
            max_export_kw=max_export_kw,
            terminal=terminal,
            loads=tuple(f(lo, hi) for f in load_factories),
        )
        largest = max(largest, problem.steps)
        plan = solve_plan(problem, time_limit_s=time_limit_s)
        starts.append(soc)
        soc = plan.end_soc_kwh
        ends.append(soc)
        objective += plan.objective_eur
        for name, kw in plan.loads.items():
            load_energy[name] = load_energy.get(name, 0.0) + sum(kw) * step_h
        terminal_eur += plan.breakdown.terminal_eur
        steps.extend(_shift(s, lo) for s in plan.steps)

    corrected = (objective - terminal_eur) - stored_energy_correction_eur(
        soc0_kwh, soc, stored_energy_price_eur_kwh
    )
    return LpRerunResult(
        status=STATUS_OK,
        reason=None,
        objective_eur=objective,
        terminal_eur=terminal_eur,
        end_soc_kwh=soc,
        start_soc_kwh=soc0_kwh,
        clamped_steps=clamped,
        windows=len(starts),
        max_window_steps=largest,
        window_end_soc_kwh=tuple(ends),
        window_start_soc_kwh=tuple(starts),
        steps=tuple(steps),
        approximation=approximation,
        bound=bound,
        corrected_objective_eur=corrected,
        note=_note(approximation, bound),
        load_kwh=load_energy,
    )


def _shift(step: StepPlan, offset: int) -> StepPlan:
    return replace(step, step=step.step + offset)
