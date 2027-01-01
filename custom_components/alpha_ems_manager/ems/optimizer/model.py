"""Base LP for battery, PV and grid over quarter-hour steps (HiGHS).

Charge and discharge are split into one column per efficiency segment
(``BatterySpec.charge_segments`` / ``discharge_segments``), each bounded by
its band width and carrying its own efficiency in the SoC equation. Because
efficiency only falls with power (concave), the LP fills the lower, more
efficient band first without binary variables.

Wear is the only wear term: ``wear_eur_per_dc_kwh`` per DC kWh taken out of
the battery, i.e. ``wear / eta_discharge`` per AC kWh on each discharge
segment column. Charging carries no wear, so wear is counted once. Per AC kWh
charged, the later discharge therefore carries ``eta_charge * wear``, and the
break-even later price of a single-band battery is
``breakeven_later_price(source, eta_c * eta_d, eta_c * wear)``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

import numpy as np

from ..assets.battery import BatterySpec, row_cap_kw
from ..assets.load import LoadModule
from ..assets.pv import InverterSpec
from ..emergency_reserve.shortfall import (  # noqa: F401 (re-export)
    RECOVERY_SHORTFALL_TOLERANCE_FRAC,
    reserve_shortfall_kwh,
)
from .terminal import TerminalValue

# Single-column blocks, each of length ``steps``, in column order. The
# charge and discharge segment blocks follow them (see ``_index``).
_BLOCKS = ("import", "export", "pv_used", "soc", "curtail", "spill", "grid_charge")

# Penalty on ``spill`` (EUR per kWh). It must stay far above any realistic
# price so spill only occurs when energy physically has nowhere to go.
SPILL_PENALTY_EUR_KWH = 10.0


class SolveError(RuntimeError):
    """The solver did not return an optimal solution."""


class SolveTimeout(SolveError):
    """The solver stopped at its time limit without proving optimality."""


# ``Problem.no_hold_steps``: energy (kWh) the battery must cover in a step where
# a hold is forbidden; a token amount, so the step becomes a self-consume step.
NO_HOLD_MIN_KWH = 0.001
# Slack for the import >= export check (float noise on derived prices).
_PRICE_ORDER_TOL = 1e-9
# Normal recovery mode: length of the window (quarter steps) in which the
# shortfall may wait for cheaper quarters, i.e. 8 hours. Long enough to catch
# an overnight price dip, short enough that a low battery is not left low for
# a day. The window is never shorter than the earliest reachable step.
RECOVERY_WINDOW_STEPS_NORMAL = 32
_RECOVERY_MODES = frozenset({"normal", "elevated_risk", "outage_imminent"})
#: Cap on quarters fixed by the simultaneity re-solve, per step of the horizon.
_MAX_EXCLUSION_PASSES = 4


def clamp_exports(
    imports: Sequence[float], exports: Sequence[float]
) -> tuple[list[float], int]:
    """Lower every export price above its import price to that import price.

    Returns the new export list and the number of changed steps. Ties and
    normal steps are untouched. Every code path that builds a ``Problem`` from
    market prices must apply this first.
    """
    if len(imports) != len(exports):
        raise ValueError("imports and exports must have the same length")
    out: list[float] = []
    clamped = 0
    for i, e in zip(imports, exports, strict=True):
        if e > i:
            out.append(i)
            clamped += 1
        else:
            out.append(e)
    return out, clamped


@dataclass(frozen=True)
class StepFlowBounds:
    """Range on the total battery AC flow of one step (kWh, sum over segments).

    Each direction is ``(lb, ub)`` or ``None`` (unbounded); ``lb == ub`` fixes
    the flow. Used to pin quarters to a known battery flow.
    """

    charge_ac_kwh: tuple[float, float] | None = None
    discharge_ac_kwh: tuple[float, float] | None = None


@dataclass(frozen=True)
class ComfortRequirement:
    """Energy a load must (hard) or should (soft) take in steps ``[0, end_step)``.

    ``hard_min_kwh`` is a safety floor (e.g. boiler legionella, frost
    protection): it is a hard row, never relaxed, so an unreachable floor
    makes the solve fail instead of being traded against price.
    ``soft_min_kwh`` is comfort: a shortfall is allowed but costs
    ``slack_eur_per_kwh`` per missing kWh and is reported as
    ``comfort_slack_kwh`` per load. Several requirements on one load add up in
    that report.
    """

    load: str
    end_step: int
    hard_min_kwh: float = 0.0
    soft_min_kwh: float = 0.0
    slack_eur_per_kwh: float = 1.0


@dataclass(frozen=True)
class Problem:
    """Inputs of one optimisation run (energies in kWh per step, prices in EUR/kWh).

    ``import_price >= export_price`` must hold at every step (see
    ``clamp_exports``): then no step gains from buying and selling at once, so
    the invariant is the exclusivity mechanism and no binaries are needed.
    Battery charge/discharge simultaneity is removed after the solve by fixing
    the smaller direction of such a quarter to 0 and re-solving.
    """

    steps: int
    step_h: float
    import_price: Sequence[float]
    export_price: Sequence[float]
    load_kwh: Sequence[float]
    pv_kwh: Sequence[float]
    battery: BatterySpec
    inverter: InverterSpec
    soc0_kwh: float
    # Grid export limit in kW; None means unlimited.
    max_export_kw: float | None = None
    # Grid import limit in kW per step (total, all loads); None means unlimited.
    max_import_kw: float | None = None
    # Per-phase limit in kW (amps x voltage), one value per phase; None means
    # no per-phase rows. For every phase and step the summed load power plus
    # the household base load must stay within it (the base load alone never
    # makes the row infeasible: the room for loads is then 0).
    phase_limit_kw: Sequence[float] | None = None
    # Household base load in kW per phase and step, shape (phases, steps). None
    # (unknown phases) charges the whole ``load_kwh`` forecast to every phase,
    # i.e. conservatively the heaviest phase.
    phase_base_kw: Sequence[Sequence[float]] | None = None
    # Phases (0-based) each load draws on; its power is split equally over
    # them. A load missing here is charged in full to every phase.
    load_phases: Mapping[str, Sequence[int]] | None = None
    # Hard and soft comfort energy requirements per load (see
    # ``ComfortRequirement``); empty means none.
    comfort: Sequence[ComfortRequirement] = ()
    # Value of the DC energy above the minimum SoC at the horizon end; None
    # means no terminal term (the end SoC is then only limited by its bounds).
    terminal: TerminalValue | None = None
    # Effective trade hurdle (EUR per AC kWh charged from the grid, see
    # ``margins.effective_hurdle``); PV-sourced charging carries none.
    hurdle_eur_kwh: float = 0.0
    # Minimum net benefit (EUR per AC kWh) for storing energy for later: a cost
    # on every ``charge_ac`` kWh, whatever its source. Not wear, and additive
    # with ``hurdle_eur_kwh`` on grid-charged kWh (the hurdle covers the buying
    # cost, this covers every stored kWh). 0.0 adds nothing.
    hold_threshold_eur_kwh: float = 0.0
    # True: count the grid-charge margin once. The hold threshold is taken off
    # per kWh of ``grid_charge`` again (a grid-charged kWh carries the grid
    # hurdle only; PV charging keeps the threshold) and ``grid_charge`` gets the
    # per-step upper bounds ``<= charge_ac`` and ``<= import`` (without them its
    # net cost hurdle - hold is negative and the LP is unbounded). False adds
    # no row, column or objective term.
    grid_margin_single_count: bool = False
    # Surplus-only PV charging: adds grid_charge >= charge_ac - PV surplus per
    # step, so PV that only covers load is not booked as free charge. Default off.
    pv_charge_surplus_only: bool = False
    # Minimum expected net benefit (EUR) of one planned grid-charge run; read by
    # the bridge's ``solve_joint_gated`` only, never by the LP. 0.0 is off.
    min_charge_net_benefit_eur: float = 0.0
    # Cost (EUR per AC kWh) on the part of export that the battery supplies,
    # i.e. export beyond ``pv_used``; PV export is never charged. A scalar
    # applies to every step, a sequence (length ``steps``) per quarter. Battery
    # export must beat self-consumption by at least this much. Never added on
    # top of wear (see ``margins.effective_export_margin``). 0.0 adds nothing.
    export_margin_eur_kwh: float | Sequence[float] = 0.0
    # False: grid_charge is fixed at 0 and charge_ac <= pv_used, so the battery
    # charges from PV only.
    allow_grid_charging: bool = True
    # Flexible loads joined into the one shared LP (columns after the base
    # columns, a signed term in each step's energy balance). Empty means the
    # base problem, unchanged.
    loads: Sequence[LoadModule] = ()
    # Actuator limits (feasible action set per quarter). The defaults leave the
    # model exactly as it was; they only tighten column bounds, never add rows
    # or columns. ``max_battery_ac_kw`` caps the AC power of charge and of
    # discharge each; ``curtail_write_path`` False fixes curtail at 0;
    # ``grid_charge_write_path`` False charges from PV only.
    max_battery_ac_kw: float | None = None
    curtail_write_path: bool = True
    grid_charge_write_path: bool = True
    # Emergency SoC floor as a fraction of capacity, one value per step; None
    # means none. Values above ``max_soc_frac`` are capped; values below the
    # physical floor have no effect. Where the start SoC cannot reach a floor
    # in time it is capped to the reachable trajectory (never infeasible).
    emergency_floor_frac: tuple[float, ...] | None = None
    # Optional per-step floor used only to size ``recovery_shortfall_kwh``; it
    # never becomes an LP floor (``_applied_floors`` ignores it). None falls
    # back to ``emergency_floor_frac``.
    recovery_floor_frac: tuple[float, ...] | None = None
    # Measured start SoC before the clamp into [min, max] that ``soc0_kwh``
    # carries; used only to size ``recovery_shortfall_kwh``. None (or a
    # non-finite value) falls back to ``soc0_kwh``. Never read by the LP.
    recovery_soc0_kwh: float | None = None
    # Recovery mode when the start is below the minimum SoC: None or one of
    # ``RecoveryMode`` ("normal", "elevated_risk", "outage_imminent"). Normal
    # charges the shortfall in the cheapest quarters of a bounded window;
    # every other value (and None) charges from the earliest reachable step.
    recovery_mode: str | None = None
    # One flag per step: True charges from PV only in that step (grid_charge
    # fixed at 0, so charge_ac <= pv_used). None means no step is restricted.
    pv_only_charge: Sequence[bool] | None = None
    # True (unconfirmed tariffs): no plan may rest on guessed prices. Grid
    # charging is fixed at 0 and export is capped at pv_used per step, so the
    # battery charges from PV only and only PV surplus is exported.
    block_arbitrage: bool = False
    # One flag per step: True gives that step exactly the ``block_arbitrage``
    # treatment (grid charge fixed at 0, ``export <= pv_used``) and no other.
    # ``block_arbitrage=True`` means every step; None means no step.
    block_arbitrage_steps: Sequence[bool] | None = None
    # True while a Live net_export is known to be refused for a persistent
    # reason: only the ``export <= pv_used`` row of ``block_arbitrage`` is added
    # (no battery-to-grid export, PV surplus still leaves, grid charging and the
    # configured ``max_export_kw`` untouched). False leaves the solve unchanged.
    battery_export_blocked: bool = False
    # Grid energy (AC kWh) the LP may charge in total under ``block_arbitrage``
    # to recover an emergency-reserve shortfall (see ``recovery_shortfall_kwh``).
    # 0.0 keeps the block exactly as it was; no effect without the block. It
    # adds no objective term and no price: only a column bound and a cap row.
    recovery_grid_charge_kwh: float = 0.0
    # Where ``terminal`` came from (insight only, ignored by the LP model):
    # conservative_outlook, horizon_tail, horizon_tail_filled, scenario_tail,
    # none_unconfirmed_tariffs or none.
    terminal_basis: str = "none"
    # Insight only: (outlook_mean, outlook_p25, trailing_mean, clamp, binding) of
    # the conservative outlook price; None on every other terminal path.
    terminal_outlook: tuple[float, float, float, float, str] | None = None
    # Insight only: (daytype_proxy, daytype_target, shadow_slope, shadow_reason) of
    # the day-type shadow (option terminal_daytype_shadow); None when off.
    terminal_shadow: tuple[object, ...] | None = None
    # Insight only (ignored by the LP): why the horizon is shorter than asked
    # (none, tariff_prefix_unconfirmed, prices_short, pv_forecast_short,
    # load_forecast_short) and whether day+2 PV fed the plan.
    horizon_limit_reason: str = "none"
    day2_pv_used: bool = False
    # One flag per step: True limits the battery discharge of that step to the
    # house load without the flexible loads (``load_kwh``). Set by the joint
    # builder for the steps where the EV can charge; None (default) adds no row.
    # Only lowers discharge: reserve floors and the inverter cutoff are untouched.
    discharge_house_only_steps: Sequence[bool] | None = None
    # One flag per step: True forbids a hold there (write-budget pre-pass). The
    # battery must cover a token part of the house load (``NO_HOLD_MIN_KWH``,
    # capped at the load), so the quarter is a self-consume quarter. A row on
    # the discharge only: no cost term, and no floor or cutoff is lowered; a
    # quarter the battery cannot serve makes the solve infeasible and the
    # caller keeps its first plan. None (default) adds no row.
    no_hold_steps: Sequence[bool] | None = None
    # All-in import price per step (EUR/kWh, same length as ``steps``): bare
    # price plus every per-kWh component, i.e. what a kWh really costs at the
    # meter. Only read for the joint exclusivity rule: with an EV load in
    # ``loads``, a step whose all-in price is >= 0 may have at most one of
    # {battery charge from the grid, EV charging, boiler heating}. None (default)
    # adds no binaries and no row, so the plan is the plain LP.
    all_in_import_price: Sequence[float] | None = None
    # True lifts the exclusivity of that step (a negative all-in price lifts it
    # by itself, see ``exception_steps``). None (default) lifts nothing more.
    exclusive_relax_steps: Sequence[bool] | None = None
    # True (shadow joint only) orders the boiler ahead of the EV: every boiler
    # heating step is strictly earlier than the first EV charge step. Needs an EV
    # and a boiler load; default False adds no binary and no row. When the
    # ordered problem is infeasible the ordering is dropped (``ordering_relaxed``).
    boiler_before_ev: bool = False


@dataclass(frozen=True)
class RawSolution:
    """Solver output: per-step AC energies (kWh) and DC SoC at the end of each step."""

    status: str
    objective: float
    import_kwh: np.ndarray
    export_kwh: np.ndarray
    charge_ac_kwh: np.ndarray
    discharge_ac_kwh: np.ndarray
    pv_used_kwh: np.ndarray
    soc_kwh: np.ndarray
    end_soc_kwh: float
    # PV curtailed on purpose (needs InverterSpec.curtail_supported) and
    # energy that physically cannot go anywhere (a warning for the planner).
    curtailed_kwh: np.ndarray = field(default_factory=lambda: np.zeros(0))
    forced_spill_kwh: np.ndarray = field(default_factory=lambda: np.zeros(0))
    term_values: dict[str, float] = field(default_factory=dict)
    # Steps with both charge and discharge above 1e-6 kWh in the final plan;
    # empty after the exclusion re-solve (see ``build_and_solve``).
    simultaneous_steps: tuple[int, ...] = ()
    # Diagnosis of the first (relaxed) solve: its simultaneous quarters and
    # objective, filled only when the exclusion re-solve was needed.
    relaxed_simultaneous_steps: tuple[int, ...] = ()
    relaxed_objective: float | None = None
    # Dual of the SoC balance row per step (EUR per kWh of DC energy added
    # at that step). A shadow price of the final LP basis, not a guarantee.
    soc_balance_dual: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # Planned power per load in kW per step, keyed by ``LoadSpec.name``.
    load_kw: dict[str, np.ndarray] = field(default_factory=dict)
    # Raw variable values per load (aligned with ``LoadModule.variables``).
    load_values: dict[str, np.ndarray] = field(default_factory=dict)
    # Physical SoC floor and the applied (capped) emergency floor per step, kWh.
    physical_floor_kwh: float = 0.0
    emergency_floor_kwh: tuple[float, ...] | None = None
    emergency_floor_capped: bool = False
    # Shortfall (kWh) left at the end of the recovery window; 0.0 when the
    # floor is reached or no window applies.
    recovery_slack_kwh: float = 0.0
    # LP cost per load name plus "battery" (EUR); empty without loads. See
    # ``_per_load_costs`` for the allocation rule.
    per_load_eur: dict[str, float] = field(default_factory=dict)
    # Summed slack penalty (EUR) of the columns loads report as penalty columns;
    # kept out of ``per_load_eur`` and of the total (reporting only).
    penalty_eur: float = 0.0
    # Band slack per load (record-only): name -> (total degC-steps, max degC,
    # steps above 1e-6, first step index). Only loads with slack appear.
    slack_c_by_load: dict[str, tuple[float, float, int, int]] = field(
        default_factory=dict
    )
    # Unmet soft comfort energy (kWh) per load name; empty without requirements.
    comfort_slack_kwh: dict[str, float] = field(default_factory=dict)
    # How the joint exclusivity rule was met: "" (no rule or met in full),
    # "ev_need" (the EV hard minimum was dropped to soft first) or "lifted" (the
    # rule itself had to go because even that was infeasible).
    exclusivity_relaxed: str = ""
    # Steps (indices) where the exclusivity row was applied.
    exclusive_steps: tuple[int, ...] = ()
    # True when ``Problem.boiler_before_ev`` was infeasible and was dropped.
    ordering_relaxed: bool = False
    # Negative-all-in steps where the exception was used (two or more of grid
    # charge, EV and boiler share the quarter and that beat the separate plan).
    exception_steps_used: tuple[int, ...] = ()


def _index(problem: Problem) -> dict[str, np.ndarray]:
    """Column indices: 1-D per single block, (segments, steps) for the AC flows."""
    n = problem.steps
    idx = {name: np.arange(i * n, (i + 1) * n) for i, name in enumerate(_BLOCKS)}
    start = len(_BLOCKS) * n
    for name, segs in (
        ("charge_ac", problem.battery.charge_segments(problem.step_h)),
        ("discharge_ac", problem.battery.discharge_segments(problem.step_h)),
    ):
        k = len(segs)
        idx[name] = start + np.arange(k * n).reshape(k, n)
        start += k * n
    idx["terminal"] = np.array([start])  # the epigraph variable v
    start += 1
    # Load columns come last, so the base column order never shifts. They are
    # keyed by load name (``load:<name>``); read results by name, not position.
    for load in problem.loads:
        k = len(load.variables(n))
        idx[_load_key(load)] = start + np.arange(k)
        start += k
    idx["recovery_slack"] = np.array([start])  # soft-floor slack, fixed 0 if unused
    start += 1
    idx["comfort_slack"] = start + np.arange(len(problem.comfort))
    start += len(problem.comfort)
    # Battery-sourced export excess; only present when a margin is set, so the
    # default column layout is unchanged.
    idx["export_batt"] = start + np.arange(n if _export_margins(problem).any() else 0)
    return idx


def _export_margins(problem: Problem) -> np.ndarray:
    """Per-step export margin (EUR/kWh) as a length-``steps`` array."""
    m = problem.export_margin_eur_kwh
    if isinstance(m, int | float):
        return np.full(problem.steps, float(m))
    return np.asarray(m, dtype=float)


def _load_key(load: LoadModule) -> str:
    return f"load:{load.spec.name}"


def _load_coeffs(load: LoadModule, n: int) -> np.ndarray:
    """Per-variable energy coefficients (kWh per unit), shape (variables, steps).

    ``contribution_kwh`` is linear in the load's variables, so unit vectors
    give the coefficient of each variable in each step's energy balance.
    """
    k = len(load.variables(n))
    out = np.zeros((k, n))
    for j in range(k):
        unit = [0.0] * k
        unit[j] = 1.0
        out[j] = np.asarray(load.contribution_kwh(unit), dtype=float)
    return out


def _total(index: dict[str, np.ndarray]) -> int:
    return int(max(a.max() for a in index.values() if a.size)) + 1


def _recovery_open(problem: Problem) -> bool:
    """True when a reserve shortfall may be recovered by grid charging.

    Independent of the unconfirmed-tariff block: the block only caps the grid
    energy of its blocked steps (see ``recovery_grid_charge_kwh``).
    """
    return (
        problem.recovery_grid_charge_kwh > 0
        and problem.allow_grid_charging
        and problem.grid_charge_write_path
    )


def _blocked(problem: Problem, t: int) -> bool:
    """True when arbitrage is blocked in step ``t`` (global flag or step mask)."""
    steps = problem.block_arbitrage_steps
    return problem.block_arbitrage or (steps is not None and bool(steps[t]))


def _any_blocked(problem: Problem) -> bool:
    steps = problem.block_arbitrage_steps
    return problem.block_arbitrage or (steps is not None and any(steps))


def _grid_charging(problem: Problem, t: int) -> bool:
    """True when the LP may grid-charge in step ``t`` (before ``pv_only_charge``)."""
    if not (problem.allow_grid_charging and problem.grid_charge_write_path):
        return False
    return not _blocked(problem, t) or _recovery_open(problem)


def recovery_shortfall_kwh(problem: Problem) -> float:
    """Reserve shortfall (kWh) at step 0 that grid charging may recover.

    Only with grid charging allowed and a proven write path, else 0.0; no
    tariff block is needed. Derived from the floor and the start SoC (the
    lower of ``soc0_kwh`` and a finite ``recovery_soc0_kwh``), never from a
    price.
    """
    frac = (
        problem.recovery_floor_frac
        if problem.recovery_floor_frac is not None
        else problem.emergency_floor_frac
    )
    if (
        not frac
        or not problem.allow_grid_charging
        or not problem.grid_charge_write_path
    ):
        return 0.0
    b = problem.battery
    cap = b.capacity_kwh
    want = min(max(float(frac[0]), 0.0) * cap, cap * b.max_soc_frac)
    soc = float(problem.soc0_kwh)
    measured = problem.recovery_soc0_kwh
    if measured is not None and math.isfinite(measured):
        soc = min(soc, float(measured))
    return reserve_shortfall_kwh(want, soc, cap)


def _recovery_step_room(
    problem: Problem,
    t: int,
    import_cap: float,
    budget: float,
    step_grid_ok: list[bool],
    flagged: list[bool],
) -> tuple[float, float]:
    """``(pv_t, ac_room)``: AC energy step ``t`` can send to the charger.

    PV plus the grid import the step may use (the import cap, the blocked-tariff
    budget), net of the house load.
    """
    grid = 0.0
    if step_grid_ok[t] and not flagged[t]:
        grid = import_cap
        if _blocked(problem, t):
            grid = min(grid, budget)
    pv_t = max(float(problem.pv_kwh[t]), 0.0)
    return pv_t, max(0.0, pv_t + grid - float(problem.load_kwh[t]))


def _imminent_charge_floor(
    problem: Problem,
    ub: np.ndarray,
    lb: np.ndarray,
    idx: dict,
    csegs: list,
    zeroed: frozenset | set,
    floors: tuple[float, ...] | None,
    step_grid_ok: list[bool],
    flagged: list[bool],
    load_coeffs: list,
    t_end: int,
) -> list[float]:
    """Per-step AC charge the ``outage_imminent`` mode forces up to ``t_end``.

    Maximum safe power, whatever the price: per step the lower of the charger
    column bounds and the room left by the import cap net of load. The sum is
    capped at the shortfall to the floor at ``t_end``, so it never overshoots
    and the bound stays reachable (the slack path covers the rest).
    """
    b = problem.battery
    soc_lo = b.capacity_kwh * b.min_soc_frac
    target = floors[t_end] if floors is not None else soc_lo
    import_cap = (
        float("inf")
        if problem.max_import_kw is None
        else problem.max_import_kw * problem.step_h
    )
    budget = (
        float(problem.recovery_grid_charge_kwh)
        if _any_blocked(problem)
        else float("inf")
    )
    reach = float(problem.soc0_kwh)
    out = [0.0] * problem.steps
    for t in range(t_end + 1):
        pv_t, room = _recovery_step_room(
            problem, t, import_cap, budget, step_grid_ok, flagged
        )
        forced = sum(
            float(coef[j, t]) * float(lb[c])
            for mod, coef in zip(problem.loads, load_coeffs, strict=True)
            for j, c in enumerate(idx[_load_key(mod)])
        )
        room = max(0.0, room - forced)
        need_dc = max(0.0, target - (reach - b.standby_kw * problem.step_h))
        ac = gain = 0.0
        if ("charge_ac", t) not in zeroed:
            for k, seg in enumerate(csegs):
                take = min(float(ub[idx["charge_ac"][k, t]]), room - ac)
                take = max(0.0, min(take, (need_dc - gain) / seg.eta_charge))
                ac += take
                gain += take * seg.eta_charge
        out[t] = ac if ac > 1e-9 else 0.0
        if _blocked(problem, t):
            budget = max(0.0, budget - max(0.0, ac - pv_t))
        reach = min(
            b.capacity_kwh * b.max_soc_frac,
            reach + gain - b.standby_kw * problem.step_h,
        )
    return out


def _recovery_window_end(
    problem: Problem,
    ub: np.ndarray,
    idx: dict,
    csegs: list,
    zeroed: frozenset | set,
    floors: tuple[float, ...] | None,
    step_grid_ok: list[bool],
    flagged: list[bool],
) -> int:
    """First step whose max-charge reach from ``soc0_kwh`` meets its floor.

    Conservative (net of load and standby) so later hard floors stay reachable.
    Returns the last step when no step reaches its floor.
    """
    b = problem.battery
    soc_lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    import_cap = (
        float("inf")
        if problem.max_import_kw is None
        else problem.max_import_kw * problem.step_h
    )
    budget = (
        float(problem.recovery_grid_charge_kwh)
        if _any_blocked(problem)
        else float("inf")
    )
    reach = float(problem.soc0_kwh)
    for t in range(problem.steps):
        pv_t, ac_left = _recovery_step_room(
            problem, t, import_cap, budget, step_grid_ok, flagged
        )
        used = ac_left
        gain = 0.0
        if ("charge_ac", t) not in zeroed:
            for k, seg in enumerate(csegs):
                take = min(float(ub[idx["charge_ac"][k, t]]), ac_left)
                gain += take * seg.eta_charge
                ac_left -= take
        if _blocked(problem, t):
            budget = max(0.0, budget - max(0.0, used - ac_left - pv_t))
        reach = min(hi, reach + gain - b.standby_kw * problem.step_h)
        floor_t = floors[t] if floors is not None else soc_lo
        if reach >= floor_t - 1e-9:
            return t
    return problem.steps - 1


def _applied_floors(
    problem: Problem,
    ub: np.ndarray,
    idx: dict,
    csegs: list,
    zeroed: frozenset | set,
) -> tuple[tuple[float, ...] | None, bool]:
    """Per-step emergency floor in kWh, capped to the reachable SoC.

    Conservative forward pass: ``reach[0]`` is the start SoC and
    ``reach[t+1]`` adds the most DC energy step ``t`` can charge (the column
    upper bounds the model uses, PV-limited when grid charging is off).
    The floor of step ``t`` is ``max(physical, min(floor, reach[t]))``. A floor
    above the start SoC by no more than the shared shortfall tolerance is held
    at the start SoC, so a sub-tolerance gap forces no charge.
    """
    frac = problem.emergency_floor_frac
    if frac is None or not any(f > 0 for f in frac):
        return None, False
    b = problem.battery
    lo, hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    # Under the block the grid may add at most the recovery budget in total,
    # counted over the blocked steps only; unblocked steps are not capped.
    budget = (
        float(problem.recovery_grid_charge_kwh)
        if _any_blocked(problem)
        else float("inf")
    )
    pv_only = problem.pv_only_charge
    reach = float(problem.soc0_kwh)
    soc0 = reach
    out: list[float] = []
    capped = False
    for t in range(problem.steps):
        want = min(max(float(frac[t]), 0.0) * b.capacity_kwh, hi)
        if want > soc0 and reserve_shortfall_kwh(want, soc0, b.capacity_kwh) == 0.0:
            # A start gap inside the shared shortfall tolerance is rounding,
            # not a shortfall: do not force a charge to close it.
            want = soc0
        applied = max(lo, min(want, reach))
        capped = capped or applied < want - 1e-9
        out.append(applied)
        # Without grid charging, charge_ac <= pv_used <= pv.
        # A pv_only_charge step is limited the same way.
        step_grid = _grid_charging(problem, t) and not (
            pv_only is not None and pv_only[t]
        )
        blocked_t = _blocked(problem, t)
        pv_t = max(float(problem.pv_kwh[t]), 0.0)
        if not step_grid:
            ac_left = pv_t
        else:
            ac_left = pv_t + (budget if blocked_t else float("inf"))
        ac_start = ac_left
        gain = 0.0
        if ("charge_ac", t) not in zeroed:
            for k, seg in enumerate(csegs):
                take = min(float(ub[idx["charge_ac"][k, t]]), ac_left)
                gain += take * seg.eta_charge
                ac_left -= take
        if step_grid and blocked_t:
            budget = max(0.0, budget - max(0.0, ac_start - ac_left - pv_t))
        reach = min(hi, reach + gain)
    return tuple(out), capped


def _validate_step_bounds(n: int, step_bounds: Mapping[int, StepFlowBounds]) -> None:
    for t, sb in step_bounds.items():
        if isinstance(t, bool) or not isinstance(t, int) or not 0 <= t < n:
            raise ValueError(f"step_bounds step {t!r} must be an int in [0, {n})")
        for name in ("charge_ac_kwh", "discharge_ac_kwh"):
            rng = getattr(sb, name)
            if rng is None:
                continue
            lo, hi = rng
            if not (math.isfinite(lo) and math.isfinite(hi) and 0.0 <= lo <= hi):
                raise ValueError(
                    f"step_bounds[{t}].{name} must be finite with 0 <= lb <= ub"
                )


def _validate(problem: Problem) -> None:
    n = problem.steps
    if n <= 0 or problem.step_h <= 0:
        raise ValueError("steps and step_h must be > 0")
    for name in ("import_price", "export_price", "load_kwh", "pv_kwh"):
        if len(getattr(problem, name)) != n:
            raise ValueError(f"{name} must have length {n}")
    for name in ("all_in_import_price", "exclusive_relax_steps"):
        seq = getattr(problem, name)
        if seq is not None and len(seq) != n:
            raise ValueError(f"{name} must have length {n}")
    if problem.all_in_import_price is not None and not all(
        math.isfinite(float(v)) for v in problem.all_in_import_price
    ):
        raise ValueError("all_in_import_price must be finite")
    for k, (i, e) in enumerate(
        zip(problem.import_price, problem.export_price, strict=True)
    ):
        if i < e - _PRICE_ORDER_TOL:
            raise ValueError(
                f"import_price must be >= export_price at every step (step {k})"
            )
    if problem.max_export_kw is not None and not problem.max_export_kw >= 0:
        raise ValueError("max_export_kw must be >= 0 or None")
    if problem.max_import_kw is not None and not (
        math.isfinite(problem.max_import_kw) and problem.max_import_kw >= 0
    ):
        raise ValueError("max_import_kw must be finite and >= 0 or None")
    if problem.max_battery_ac_kw is not None and not problem.max_battery_ac_kw >= 0:
        raise ValueError("max_battery_ac_kw must be >= 0 or None")
    b = problem.battery
    hi = b.capacity_kwh * b.max_soc_frac
    # A start below the minimum SoC is allowed: the LP recovers to the floor.
    if not 0.0 <= problem.soc0_kwh <= hi + 1e-9:
        raise ValueError(f"soc0_kwh must lie within [0, {hi}]")
    if not problem.hurdle_eur_kwh >= 0:
        raise ValueError("hurdle_eur_kwh must be >= 0")
    if not (
        math.isfinite(problem.hold_threshold_eur_kwh)
        and problem.hold_threshold_eur_kwh >= 0
    ):
        raise ValueError("hold_threshold_eur_kwh must be finite and >= 0")
    em = problem.export_margin_eur_kwh
    if isinstance(em, int | float) and not isinstance(em, bool):
        em_values = [float(em)]
    elif isinstance(em, bool | str | bytes):
        raise ValueError("export_margin_eur_kwh must be a float or a sequence")
    else:
        em_values = [float(v) for v in em]
        if len(em_values) != n:
            raise ValueError(f"export_margin_eur_kwh must have length {n}")
    if not all(math.isfinite(v) and v >= 0 for v in em_values):
        raise ValueError("export_margin_eur_kwh must be finite and >= 0")
    if problem.emergency_floor_frac is not None and (
        len(problem.emergency_floor_frac) != n
    ):
        raise ValueError(f"emergency_floor_frac must have length {n}")
    if problem.recovery_floor_frac is not None and (
        len(problem.recovery_floor_frac) != n
    ):
        raise ValueError(f"recovery_floor_frac must have length {n}")
    if problem.recovery_mode is not None and (
        problem.recovery_mode not in _RECOVERY_MODES
    ):
        raise ValueError(f"unknown recovery_mode {problem.recovery_mode!r}")
    if problem.pv_only_charge is not None and len(problem.pv_only_charge) != n:
        raise ValueError(f"pv_only_charge must have length {n}")
    if (
        problem.block_arbitrage_steps is not None
        and len(problem.block_arbitrage_steps) != n
    ):
        raise ValueError(f"block_arbitrage_steps must have length {n}")
    t = problem.terminal
    if t is not None and abs(t.usable_kwh - b.usable_kwh) > 1e-9:
        raise ValueError("terminal.usable_kwh must equal battery.usable_kwh")
    names: set[str] = set()
    for load in problem.loads:
        name = load.spec.name
        if name in names:
            raise ValueError(f"duplicate load name {name!r}")
        names.add(name)
        if load.spec.steps != n:
            raise ValueError(f"load {name!r} has {load.spec.steps} steps, need {n}")
        if abs(load.spec.step_hours - problem.step_h) > 1e-12:
            raise ValueError(f"load {name!r} step_hours must equal step_h")
        k = len(load.variables(n))
        if k != len(load.bounds(n)):
            raise ValueError(f"load {name!r}: variables and bounds differ in length")
        if len(load.contribution_kwh([0.0] * k)) != n:
            raise ValueError(f"load {name!r}: contribution must have length {n}")
    _validate_phases_and_comfort(problem, names)


def _validate_phases_and_comfort(problem: Problem, names: set[str]) -> None:
    n = problem.steps
    limits = problem.phase_limit_kw
    if limits is not None:
        if not len(limits):
            raise ValueError("phase_limit_kw must not be empty")
        if not all(math.isfinite(v) and v >= 0 for v in limits):
            raise ValueError("phase_limit_kw values must be finite and >= 0")
        base = problem.phase_base_kw
        if base is not None:
            if len(base) != len(limits) or any(len(row) != n for row in base):
                raise ValueError(f"phase_base_kw must have shape ({len(limits)}, {n})")
            if not all(math.isfinite(v) and v >= 0 for row in base for v in row):
                raise ValueError("phase_base_kw values must be finite and >= 0")
        for name, phases in (problem.load_phases or {}).items():
            if name not in names:
                raise ValueError(f"load_phases names unknown load {name!r}")
            if not phases or any(
                isinstance(p, bool)
                or not isinstance(p, int)
                or not 0 <= p < len(limits)
                for p in phases
            ):
                raise ValueError(f"load_phases[{name!r}] must list valid phases")
    for req in problem.comfort:
        if req.load not in names:
            raise ValueError(f"comfort names unknown load {req.load!r}")
        if not 1 <= req.end_step <= n:
            raise ValueError(f"comfort end_step must lie within [1, {n}]")
        for label, v in (
            ("hard_min_kwh", req.hard_min_kwh),
            ("soft_min_kwh", req.soft_min_kwh),
            ("slack_eur_per_kwh", req.slack_eur_per_kwh),
        ):
            if not (math.isfinite(v) and v >= 0):
                raise ValueError(f"comfort {label} must be finite and >= 0")


def _objective(problem: Problem, index: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Named full-length cost vectors; the LP cost is their sum."""
    total = _total(index)
    imp = np.zeros(total)
    exp = np.zeros(total)
    wear = np.zeros(total)
    spill = np.zeros(total)
    spill[index["spill"]] = SPILL_PENALTY_EUR_KWH
    margin = np.zeros(total)
    margin[index["grid_charge"]] = problem.hurdle_eur_kwh
    hold_threshold = np.zeros(total)
    hold_threshold[index["charge_ac"]] = problem.hold_threshold_eur_kwh
    if problem.grid_margin_single_count:
        hold_threshold[index["grid_charge"]] -= problem.hold_threshold_eur_kwh
    terminal = np.zeros(total)
    if problem.terminal is not None:
        terminal[index["terminal"]] = -1.0
    export_margin = np.zeros(total)
    if index["export_batt"].size:
        export_margin[index["export_batt"]] = _export_margins(problem)
    imp[index["import"]] = np.asarray(problem.import_price, dtype=float)
    exp[index["export"]] = -np.asarray(problem.export_price, dtype=float)
    segs = problem.battery.discharge_segments(problem.step_h)
    for k, seg in enumerate(segs):
        wear[index["discharge_ac"][k]] = (
            problem.battery.wear_eur_per_dc_kwh / seg.eta_discharge
        )
    return {
        "import": imp,
        "export": exp,
        "wear": wear,
        "spill": spill,
        "margin": margin,
        "export_margin": export_margin,
        "hold_threshold": hold_threshold,
        "terminal": terminal,
    }


