"""Typed plan on top of the raw LP solution.

``stored_energy_value_eur_kwh`` is the dual of the SoC balance row: the
marginal value (EUR per DC kWh) of one more kWh stored at that step. Duals
are shadow prices of the final LP basis, not guarantees: at degenerate
optima they are one of several valid values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from .model import Problem, RawSolution, build_and_solve

_TOL = 1e-6


@dataclass(frozen=True)
class ObjectiveBreakdown:
    import_eur: float
    export_eur: float
    wear_eur: float
    margin_eur: float
    terminal_eur: float
    spill_penalty_eur: float
    # Cost per load name and "battery" plus the "house" remainder, so the
    # parts add up to ``total_eur``. Empty without loads.
    per_load_eur: Mapping[str, float] = field(default_factory=dict)
    # Slack penalty of loads: degC-steps times the slack price (not money),
    # reported only, not part of ``total_eur`` and not of the per-load parts.
    penalty_eur: float = 0.0
    # Per load slack in degC (total, max, steps, first step); record-only.
    slack_c_by_load: Mapping[str, tuple[float, float, int, int]] = field(
        default_factory=dict
    )

    @property
    def total_eur(self) -> float:
        return (
            self.import_eur
            + self.export_eur
            + self.wear_eur
            + self.margin_eur
            + self.terminal_eur
            + self.spill_penalty_eur
        )


def with_house_remainder(
    breakdown: ObjectiveBreakdown, parts: Mapping[str, float]
) -> ObjectiveBreakdown:
    """Copy of ``breakdown`` whose per-load parts plus ``house`` equal ``total_eur``."""
    kept = {k: float(v) for k, v in parts.items() if k != "house"}
    kept["house"] = breakdown.total_eur - sum(kept.values())
    return replace(breakdown, per_load_eur=kept)


@dataclass(frozen=True)
class StepPlan:
    step: int
    import_kwh: float
    export_kwh: float
    charge_ac_kwh: float
    discharge_ac_kwh: float
    pv_used_kwh: float
    curtailed_kwh: float
    spill_kwh: float
    soc_kwh: float
    stored_energy_value_eur_kwh: float
    binding: tuple[str, ...] = ()

    @property
    def grid_charge_kwh(self) -> float:
        """AC energy charged from the grid: charge not covered by PV."""
        return max(0.0, self.charge_ac_kwh - self.pv_used_kwh)


@dataclass(frozen=True)
class DeviceIntent:
    """Planned electrical kW per step of one flexible device in the joint plan."""

    name: str
    kind: str
    kw: tuple[float, ...]


@dataclass(frozen=True)
class ChargeGateReport:
    """Outcome of the per-charge net-benefit gate (see ``solve_joint_gated``).

    ``dropped`` holds ``(first_step, last_step, charge_ac_kwh, net_eur)`` per
    grid-charge run that was pinned to PV-only charging. ``resolve_failed`` is
    True when the re-solve failed and the first plan was kept.
    """

    min_net_eur: float
    dropped: tuple[tuple[int, int, float, float], ...] = ()
    resolve_failed: bool = False
    reason: str = ""


@dataclass(frozen=True)
class PlanResult:
    status: str
    objective_eur: float
    breakdown: ObjectiveBreakdown
    steps: tuple[StepPlan, ...]
    end_soc_kwh: float
    curtailed_kwh: float
    forced_spill_kwh: float
    simultaneous_steps: tuple[int, ...] = ()
    # Planned kW per load and step, keyed by load name.
    loads: dict[str, tuple[float, ...]] = field(default_factory=dict)
    # Unmet soft comfort energy (kWh) per load name; empty without comfort rows.
    comfort_slack_kwh: dict[str, float] = field(default_factory=dict)
    # One intent series per flexible device of the joint plan, keyed by load name.
    intents: dict[str, DeviceIntent] = field(default_factory=dict)
    raw: RawSolution | None = field(default=None, compare=False, repr=False)
    # Set by the net-benefit gate when it acted; not part of plan equality.
    charge_gate: ChargeGateReport | None = field(default=None, compare=False)

    def to_dict(self) -> dict:
        """JSON-safe dict; ``raw`` is left out."""
        out = {
            "status": self.status,
            "objective_eur": self.objective_eur,
            "breakdown": {
                "import_eur": self.breakdown.import_eur,
                "export_eur": self.breakdown.export_eur,
                "wear_eur": self.breakdown.wear_eur,
                "margin_eur": self.breakdown.margin_eur,
                "terminal_eur": self.breakdown.terminal_eur,
                "spill_penalty_eur": self.breakdown.spill_penalty_eur,
            },
            "steps": [
                {
                    "step": s.step,
                    "import_kwh": s.import_kwh,
                    "export_kwh": s.export_kwh,
                    "charge_ac_kwh": s.charge_ac_kwh,
                    "discharge_ac_kwh": s.discharge_ac_kwh,
                    "pv_used_kwh": s.pv_used_kwh,
                    "curtailed_kwh": s.curtailed_kwh,
                    "spill_kwh": s.spill_kwh,
                    "soc_kwh": s.soc_kwh,
                    "stored_energy_value_eur_kwh": s.stored_energy_value_eur_kwh,
                    "binding": list(s.binding),
                }
                for s in self.steps
            ],
            "end_soc_kwh": self.end_soc_kwh,
            "curtailed_kwh": self.curtailed_kwh,
            "forced_spill_kwh": self.forced_spill_kwh,
            "simultaneous_steps": list(self.simultaneous_steps),
            "loads": {k: list(v) for k, v in self.loads.items()},
        }
        if self.breakdown.per_load_eur:
            out["breakdown"]["per_load_eur"] = dict(self.breakdown.per_load_eur)
        if self.breakdown.penalty_eur:
            out["breakdown"]["penalty_eur"] = self.breakdown.penalty_eur
        if self.comfort_slack_kwh:
            out["comfort_slack_kwh"] = dict(self.comfort_slack_kwh)
        return out


def to_plan(problem: Problem, raw: RawSolution) -> PlanResult:
    """Convert a raw solution of ``problem`` into a ``PlanResult``."""
    b = problem.battery
    soc_lo, soc_hi = b.capacity_kwh * b.min_soc_frac, b.capacity_kwh * b.max_soc_frac
    inv_cap = problem.inverter.max_ac_kw * problem.step_h
    exp_cap = (
        None
        if problem.max_export_kw is None
        else problem.max_export_kw * problem.step_h
    )
    tv = raw.term_values
    breakdown = ObjectiveBreakdown(
        import_eur=tv.get("import", 0.0),
        export_eur=tv.get("export", 0.0),
        wear_eur=tv.get("wear", 0.0),
        margin_eur=tv.get("margin", 0.0),
        terminal_eur=tv.get("terminal", 0.0),
        spill_penalty_eur=tv.get("spill", 0.0),
        penalty_eur=raw.penalty_eur,
        slack_c_by_load=dict(raw.slack_c_by_load),
    )
    if raw.per_load_eur:
        breakdown = with_house_remainder(breakdown, raw.per_load_eur)
    steps = []
    for t in range(problem.steps):
        soc = float(raw.soc_kwh[t])
        binding = []
        if soc >= soc_hi - _TOL:
            binding.append("soc_max")
        if soc <= soc_lo + _TOL:
            binding.append("soc_min")
        ac = float(
            raw.pv_used_kwh[t] + raw.discharge_ac_kwh[t] - raw.forced_spill_kwh[t]
        )
        if ac >= inv_cap - _TOL:
            binding.append("ac_limit")
        if exp_cap is not None and raw.export_kwh[t] >= exp_cap - _TOL:
            binding.append("export_limit")
        steps.append(
            StepPlan(
                step=t,
                import_kwh=float(raw.import_kwh[t]),
                export_kwh=float(raw.export_kwh[t]),
                charge_ac_kwh=float(raw.charge_ac_kwh[t]),
                discharge_ac_kwh=float(raw.discharge_ac_kwh[t]),
                pv_used_kwh=float(raw.pv_used_kwh[t]),
                curtailed_kwh=float(raw.curtailed_kwh[t]),
                spill_kwh=float(raw.forced_spill_kwh[t]),
                soc_kwh=soc,
                # d objective / d rhs: more stored energy lowers the cost.
                stored_energy_value_eur_kwh=-float(raw.soc_balance_dual[t]),
                binding=tuple(binding),
            )
        )
    return PlanResult(
        status=raw.status,
        objective_eur=float(raw.objective),
        breakdown=breakdown,
        steps=tuple(steps),
        end_soc_kwh=float(raw.end_soc_kwh),
        curtailed_kwh=float(raw.curtailed_kwh.sum()),
        forced_spill_kwh=float(raw.forced_spill_kwh.sum()),
        simultaneous_steps=raw.simultaneous_steps,
        loads={k: tuple(float(v) for v in a) for k, a in raw.load_kw.items()},
        comfort_slack_kwh=dict(raw.comfort_slack_kwh),
        raw=raw,
    )


def solve_plan(problem: Problem, *, time_limit_s: float | None = None) -> PlanResult:
    """Solve ``problem`` and return the typed plan (``SolveTimeout`` at the limit)."""
    return to_plan(problem, build_and_solve(problem, time_limit_s=time_limit_s))
