"""The solver health check is fed from the last planner outcome."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.health import (
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SEVERITY_WARNING,
    HealthInputs,
)
from custom_components.alpha_ems_manager.ems.health.checks_system import (
    SOLVE_KEY,
    SolverCheck,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from custom_components.alpha_ems_manager.ems_runtime import health_collect
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    build_registry,
    solve_snapshot,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_shadow_runner import _coordinator, _view

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _coord(status="ok", solve_ms=500.0, age_s=60.0, fallback=False, solved=True):
    shadow = ShadowRunner()
    if status is not None:
        shadow.last_outcome = PlannerOutcome(
            None, status, solve_ms, "quarter", None, fallback
        )
    if solved:
        shadow.last_solved_at = NOW - timedelta(seconds=age_s)
    return SimpleNamespace(ems_shadow=shadow)


def _run(coord):
    snap = solve_snapshot(coord, NOW)
    values = {} if snap is None else {SOLVE_KEY: snap}
    return SolverCheck().run(HealthInputs(now=NOW, values=values))


def test_fresh_ok_outcome_is_ok() -> None:
    (r,) = _run(_coord())
    assert (r.severity, r.fix_key) == (SEVERITY_OK, "health.solve_ok")


def test_old_outcome_is_stale() -> None:
    (r,) = _run(_coord(age_s=1801))
    assert (r.severity, r.fix_key) == (SEVERITY_PROBLEM, "health.solve_stale")


def test_slow_solve_is_a_problem() -> None:
    (r,) = _run(_coord(solve_ms=60001))
    assert (r.severity, r.fix_key) == (SEVERITY_PROBLEM, "health.solve_slow")


def test_horizon_fallback_warns() -> None:
    (r,) = _run(_coord(fallback=True))
    assert (r.severity, r.fix_key) == (SEVERITY_WARNING, "health.solve_fallback")
    assert r.params["reason"] == "horizon_fallback"


def test_failed_status_warns_with_the_status() -> None:
    (r,) = _run(_coord(status="timeout"))
    assert r.severity == SEVERITY_WARNING
    assert r.params["reason"] == "timeout"


@pytest.mark.parametrize("status", ["idle", "no_solver"])
def test_idle_and_no_solver_report_nothing(status) -> None:
    coord = _coord(status=status, age_s=99999)
    assert solve_snapshot(coord, NOW) is None
    assert _run(coord) == []


def test_missing_outcome_timestamp_or_shadow_report_nothing() -> None:
    assert solve_snapshot(_coord(status=None), NOW) is None
    assert solve_snapshot(_coord(solved=False), NOW) is None
    assert solve_snapshot(SimpleNamespace(), NOW) is None


def test_solver_check_is_registered() -> None:
    assert any(
        isinstance(c, SolverCheck)
        for checks in build_registry().values()
        for c in checks
    )


def test_collect_feeds_the_key(monkeypatch) -> None:
    coord = _coord()
    monkeypatch.setattr(health_collect, "_sensor_snapshots", lambda c: ())
    monkeypatch.setattr(health_collect.dt_util, "utcnow", lambda: NOW)
    coord.config = None
    coord.control_report = None
    assert SOLVE_KEY in health_collect.collect_inputs(coord).values
    coord.ems_shadow.last_solved_at = None
    assert SOLVE_KEY not in health_collect.collect_inputs(coord).values


@pytest.fixture
def stamps(monkeypatch):
    """Successive fake ``utcnow`` values, so each stamp is distinguishable."""
    ticks = iter(NOW + timedelta(seconds=n) for n in range(1, 100))
    monkeypatch.setattr(ems_runner.dt_util, "utcnow", lambda: next(ticks))


@pytest.mark.usefixtures("confirmed_tariffs", "stamps")
def test_idle_step_keeps_last_solved_at_and_suspension_resets_it() -> None:
    coord = _coordinator()
    shadow = coord.ems_shadow
    local = datetime(2027, 1, 5, 10, 7, tzinfo=ZoneInfo("Europe/Amsterdam"))
    out = asyncio.run(shadow.async_run(coord, local, _view()))
    assert out is not None and out.status == "ok"
    first = shadow.last_solved_at
    assert first is not None
    out = asyncio.run(shadow.async_run(coord, local + timedelta(seconds=5), _view()))
    assert out is not None and out.status == "idle"
    assert shadow.last_solved_at == first
    # Leaving an outage discards the plan and the timestamp with it.
    shadow.suspended = True
    shadow.sync_suspension(SimpleNamespace(ems_live=None))
    assert shadow.last_outcome is None and shadow.last_solved_at is None