def _penalty_offsets(load: LoadModule, n_cols: int) -> list[int]:
    """Column offsets within ``load`` that it reports as penalty columns."""
    fn = getattr(load, "penalty_columns", None)
    if fn is None:
        return []
    return [int(c) for c in fn(load.steps) if 0 <= int(c) < n_cols]


def _non_penalty_offsets(load: LoadModule, n_cols: int) -> np.ndarray:
    pen = set(_penalty_offsets(load, n_cols))
    return np.asarray([c for c in range(n_cols) if c not in pen], dtype=int)


def _slack_by_load(
    problem: Problem, idx: dict, x: np.ndarray
) -> dict[str, tuple[float, float, int, int]]:
    """Per load the slack columns in their own unit (degC), record-only."""
    out: dict[str, tuple[float, float, int, int]] = {}
    for load in problem.loads:
        cols = idx[_load_key(load)]
        pen = _penalty_offsets(load, len(cols))
        if not pen:
            continue
        v = np.asarray(x[cols[pen]], dtype=float)
        hit = np.flatnonzero(v > 1e-6)
        if hit.size:
            out[load.spec.name] = (
                float(v.sum()),
                float(v.max()),
                int(hit.size),
                int(hit[0]),
            )
    return out


def _penalty_total(
    problem: Problem, idx: dict, x: np.ndarray, cost: np.ndarray
) -> float:
    """Summed slack penalty (EUR) over the penalty columns of every load."""
    total = 0.0
    for load in problem.loads:
        cols = idx[_load_key(load)]
        pen = _penalty_offsets(load, len(cols))
        if pen:
            sel = cols[pen]
            total += float(cost[sel] @ x[sel])
    return total


