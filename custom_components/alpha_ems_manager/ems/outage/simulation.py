"""Deterministic outage simulation over a synthetic time series (pure).

Steps the live decision chain (state machine, budget, duration, mode
selection, plan, safety rules) over a scenario and returns a trace. It only
calls the live functions and holds no decision logic of its own, so the
simulation cannot drift from the live path. No randomness, an injected start
time, no Home Assistant import. The trace holds mode, plan, budget and reason
text only, never entity ids.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .budget import compute_budget
from .const import (
    ACTION_LIMIT,
    ACTION_OFF,
    ACTION_PAUSE,
    BALANCE_INTELLIGENT,
    OUTAGE_MODE_NORMAL,
    PRIORITY_P0,
    SIM_EXAMPLE_CAPACITY_KWH,
    SIM_EXAMPLE_DISCHARGE_EFFICIENCY,
    SIM_EXAMPLE_FLOOR_FRAC,
    SIM_EXAMPLE_LOADS_KW,
    SIM_INITIAL_SECONDS_IN_STATE,
    SIM_STEP_S,
)
from .context import CONTEXT_LOAD, CONTEXT_OUTDOOR_TEMP, build_context
from .detection import SourceReading, SourceState
from .duration_model import remaining_duration
from .modes import may_step_up, select_mode
from .plan import build_plan
from .resolver import ResolvedDevice
from .safety_rules import (
    ACTION_ON,
    KIND_OTHER,
    DeviceSafetyState,
    SafetyContext,
    apply_safety_rules,
)
from .state import OutageState, OutageStateMachine

_ALL_ACTIONS = frozenset({ACTION_LIMIT, ACTION_PAUSE, ACTION_OFF})
SIM_DEFAULT_START = datetime(2027, 1, 15, 12, 0, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SimDevice:
    """A synthetic controllable device (a plain name, never an entity id)."""

    name: str
    priority: str = PRIORITY_P0
    kind: str = KIND_OTHER
    load_kw: float = 0.0
    phase: str | None = None
    allowed_actions: frozenset[str] = _ALL_ACTIONS


@dataclass(frozen=True, slots=True)
class ScenarioStep:
    """Synthetic inputs of one time step."""

    sources: Mapping[str, SourceState]
    soc_frac: float
    load_w: float | None = None
    outdoor_temp_c: float | None = None
    announced_remaining_hours: float | None = None
    solar_credit_kwh: float = 0.0


@dataclass(frozen=True, slots=True)
class Scenario:
    """A synthetic time series with fixed step length and devices."""

    steps: tuple[ScenarioStep, ...]
    devices: tuple[SimDevice, ...] = ()
    step_s: float = SIM_STEP_S


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    """Static parameters of a run (synthetic defaults)."""

    capacity_kwh: float = SIM_EXAMPLE_CAPACITY_KWH
    floor_frac: float = SIM_EXAMPLE_FLOOR_FRAC
    discharge_efficiency: float = SIM_EXAMPLE_DISCHARGE_EFFICIENCY
    loads_kw: Mapping[str, float] = field(default_factory=lambda: SIM_EXAMPLE_LOADS_KW)
    balance_profile: str = BALANCE_INTELLIGENT
    start: datetime = SIM_DEFAULT_START


@dataclass(frozen=True, slots=True)
class TraceStep:
    """Outcome of one step."""

    index: int
    t_s: float
    state: str
    mode: str
    mode_reason: str
    battery_kwh: float
    total_kwh: float
    actions: tuple[tuple[str, str, str], ...]  # (device, action, reason)
    next_check_s: float | None


@dataclass(frozen=True, slots=True)
class SimulationTrace:
    """The ordered per-step results of a run."""

    steps: tuple[TraceStep, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable form (used for golden files)."""
        return {
            "steps": [
                {
                    "index": s.index,
                    "t_s": s.t_s,
                    "state": s.state,
                    "mode": s.mode,
                    "mode_reason": s.mode_reason,
                    "battery_kwh": round(s.battery_kwh, 6),
                    "total_kwh": round(s.total_kwh, 6),
                    "actions": [list(a) for a in s.actions],
                    "next_check_s": s.next_check_s,
                }
                for s in self.steps
            ]
        }


