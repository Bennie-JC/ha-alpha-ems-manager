"""Test helper: freeze a Phase-3 plan decision as the quarter decision."""

from __future__ import annotations

from custom_components.alpha_ems_manager.battery import INTERVAL_HOURS
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision


def freeze_phase3_decision(coordinator) -> None:
    """Freeze the Phase-3 hold or discharge of each refresh as its quarter decision.

    The one source of the executed intent is the frozen quarter decision, so the
    Phase-3 plan under test is turned into one for the refresh it belongs to.
    """
    resolve = coordinator._resolve_intent

    def with_frozen_decision(stage_b, *, plan, now, stage_b_holds_the_run, **extra):
        decision = None if plan is None else plan.decision
        frozen = None
        if (
            stage_b is None
            and decision is not None
            and decision.action in ("discharge", "hold")
        ):
            discharging = decision.action == "discharge"
            frozen = QuarterDecision(
                now,
                decision.action,
                decision.allowed_energy_ac_kwh / INTERVAL_HOURS if discharging else 0.0,
                decision.reason,
                None,
                0.0,
                None,
            )
        # Only the intent resolution sees it; the sensors read the real accessor.
        coordinator.current_quarter_decision = lambda _now=None: frozen
        latch = getattr(coordinator, "_decision_latch", None)
        if latch is not None:
            coordinator._decision_latch = (latch[0], frozen, latch[2])
        try:
            return resolve(
                stage_b,
                plan=plan,
                now=now,
                stage_b_holds_the_run=stage_b_holds_the_run,
                **extra,
            )
        finally:
            del coordinator.current_quarter_decision
            if latch is not None:
                coordinator._decision_latch = latch

    coordinator._resolve_intent = with_frozen_decision