def _per_load_costs(
    problem: Problem,
    idx: dict,
    x: np.ndarray,
    terms: dict[str, np.ndarray],
    cost: np.ndarray,
) -> dict[str, float]:
    """LP cost per load name and for the battery; empty without loads.

    A load gets its own column cost (price penalties) and its comfort-slack
    penalty, plus its pro-rata share of the grid import cost per step (its
    draw over the AC supply import + PV used + battery discharge, priced at
    the quarter price). The battery gets the same import share for its
    charging plus wear, grid-charge margin and terminal value. Export revenue
    and the rest of the import stay with the house (the remainder in
    ``PlanResult``).
    """
    if not problem.loads:
        return {}
    imp = x[idx["import"]]
    supply = imp + x[idx["pv_used"]] + x[idx["discharge_ac"]].sum(axis=0)
    safe = np.where(supply > 1e-9, supply, 1.0)
    import_cost = imp * np.asarray(problem.import_price, dtype=float)

    def share(draw: np.ndarray) -> float:
        frac = np.clip(np.where(supply > 1e-9, draw / safe, 0.0), 0.0, 1.0)
        return float(frac @ import_cost)

    out: dict[str, float] = {}
    for load in problem.loads:
        cols = idx[_load_key(load)]
        draw = np.maximum(
            np.asarray(load.contribution_kwh(list(x[cols])), dtype=float), 0.0
        )
        keep = _non_penalty_offsets(load, len(cols))
        out[load.spec.name] = float(cost[cols[keep]] @ x[cols[keep]]) + share(draw)
    for k, req in enumerate(problem.comfort):
        if req.load in out:
            out[req.load] += float(req.slack_eur_per_kwh * x[idx["comfort_slack"][k]])
    out["battery"] = (
        share(x[idx["charge_ac"]].sum(axis=0))
        + float(terms["wear"] @ x)
        + float(terms["margin"] @ x)
        + float(terms["terminal"] @ x)
    )
    return out