def simulate(
    scenario: Scenario, config: SimulationConfig | None = None
) -> SimulationTrace:
    """Run the live decision chain over ``scenario`` and return the trace."""
    cfg = config or SimulationConfig()
    machine = OutageStateMachine()
    dt = float(scenario.step_s)
    on = {d.name: True for d in scenario.devices}
    age = {d.name: SIM_INITIAL_SECONDS_IN_STATE for d in scenario.devices}
    targets = {
        d.name: ResolvedDevice(d.priority, d.allowed_actions) for d in scenario.devices
    }

    mode = OUTAGE_MODE_NORMAL
    mode_age_s = 0.0
    higher_fit_s = 0.0
    confirmed_at: float | None = None
    out: list[TraceStep] = []

    for index, step in enumerate(scenario.steps):
        t_s = index * dt
        now = cfg.start + timedelta(seconds=t_s)
        state = machine.update(t_s, step.sources)
        confirmed = state is OutageState.CONFIRMED
        if confirmed and confirmed_at is None:
            confirmed_at = t_s
        if not confirmed:
            confirmed_at = None
            mode, mode_age_s, higher_fit_s = OUTAGE_MODE_NORMAL, 0.0, 0.0

        readings: dict[str, SourceReading] = {}
        if step.outdoor_temp_c is not None:
            readings[CONTEXT_OUTDOOR_TEMP] = SourceReading(step.outdoor_temp_c)
        if step.load_w is not None:
            readings[CONTEXT_LOAD] = SourceReading(step.load_w / 1000.0)
        ctx = build_context(readings, now)
        budget = compute_budget(
            step.soc_frac,
            cfg.capacity_kwh,
            cfg.floor_frac,
            cfg.discharge_efficiency,
            step.solar_credit_kwh,
            step.load_w,
        )

        decision = None
        if confirmed:
            elapsed_h = (t_s - (confirmed_at or t_s)) / 3600.0
            duration = remaining_duration(elapsed_h, step.announced_remaining_hours)
            common = {
                "budget": budget,
                "duration": duration,
                "loads_kw": cfg.loads_kw,
                "current_mode": mode,
                "now": now,
            }
            decision = select_mode(
                context=ctx,
                balance_profile=cfg.balance_profile,
                minutes_in_mode=mode_age_s / 60.0,
                **common,
            )
            if decision.mode == mode:
                probe = may_step_up(
                    minutes_since_change=mode_age_s / 60.0,
                    higher_fit_minutes=0.0,
                    step_up_minutes=0.0,
                    **common,
                )
                higher_fit_s = higher_fit_s + dt if probe.mode != mode else 0.0
                up = may_step_up(
                    minutes_since_change=mode_age_s / 60.0,
                    higher_fit_minutes=higher_fit_s / 60.0,
                    **common,
                )
                if up.mode != mode:
                    decision = up
            if decision.mode != mode:
                mode, mode_age_s, higher_fit_s = decision.mode, 0.0, 0.0

        plan = build_plan(mode, targets, confirmed, decision)
        safety_ctx = SafetyContext(
            devices={
                d.name: DeviceSafetyState(
                    kind=d.kind,
                    priority=d.priority,
                    is_on=on[d.name],
                    load_kw=d.load_kw,
                    phase=d.phase,
                    seconds_in_state=age[d.name],
                    allowed_actions=d.allowed_actions,
                )
                for d in scenario.devices
            },
            outdoor_temp_c=step.outdoor_temp_c,
        )
        plan = apply_safety_rules(plan, safety_ctx)

        out.append(
            TraceStep(
                index=index,
                t_s=t_s,
                state=state.value,
                mode=mode,
                mode_reason=decision.reason if decision else machine.reason,
                battery_kwh=budget.battery_kwh,
                total_kwh=budget.total_kwh,
                actions=tuple((a.target_id, a.action, a.reason) for a in plan.actions),
                next_check_s=(
                    None
                    if plan.next_check_at is None
                    else (plan.next_check_at - cfg.start).total_seconds()
                ),
            )
        )

        # Apply the plan to the synthetic devices for the next step.
        for a in plan.actions:
            new_on = a.action == ACTION_ON or (
                on[a.target_id] and a.action not in (ACTION_OFF, ACTION_PAUSE)
            )
            if new_on != on[a.target_id]:
                on[a.target_id] = new_on
                age[a.target_id] = 0.0
        for name in age:
            age[name] += dt
        mode_age_s += dt

    return SimulationTrace(tuple(out))
