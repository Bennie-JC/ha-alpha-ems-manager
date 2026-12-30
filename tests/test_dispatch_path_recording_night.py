"""Recording the dispatch path has no influence on setpoints (issue #5148).

The same synthetic night is run through the real ``_dispatch_setpoint`` call
site three ways: with the path recording (``path``/``fallback_reason``), with a
legacy three-argument tracker that ignores them, and with a tracker that raises.
Setpoints, clamps and (absent) inverter writes must be identical. Synthetic data
only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.dispatch import ChargeLimits, decide
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem

NIGHT = datetime(2030, 1, 1, 22, 0, tzinfo=UTC)


class _LegacyTracker(PlanExecutionTrace):
    """Records the clamp only, as before this change."""

    def note_dispatch(self, now, limited_by, pre_clamp_kw, **_ignored):
        super().note_dispatch(now, limited_by, pre_clamp_kw)


class _Raising:
    def note_dispatch(self, *_a, **_k):
        raise RuntimeError("boom")


def _run(tracker):
    """Dispatch every quarter of a solved night; return decisions and writes."""
    solved = build_and_solve(_night_problem(0.05))
    assert float(solved.charge_ac_kwh.sum()) > 0.0
    writes: list[float] = []
    fake = SimpleNamespace(
        _quarter=None,
        _carried=None,
        ems_shadow=SimpleNamespace(plan_execution=tracker),
        _applied_setpoint_kw=None,
    )
    state = {"step": 0}

    def setpoint_for(_target, _now):
        i = state["step"]
        net_kw = float(solved.charge_ac_kwh[i] - solved.discharge_ac_kwh[i])
        decision = decide(
            desired_grid_kw=-net_kw + 1.0,
            house_load_kw=1.0,
            pv_kw=0.0,
            limits=ChargeLimits(),
            last_applied_kw=fake._applied_setpoint_kw,
            charge_only=True,
        )
        if decision.update_needed:
            fake._applied_setpoint_kw = decision.applied_kw
            writes.append(decision.applied_kw)
        return decision

    fake._setpoint_for = setpoint_for
    fake._note_dispatch_diagnostics = lambda d, n, **kw: (
        AlphaEmsCoordinator._note_dispatch_diagnostics(fake, d, n, **kw)
    )
    decisions = []
    for i in range(len(solved.charge_ac_kwh)):
        state["step"] = i
        now = NIGHT + timedelta(hours=i)
        decisions.append(AlphaEmsCoordinator._dispatch_setpoint(fake, now))
    return solved, decisions, writes


def _view(decisions):
    return [(d.calculated_kw, d.applied_kw, d.limited_by) for d in decisions]


def test_night_setpoints_clamps_and_writes_unchanged_by_path_recording() -> None:
    recording = PlanExecutionTrace()
    plan_a, with_path, writes_a = _run(recording)
    legacy = _LegacyTracker()
    plan_b, without, writes_b = _run(legacy)
    _plan_c, raising, writes_c = _run(_Raising())

    assert _view(with_path) == _view(without) == _view(raising)
    assert writes_a == writes_b == writes_c
    assert np.array_equal(plan_a.charge_ac_kwh, plan_b.charge_ac_kwh)
    assert np.array_equal(plan_a.discharge_ac_kwh, plan_b.discharge_ac_kwh)
    assert recording._dispatch == legacy._dispatch
    # The new fields are really recorded for the night, and only there.
    assert len(recording._dispatch_path) > 0
    assert all(
        v[:2] == ("fallback", "no_quarter") for v in recording._dispatch_path.values()
    )
    assert legacy._dispatch_path == {}