def _add_single_count_bounds(h, idx: dict, t: int, ccols: list) -> None:
    """``grid_charge <= charge_ac`` and ``grid_charge <= import`` for step t.

    Only added with ``Problem.grid_margin_single_count``: the objective patch
    gives ``grid_charge`` a negative net cost, so it needs upper bounds. The
    import bound keeps PV-charged energy from being booked as grid charging.
    """
    import highspy

    inf = highspy.kHighsInf
    g = int(idx["grid_charge"][t])
    h.addRow(-inf, 0.0, 1 + len(ccols), [g, *ccols], [1.0] + [-1.0] * len(ccols))
    h.addRow(-inf, 0.0, 2, [g, int(idx["import"][t])], [1.0, -1.0])


def _add_phase_rows(h, problem: Problem, idx: dict, load_coeffs: list) -> None:
    """Per phase and step: load power + household base load <= phase limit."""
    limits = problem.phase_limit_kw
    if limits is None:
        return
    n, dt = problem.steps, problem.step_h
    base_all = np.asarray(problem.load_kwh, dtype=float) / dt
    phases_of = problem.load_phases or {}
    for p, limit in enumerate(limits):
        if problem.phase_base_kw is None:
            base = base_all
        else:
            base = np.asarray(problem.phase_base_kw[p], dtype=float)
        for t in range(n):
            cols: list[int] = []
            vals: list[float] = []
            for mod, coef in zip(problem.loads, load_coeffs, strict=True):
                on = phases_of.get(mod.spec.name)
                if on is None:
                    share = 1.0
                elif p in on:
                    share = 1.0 / len(set(on))
                else:
                    continue
                for j, c in enumerate(idx[_load_key(mod)]):
                    if coef[j, t] != 0.0:
                        cols.append(int(c))
                        vals.append(float(coef[j, t]) / dt * share)
            if cols:
                room = max(0.0, float(limit) - float(base[t]))
                h.addRow(-float("inf"), room, len(cols), cols, vals)


def _add_comfort_rows(h, problem: Problem, idx: dict, load_coeffs: list) -> None:
    """Hard energy floors and soft ones with a priced slack column."""
    by_name = {
        mod.spec.name: (mod, coef)
        for mod, coef in zip(problem.loads, load_coeffs, strict=True)
    }
    for k, req in enumerate(problem.comfort):
        mod, coef = by_name[req.load]
        weights = coef[:, : req.end_step].sum(axis=1)
        cols = [
            int(c)
            for c, w in zip(idx[_load_key(mod)], weights, strict=True)
            if w != 0.0
        ]
        vals = [float(w) for w in weights if w != 0.0]
        if req.hard_min_kwh > 0:
            h.addRow(req.hard_min_kwh, float("inf"), len(cols), cols, vals)
        if req.soft_min_kwh > 0:
            h.addRow(
                req.soft_min_kwh,
                float("inf"),
                len(cols) + 1,
                [*cols, int(idx["comfort_slack"][k])],
                [*vals, 1.0],
            )


def _model_status(h) -> str:
    return h.modelStatusToString(h.getModelStatus())


def _exclusive_kinds(problem: Problem) -> tuple[int | None, int | None]:
    """Positions in ``problem.loads`` of the EV and the boiler (None if absent)."""
    from ..assets.boiler_buffer import BoilerBufferLoad
    from ..assets.ev import EvCharger

    ev = boiler = None
    for k, load in enumerate(problem.loads):
        if isinstance(load, EvCharger) and ev is None:
            ev = k
        elif isinstance(load, BoilerBufferLoad) and boiler is None:
            boiler = k
    return ev, boiler


def exclusive_steps(problem: Problem) -> tuple[int, ...]:
    """Steps where grid charge, EV and boiler exclude each other.

    Needs ``all_in_import_price`` and an EV load; a step is in when its all-in
    price is >= 0, the EV may charge there and it is not relaxed by
    ``exclusive_relax_steps``.
    """
    prices = problem.all_in_import_price
    if prices is None or _exclusive_kinds(problem)[0] is None:
        return ()
    relax = problem.exclusive_relax_steps
    ev = problem.loads[_exclusive_kinds(problem)[0]]
    allowed = ev.spec.allowed
    return tuple(
        t
        for t in range(problem.steps)
        if float(prices[t]) >= 0.0
        and not (relax is not None and t < len(relax) and relax[t])
        and t < len(allowed)
        and allowed[t]
    )


def exception_steps(problem: Problem) -> tuple[int, ...]:
    """Steps released from the exclusivity by a negative ALL-IN import price.

    Only where the ban would otherwise apply (EV load present and allowed). A
    negative bare price with a positive all-in price never gets here: the field
    holds the all-in price, so the ban stays.
    """
    prices = problem.all_in_import_price
    ev_k = _exclusive_kinds(problem)[0]
    if prices is None or ev_k is None:
        return ()
    allowed = problem.loads[ev_k].spec.allowed
    return tuple(
        t
        for t in range(problem.steps)
        if float(prices[t]) < 0.0 and t < len(allowed) and allowed[t]
    )


def _add_exception_import_rows(
    h, problem: Problem, idx: dict, load_coeffs: list
) -> None:
    """Negative-price quarters: devices + household stay within the import limit.

    Per released step: grid charge + EV + boiler energy <= ``max_import_kw`` x
    step minus the household load (floored at 0 so the row stays feasible). The
    phase rows of ``_add_phase_rows`` apply on top. No row without a limit.
    """
    if problem.max_import_kw is None:
        return
    cap = problem.max_import_kw * problem.step_h
    ev_k, boiler_k = _exclusive_kinds(problem)
    for t in exception_steps(problem):
        cols = [int(idx["grid_charge"][t])]
        vals = [1.0]
        for k in (ev_k, boiler_k):
            if k is None:
                continue
            mod, coef = problem.loads[k], load_coeffs[k]
            for j, c in enumerate(idx[_load_key(mod)]):
                if coef[j, t] != 0.0:
                    cols.append(int(c))
                    vals.append(float(coef[j, t]))
        room = max(cap - float(problem.load_kwh[t]), 0.0)
        h.addRow(-float("inf"), room, len(cols), cols, vals)


def _simultaneous_exception_steps(
    problem: Problem, raw: RawSolution
) -> tuple[int, ...]:
    """Released steps where two or more of grid charge, EV and boiler run."""
    steps = exception_steps(problem)
    if not steps:
        return ()
    ev_k, boiler_k = _exclusive_kinds(problem)
    out = []
    for t in steps:
        grid = float(raw.charge_ac_kwh[t] - raw.pv_used_kwh[t]) > 1e-5
        count = int(grid)
        for k in (ev_k, boiler_k):
            if k is not None:
                kw = raw.load_kw[problem.loads[k].spec.name]
                count += int(float(kw[t]) > 1e-5)
        if count >= 2:
            out.append(t)
    return tuple(out)


def ordering_active(problem: Problem) -> bool:
    """True when the boiler-before-EV ordering applies (flag, EV and boiler)."""
    if not problem.boiler_before_ev:
        return False
    ev_k, boiler_k = _exclusive_kinds(problem)
    return ev_k is not None and boiler_k is not None


def _boiler_band_slack(problem: Problem, raw: RawSolution) -> float:
    """Summed comfort-band slack (degrees) of the boiler in ``raw``."""
    boiler_k = _exclusive_kinds(problem)[1]
    if boiler_k is None:
        return 0.0
    load = problem.loads[boiler_k]
    values = raw.load_values.get(load.spec.name)
    if values is None:
        return 0.0
    return float(sum(values[c] for c in load.penalty_columns(load.steps)))


def _add_ordering_rows(
    h, problem: Problem, idx: dict, load_coeffs: list, ub: np.ndarray, base: int
) -> list[int]:
    """Monotone binary ``ev_started[t]`` per step and the rows that order the loads.

    ``ev_flow[t] <= M * started[t]``, ``started[t-1] <= started[t]`` and
    ``boiler_flow[t] <= M * (1 - started[t])``: no boiler energy in or after the
    first EV quarter. Returns the binary columns.
    """
    ev_k, boiler_k = _exclusive_kinds(problem)
    inf = float("inf")
    cols_bin = [base + t for t in range(problem.steps)]

    def flow(k: int, t: int) -> tuple[list[int], list[float], float]:
        mod, coef = problem.loads[k], load_coeffs[k]
        cols = [int(c) for j, c in enumerate(idx[_load_key(mod)]) if coef[j, t] != 0.0]
        vals = [float(coef[j, t]) for j in range(coef.shape[0]) if coef[j, t] != 0.0]
        big = sum(max(v, 0.0) * float(ub[c]) for c, v in zip(cols, vals, strict=True))
        if not math.isfinite(big) or big <= 0.0:
            big = 1e3
        return cols, vals, big

    for t in range(problem.steps):
        y = cols_bin[t]
        cols, vals, big = flow(ev_k, t)
        if cols:
            h.addRow(-inf, 0.0, len(cols) + 1, [*cols, y], [*vals, -big])
        cols, vals, big = flow(boiler_k, t)
        if cols:
            h.addRow(-inf, big, len(cols) + 1, [*cols, y], [*vals, big])
        if t > 0:
            h.addRow(-inf, 0.0, 2, [cols_bin[t - 1], y], [1.0, -1.0])
    return cols_bin


def _add_exclusive_rows(
    h, problem: Problem, idx: dict, load_coeffs: list, ub: np.ndarray, base: int
) -> tuple[list[int], list[int]]:
    """Binaries ``y_grid, y_ev, y_boiler`` per exclusive step plus their rows.

    Returns the binary columns and the steps. Big-M is each flow's own bound.
    """
    steps = exclusive_steps(problem)
    ev_k, boiler_k = _exclusive_kinds(problem)
    inf = float("inf")
    cols_bin: list[int] = []
    for t in steps:
        flows: list[tuple[list[int], list[float]]] = []
        # grid charge: charge beyond what PV supplies (as in ``grid_charge``)
        ccols = [int(c) for c in idx["charge_ac"][:, t]]
        flows.append(([*ccols, int(idx["pv_used"][t])], [1.0] * len(ccols) + [-1.0]))
        for k in (ev_k, boiler_k):
            if k is None:
                continue
            mod, coef = problem.loads[k], load_coeffs[k]
            cols = [
                int(c) for j, c in enumerate(idx[_load_key(mod)]) if coef[j, t] != 0.0
            ]
            vals = [
                float(coef[j, t]) for j in range(coef.shape[0]) if coef[j, t] != 0.0
            ]
            flows.append((cols, vals))
        ys = []
        for cols, vals in flows:
            big = sum(
                max(v, 0.0) * float(ub[c]) for c, v in zip(cols, vals, strict=True)
            )
            if not math.isfinite(big) or big <= 0.0:
                big = 1e3
            y = base + len(cols_bin)
            cols_bin.append(y)
            ys.append(y)
            h.addRow(-inf, 0.0, len(cols) + 1, [*cols, y], [*vals, -big])
        h.addRow(-inf, 1.0, len(ys), ys, [1.0] * len(ys))
    return cols_bin, list(steps)


_ROW_CAP_ROUNDS = 6
_ROW_CAP_TOL_KWH = 1e-6


def _row_cap_violations(
    problem: Problem, raw: RawSolution
) -> dict[int, tuple[float | None, float | None]]:
    """Per step the ``(charge, discharge)`` AC kWh cap its expected SoC implies.

    Only steps whose planned flow exceeds the cap of the band of the SoC the step
    starts at (``problem.soc0_kwh`` or the previous step's end SoC) are listed.
    """
    b, dt = problem.battery, problem.step_h
    out: dict[int, tuple[float | None, float | None]] = {}
    for t in range(problem.steps):
        start = problem.soc0_kwh if t == 0 else float(raw.soc_kwh[t - 1])
        pct = 100.0 * start / b.capacity_kwh
        caps: list[float | None] = []
        for bands, flow in (
            (b.charge_row_cap_bands, raw.charge_ac_kwh),
            (b.discharge_row_cap_bands, raw.discharge_ac_kwh),
        ):
            kw = row_cap_kw(bands, pct) if bands else None
            cap = None if kw is None else kw * dt
            caps.append(
                cap if cap is not None and flow[t] > cap + _ROW_CAP_TOL_KWH else None
            )
        if caps[0] is not None or caps[1] is not None:
            out[t] = (caps[0], caps[1])
    return out


def _tighten(
    bounds: dict[int, StepFlowBounds],
    t: int,
    charge: float | None,
    discharge: float | None,
) -> None:
    """Lower the upper bound of step ``t`` to the given caps (never raises it)."""
    old = bounds.get(t) or StepFlowBounds()
    merged: list[tuple[float, float] | None] = []
    for rng, cap in ((old.charge_ac_kwh, charge), (old.discharge_ac_kwh, discharge)):
        if cap is None:
            merged.append(rng)
        elif rng is None:
            merged.append((0.0, cap))
        else:
            hi = min(rng[1], cap)
            merged.append((min(rng[0], hi), hi))
    bounds[t] = StepFlowBounds(merged[0], merged[1])


def build_and_solve(
    problem: Problem,
    *,
    time_limit_s: float | None = None,
    step_bounds: Mapping[int, StepFlowBounds] = {},
    _zeroed: frozenset[tuple[str, int]] = frozenset(),
) -> RawSolution:
    """Solve the problem, with optional per-row power caps on the expected SoC.

    Without ``charge_row_cap_bands`` / ``discharge_row_cap_bands`` on the battery
    this is exactly ``_build_and_solve_base``. With them the plan is re-solved
    (``_ROW_CAP_ROUNDS`` rounds at most) with the per-step energy bound lowered on
    every step whose flow exceeds the cap of the band of its expected start SoC;
    energy above the cap moves to another quarter or lapses. A re-solve that
    fails keeps the last feasible plan.
    """
    kw = {"time_limit_s": time_limit_s, "_zeroed": _zeroed}
    raw = _build_and_solve_base(problem, step_bounds=step_bounds, **kw)
    b = problem.battery
    if not (b.charge_row_cap_bands or b.discharge_row_cap_bands):
        return raw
    bounds = dict(step_bounds)
    for _ in range(_ROW_CAP_ROUNDS):
        found = _row_cap_violations(problem, raw)
        if not found:
            break
        for t, (c, d) in found.items():
            _tighten(bounds, t, c, d)
        try:
            raw = _build_and_solve_base(problem, step_bounds=bounds, **kw)
        except SolveTimeout:
            raise
        except SolveError:
            break
    return raw


def _build_and_solve_base(
    problem: Problem,
    *,
    time_limit_s: float | None = None,
    step_bounds: Mapping[int, StepFlowBounds] = {},
    _zeroed: frozenset[tuple[str, int]] = frozenset(),
) -> RawSolution:
    """Solve the problem; a negative-all-in exception must beat the separate plan.

    Quarters with an all-in import price < 0 are released from the exclusivity
    (``exception_steps``); the LP then prices import, charge losses and wear and
    may let two of grid charge, EV and boiler share such a quarter. When the
    solution does, the same problem is solved once more with the ban on every
    quarter and that separate plan is kept unless the exception is strictly
    cheaper. Without a negative step this is ``_solve_exclusive``.
    """
    raw = _solve_exclusive(
        problem, time_limit_s=time_limit_s, step_bounds=step_bounds, _zeroed=_zeroed
    )
    used = _simultaneous_exception_steps(problem, raw)
    if not used or raw.exclusivity_relaxed == "lifted":
        return raw
    banned = replace(
        problem,
        all_in_import_price=[max(float(p), 0.0) for p in problem.all_in_import_price],
    )
    try:
        separate = _solve_exclusive(
            banned, time_limit_s=time_limit_s, step_bounds=step_bounds, _zeroed=_zeroed
        )
    except SolveTimeout:
        raise
    except SolveError:
        return replace(raw, exception_steps_used=used)
    if separate.objective <= raw.objective + 1e-9:
        return separate
    return replace(raw, exception_steps_used=used)


def _solve_exclusive(
    problem: Problem,
    *,
    time_limit_s: float | None = None,
    step_bounds: Mapping[int, StepFlowBounds] = {},
    _zeroed: frozenset[tuple[str, int]] = frozenset(),
) -> RawSolution:
    """Solve the problem; with joint exclusivity relax it when infeasible.

    Order on an infeasible exclusive problem: (1) the EV hard minimum becomes
    soft (its shortfall column is already priced), (2) the exclusivity itself is
    lifted. The reserve, the legionella floor and every other hard row stay.
    Without ``all_in_import_price`` this is exactly ``_solve_once``.
    """
    _validate(problem)
    kw = {"time_limit_s": time_limit_s, "step_bounds": step_bounds, "_zeroed": _zeroed}
    if ordering_active(problem):
        ordered: RawSolution | None
        try:
            ordered = _solve_once(problem, **kw)
        except SolveTimeout:
            raise
        except SolveError:
            ordered = None
        if ordered is not None and _boiler_band_slack(problem, ordered) <= 1e-6:
            return ordered
        # Infeasible, or only feasible by breaking the boiler band (t_min): drop
        # the ordering, keep the exclusivity.
        free = _solve_exclusive(replace(problem, boiler_before_ev=False), **kw)
        if ordered is not None and (
            _boiler_band_slack(problem, free) >= _boiler_band_slack(problem, ordered)
        ):
            return ordered
        return replace(free, ordering_relaxed=True)
    if not exclusive_steps(problem):
        return _solve_once(problem, **kw)
    try:
        return _solve_once(problem, **kw)
    except SolveTimeout:
        raise
    except SolveError:
        pass
    ev_k = _exclusive_kinds(problem)[0]
    ev = problem.loads[ev_k]
    if getattr(ev, "min_kwh", 0.0) > 0.0:
        loads = list(problem.loads)
        loads[ev_k] = replace(ev, min_kwh=0.0)
        try:
            raw = _solve_once(replace(problem, loads=tuple(loads)), **kw)
            return replace(raw, exclusivity_relaxed="ev_need")
        except SolveTimeout:
            raise
        except SolveError:
            pass
    raw = _solve_once(replace(problem, all_in_import_price=None), **kw)
    return replace(raw, exclusivity_relaxed="lifted")


def _solve_once(
    problem: Problem,
    *,
    time_limit_s: float | None = None,
    step_bounds: Mapping[int, StepFlowBounds] = {},
    _zeroed: frozenset[tuple[str, int]] = frozenset(),
) -> RawSolution:
    """Solve the LP; ValueError on bad input, SolveError if not optimal.

    With ``time_limit_s`` HiGHS stops at that limit and ``SolveTimeout`` is raised.

    The relaxed LP may charge and discharge in one quarter (only possible when
    burning energy pays, e.g. negative prices). Such a plan is not executable,
    so the lower-net-flow direction of every such quarter is fixed to 0 through
    column bounds and the LP is solved again (a few passes at most). No cycle
    cap or other rule is added; ``relaxed_*`` keep the first solve for diagnosis.

    ``step_bounds`` fixes the total battery AC charge and/or discharge of given
    steps to a (lb, ub) range through one row per step and direction. A bound
    that conflicts with an exclusion or the recovery cut-off is infeasible and
    raises ``SolveError``. Unset, the solution is unchanged.
    """
    _validate(problem)
    _validate_step_bounds(problem.steps, step_bounds)
    import highspy

    n, dt, b = problem.steps, problem.step_h, problem.battery
    idx = _index(problem)
    total = _total(idx)
    csegs = b.charge_segments(dt)
    dsegs = b.discharge_segments(dt)
    soc_lo, soc_hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    inf = highspy.kHighsInf

    lb = np.zeros(total)
    ub = np.full(total, inf)
    cap_kwh = (
        None if problem.max_battery_ac_kw is None else problem.max_battery_ac_kw * dt
    )
    for name, segs in (("charge_ac", csegs), ("discharge_ac", dsegs)):
        room = cap_kwh
        for k, seg in enumerate(segs):
            width = seg.max_ac_kwh
            if room is not None:
                # Fill the cap from the lowest band up, so the sum stays capped.
                width = min(width, room)
                room -= width
            ub[idx[name][k]] = width
    for name, t in _zeroed:
        ub[idx[name][:, t]] = 0.0
    pv = np.maximum(np.asarray(problem.pv_kwh, dtype=float), 0.0)
    ub[idx["pv_used"]] = pv
    curtail_ok = problem.inverter.curtail_supported and problem.curtail_write_path
    ub[idx["curtail"]] = pv if curtail_ok else 0.0
    if problem.max_export_kw is not None:
        ub[idx["export"]] = problem.max_export_kw * dt
    if problem.max_import_kw is not None:
        ub[idx["import"]] = problem.max_import_kw * dt
    recovery = _recovery_open(problem)
    step_grid_ok = [_grid_charging(problem, t) for t in range(n)]
    for t in range(n):
        if not step_grid_ok[t]:
            ub[idx["grid_charge"][t]] = 0.0
    pv_only = problem.pv_only_charge
    flagged = [bool(f) for f in pv_only] if pv_only is not None else [False] * n
    for t in range(n):
        if flagged[t]:
            ub[idx["grid_charge"][t]] = 0.0
    floors, floor_capped = _applied_floors(problem, ub, idx, csegs, _zeroed)
    if floors is None:
        lb[idx["soc"]] = soc_lo
    else:
        lb[idx["soc"]] = np.asarray(floors)
    ub[idx["soc"]] = soc_hi
    # Recovery window: a start below the minimum SoC may only charge up to the
    # floor. Steps before T_end have a physical lower bound (no penalty, so the
    # cheapest quarters are used); T_end carries a penalised slack.
    t_end: int | None = None
    slack_price = 0.0
    ub[idx["recovery_slack"]] = 0.0
    if problem.soc0_kwh < soc_lo - 1e-9:
        t_reach = _recovery_window_end(
            problem, ub, idx, csegs, _zeroed, floors, step_grid_ok, flagged
        )
        t_end = t_reach
        if problem.recovery_mode == "normal":
            t_deadline = min(n - 1, max(t_reach, RECOVERY_WINDOW_STEPS_NORMAL - 1))
            window = [float(p) for p in problem.import_price[: t_deadline + 1]]
            if max(window) - min(window) > _PRICE_ORDER_TOL:
                t_end = t_deadline
        lb[idx["soc"][: t_end + 1]] = 0.0
        ub[idx["discharge_ac"][:, : t_end + 1]] = 0.0
        ub[idx["export"][: t_end + 1]] = 0.0
        ub[idx["recovery_slack"]] = inf
        top = max(float(p) for p in problem.import_price) + problem.hurdle_eur_kwh
        if problem.terminal is not None:
            top += max([0.0, *map(float, problem.terminal.slopes_eur_kwh)])
        slack_price = max(top, 0.0) / min(s.eta_charge for s in csegs) + 1e-3
    # v is only free when a terminal value is present; otherwise fixed at 0.
    lb[idx["terminal"]] = -inf if problem.terminal is not None else 0.0
    ub[idx["terminal"]] = inf if problem.terminal is not None else 0.0
    load_coeffs: list[np.ndarray] = []
    for load in problem.loads:
        cols = idx[_load_key(load)]
        for c, (lo_kw, hi_kw) in zip(cols, load.bounds(n), strict=True):
            lb[c], ub[c] = lo_kw, hi_kw
        load_coeffs.append(_load_coeffs(load, n))

    terms = _objective(problem, idx)
    cost = np.array(sum(terms.values()), dtype=float)
    # Optional hook: a load may price its own columns (EUR per unit), e.g. a
    # comfort-slack penalty; plain loads have none and cost only their energy.
    for load in problem.loads:
        price = getattr(load, "costs", None)
        if price is not None:
            cost[idx[_load_key(load)]] += np.asarray(price(n), dtype=float)
        priced = getattr(load, "price_costs", None)
        if priced is not None:
            cost[idx[_load_key(load)]] += np.asarray(
                priced(n, problem.import_price), dtype=float
            )

    cost[idx["recovery_slack"]] = slack_price
    for k, req in enumerate(problem.comfort):
        cost[idx["comfort_slack"][k]] = req.slack_eur_per_kwh
        ub[idx["comfort_slack"][k]] = inf if req.soft_min_kwh > 0 else 0.0

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    if time_limit_s is not None:
        h.setOptionValue("time_limit", float(time_limit_s))
    h.addVars(total, lb, ub)
    h.changeColsCost(total, np.arange(total, dtype=np.int32), cost)

    soc_rows: list[int] = []
    # SoC-dependent charge ceiling (lowering only); not used while recovering.
    ceiling_lines = () if recovery else b.charge_ceiling_envelope()
    load = np.asarray(problem.load_kwh, dtype=float)
    inv_cap = problem.inverter.max_ac_kw * dt
    for t in range(n):
        # load + charge + export + spill - import - pv_used - discharge = 0
        # (spill is a penalised sink for energy that cannot go anywhere)
        ccols = [int(c) for c in idx["charge_ac"][:, t]]
        dcols = [int(c) for c in idx["discharge_ac"][:, t]]
        cols = [
            *ccols,
            int(idx["export"][t]),
            int(idx["import"][t]),
            int(idx["pv_used"][t]),
            int(idx["spill"][t]),
            *dcols,
        ]
        vals = [1.0] * len(ccols) + [1.0, -1.0, -1.0, 1.0] + [-1.0] * len(dcols)
        # A load's energy is a grid-side sink like ``load_kwh`` (left-hand
        # side, same sign as the charge columns).
        for mod, coef in zip(problem.loads, load_coeffs, strict=True):
            for j, c in enumerate(idx[_load_key(mod)]):
                if coef[j, t] != 0.0:
                    cols.append(int(c))
                    vals.append(float(coef[j, t]))
        h.addRow(-load[t], -load[t], len(cols), cols, vals)
        if (
            problem.discharge_house_only_steps is not None
            and t < len(problem.discharge_house_only_steps)
            and problem.discharge_house_only_steps[t]
        ):
            # EV quarter: discharge <= house load without the EV (rhs >= 0, so
            # the row never makes the problem infeasible; import covers the EV)
            h.addRow(
                -inf, max(float(load[t]), 0.0), len(dcols), dcols, [1.0] * len(dcols)
            )
        if (
            problem.no_hold_steps is not None
            and t < len(problem.no_hold_steps)
            and problem.no_hold_steps[t]
            and load[t] > 0.0
        ):
            h.addRow(
                min(float(load[t]), NO_HOLD_MIN_KWH),
                inf,
                len(dcols),
                dcols,
                [1.0] * len(dcols),
            )
        if (
            problem.hurdle_eur_kwh > 0
            or problem.grid_margin_single_count
            or not step_grid_ok[t]
            or flagged[t]
            or recovery
        ):
            # grid_charge >= charge_ac - pv_used (the part PV does not cover)
            cols = [int(idx["grid_charge"][t]), int(idx["pv_used"][t]), *ccols]
            h.addRow(0.0, inf, len(cols), cols, [1.0, 1.0] + [-1.0] * len(ccols))
        if problem.pv_charge_surplus_only:
            # charge_ac <= grid_charge + PV surplus: PV charges only up to the
            # surplus over the house load; anything above needs grid_charge,
            # which step_grid_ok / pv_only_charge keep at 0 (so no charge there).
            cols = [int(idx["grid_charge"][t]), *ccols]
            surplus = max(0.0, float(pv[t]) - float(load[t]))
            h.addRow(-surplus, inf, len(cols), cols, [1.0] + [-1.0] * len(ccols))
        if problem.grid_margin_single_count:
            _add_single_count_bounds(h, idx, t, ccols)
        if _blocked(problem, t) or problem.battery_export_blocked:
            # export <= pv_used: only PV surplus leaves the house
            h.addRow(
                -inf,
                0.0,
                2,
                [int(idx["export"][t]), int(idx["pv_used"][t])],
                [1.0, -1.0],
            )
        if idx["export_batt"].size:
            # export_batt >= export - pv_used: the export PV does not cover
            h.addRow(
                0.0,
                inf,
                3,
                [
                    int(idx["export_batt"][t]),
                    int(idx["export"][t]),
                    int(idx["pv_used"][t]),
                ],
                [1.0, -1.0, 1.0],
            )
        # pv_used + curtail = pv
        pair = [int(idx["pv_used"][t]), int(idx["curtail"][t])]
        h.addRow(pv[t], pv[t], 2, pair, [1.0, 1.0])
        # soc[t] - soc[t-1] - eta_c*charge + discharge/eta_d = -standby*dt
        rhs = -b.standby_kw * dt
        cols = [int(idx["soc"][t]), *ccols, *dcols]
        vals = [
            1.0,
            *(-s.eta_charge for s in csegs),
            *(1.0 / s.eta_discharge for s in dsegs),
        ]
        if t == 0:
            rhs += problem.soc0_kwh
        else:
            cols.append(int(idx["soc"][t - 1]))
            vals.append(-1.0)
        soc_rows.append(h.getNumRow())
        h.addRow(rhs, rhs, len(cols), cols, vals)
        if ceiling_lines:
            # charge_ac <= dt * (a_j + b_j * soc_start_pct) for every line j of
            # the concave envelope (soc_start is the previous step's end SoC).
            for a_kw, b_kw in ceiling_lines:
                if t == 0:
                    cap_kwh = dt * (
                        a_kw + b_kw * 100.0 * problem.soc0_kwh / b.capacity_kwh
                    )
                    h.addRow(
                        -inf, max(cap_kwh, 0.0), len(ccols), ccols, [1.0] * len(ccols)
                    )
                else:
                    coef = -dt * b_kw * 100.0 / b.capacity_kwh
                    h.addRow(
                        -inf,
                        dt * a_kw,
                        len(ccols) + 1,
                        [*ccols, int(idx["soc"][t - 1])],
                        [1.0] * len(ccols) + [coef],
                    )
        sb = step_bounds.get(t)
        if sb is not None:
            for rng, fcols in (
                (sb.charge_ac_kwh, ccols),
                (sb.discharge_ac_kwh, dcols),
            ):
                if rng is not None:
                    h.addRow(rng[0], rng[1], len(fcols), fcols, [1.0] * len(fcols))
        # AC limit: pv_used + discharge - spill <= inv_cap (excess is spilled)
        h.addRow(
            -inf,
            inv_cap,
            2 + len(dcols),
            [int(idx["pv_used"][t]), int(idx["spill"][t]), *dcols],
            [1.0, -1.0] + [1.0] * len(dcols),
        )

    if recovery:
        # Grid energy in blocked steps is capped at the reserve shortfall.
        gcols = [int(idx["grid_charge"][t]) for t in range(n) if _blocked(problem, t)]
        h.addRow(
            -inf,
            float(problem.recovery_grid_charge_kwh),
            len(gcols),
            gcols,
            [1.0] * len(gcols),
        )

    if t_end is not None and problem.recovery_mode == "outage_imminent":
        forced = _imminent_charge_floor(
            problem, ub, lb, idx, csegs, _zeroed, floors, step_grid_ok, flagged,
            load_coeffs, t_end,
        )  # fmt: skip
        for t, kwh in enumerate(forced):
            if kwh > 0.0:
                ccols_t = [int(c) for c in idx["charge_ac"][:, t]]
                h.addRow(kwh, inf, len(ccols_t), ccols_t, [1.0] * len(ccols_t))

    if t_end is not None:
        floor_end = floors[t_end] if floors is not None else soc_lo
        h.addRow(
            float(floor_end),
            inf,
            2,
            [int(idx["soc"][t_end]), int(idx["recovery_slack"][0])],
            [1.0, 1.0],
        )

    measured = problem.recovery_soc0_kwh
    # With a start below the minimum the window above already charges the gap.
    if recovery and t_end is None and measured is not None and math.isfinite(measured):
        # The pack is physically below the minimum SoC (``soc0_kwh`` was clamped
        # up to it): the LP would see no need to charge. Require the gap to be
        # charged from the first step on, within the recovery cap and the power
        # the step can take. Never a SoC floor; no effect at or above the minimum.
        gap = min(
            max(0.0, soc_lo - float(measured)),
            float(problem.recovery_grid_charge_kwh),
        )
        ccols0 = [int(c) for c in idx["charge_ac"][:, 0]]
        gap = min(gap, float(sum(ub[c] for c in ccols0)))
        if gap > 1e-9:
            h.addRow(gap, inf, len(ccols0), ccols0, [1.0] * len(ccols0))

    if problem.terminal is not None:
        # v <= a_i + s_i * (soc_end - soc_lo) for every segment i
        for a, slope in zip(
            problem.terminal.intercepts(),
            problem.terminal.slopes_eur_kwh,
            strict=True,
        ):
            h.addRow(
                -inf,
                a - slope * soc_lo,
                2,
                [int(idx["terminal"][0]), int(idx["soc"][-1])],
                [1.0, -slope],
            )
    # Load linking rows join the same model: still exactly one ``run`` per cycle.
    for load in problem.loads:
        for row in load.rows(n, int(idx[_load_key(load)][0])):
            h.addRow(
                row.lower,
                row.upper,
                len(row.columns),
                [int(c) for c in row.columns],
                list(row.coeffs),
            )
    _add_phase_rows(h, problem, idx, load_coeffs)
    _add_exception_import_rows(h, problem, idx, load_coeffs)
    _add_comfort_rows(h, problem, idx, load_coeffs)
    bin_cols: list[int] = []
    excl_steps: list[int] = []
    if exclusive_steps(problem):
        n_bin = 3 * len(exclusive_steps(problem))
        if _exclusive_kinds(problem)[1] is None:
            n_bin = 2 * len(exclusive_steps(problem))
        h.addVars(n_bin, np.zeros(n_bin), np.ones(n_bin))
        bin_cols, excl_steps = _add_exclusive_rows(
            h, problem, idx, load_coeffs, ub, h.getNumCol() - n_bin
        )
    if ordering_active(problem):
        n_ord = problem.steps
        h.addVars(n_ord, np.zeros(n_ord), np.ones(n_ord))
        bin_cols = [
            *bin_cols,
            *_add_ordering_rows(
                h, problem, idx, load_coeffs, ub, h.getNumCol() - n_ord
            ),
        ]
    if bin_cols:
        h.changeColsIntegrality(
            len(bin_cols),
            np.asarray(bin_cols, dtype=np.int32),
            np.full(len(bin_cols), highspy.HighsVarType.kInteger),
        )
    h.run()
    status = _model_status(h)
    if bin_cols and status == "Optimal":
        # A MIP has no duals: fix the binaries at their optimum and re-solve the
        # LP so ``soc_balance_dual`` is the dual of the final basis.
        xb = np.asarray(h.getSolution().col_value, dtype=float)[bin_cols]
        rounded = np.round(xb)
        h.changeColsIntegrality(
            len(bin_cols),
            np.asarray(bin_cols, dtype=np.int32),
            np.full(len(bin_cols), highspy.HighsVarType.kContinuous),
        )
        h.changeColsBounds(
            len(bin_cols), np.asarray(bin_cols, dtype=np.int32), rounded, rounded
        )
        h.run()
        status = _model_status(h)
    if status == "Time limit reached":
        raise SolveTimeout(f"solver status: {status}")
    if status != "Optimal":
        raise SolveError(f"solver status: {status}")

    # Only the model columns; the exclusivity binaries sit behind them.
    x = np.asarray(h.getSolution().col_value, dtype=float)[:total]
    soc = x[idx["soc"]]
    charge = x[idx["charge_ac"]].sum(axis=0)
    discharge = x[idx["discharge_ac"]].sum(axis=0)
    both = (charge > 1e-6) & (discharge > 1e-6)
    slack_kwh = float(x[idx["recovery_slack"]][0])
    comfort_slack: dict[str, float] = {}
    for k, req in enumerate(problem.comfort):
        value = float(x[idx["comfort_slack"][k]])
        comfort_slack[req.load] = comfort_slack.get(req.load, 0.0) + value
    # The slack penalty is a modelling device, not a plan cost.
    objective = float(h.getInfo().objective_function_value) - slack_price * slack_kwh
    if both.any() and len(_zeroed) < _MAX_EXCLUSION_PASSES * n:
        fixed = _zeroed | {
            ("discharge_ac" if discharge[t] < charge[t] else "charge_ac", int(t))
            for t in np.flatnonzero(both)
        }
        final = _solve_once(
            problem,
            time_limit_s=time_limit_s,
            step_bounds=step_bounds,
            _zeroed=fixed,
        )
        if not _zeroed:
            return replace(
                final,
                relaxed_simultaneous_steps=tuple(int(i) for i in np.flatnonzero(both)),
                relaxed_objective=objective,
            )
        return final
    return RawSolution(
        status=status,
        objective=objective,
        import_kwh=x[idx["import"]],
        export_kwh=x[idx["export"]],
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=x[idx["pv_used"]],
        soc_kwh=soc,
        end_soc_kwh=float(soc[-1]),
        curtailed_kwh=x[idx["curtail"]],
        forced_spill_kwh=x[idx["spill"]],
        term_values={k: float(v @ x) for k, v in terms.items()},
        per_load_eur=_per_load_costs(problem, idx, x, terms, cost),
        penalty_eur=_penalty_total(problem, idx, x, cost),
        slack_c_by_load=_slack_by_load(problem, idx, x),
        simultaneous_steps=tuple(int(i) for i in np.flatnonzero(both)),
        soc_balance_dual=np.asarray(h.getSolution().row_dual, dtype=float)[soc_rows],
        load_kw={
            load.spec.name: np.asarray(
                load.contribution_kwh(list(x[idx[_load_key(load)]])), dtype=float
            )
            / dt
            for load in problem.loads
        },
        load_values={
            load.spec.name: x[idx[_load_key(load)]].copy() for load in problem.loads
        },
        physical_floor_kwh=float(soc_lo),
        emergency_floor_kwh=floors,
        emergency_floor_capped=floor_capped,
        recovery_slack_kwh=slack_kwh,
        comfort_slack_kwh=comfort_slack,
        exclusive_steps=tuple(excl_steps),
    )
