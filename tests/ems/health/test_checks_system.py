"""System health checks: writers, catalogue, solver, safety provisions."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.execution.ownership import Decision
from custom_components.alpha_ems_manager.ems.health import HealthInputs
from custom_components.alpha_ems_manager.ems.health.checks_system import (
    SafetyProvisionsCheck,
    SafetySnapshot,
    SolverCheck,
    SolveSnapshot,
    TariffCatalogueCheck,
    WriterConflictsCheck,
    conflicts_from_decisions,
)
from custom_components.alpha_ems_manager.ems.health.types import (
    SOLVE_MAX_AGE_S,
    SOLVE_MAX_DURATION_S,
)


def _run(check, **values):
    return check.run(HealthInputs(values=values))


def test_writer_conflicts_from_ownership_decisions():
    decisions = {"ev": Decision.YIELD, "battery": Decision.WRITE}
    conflicts = conflicts_from_decisions(decisions)
    assert conflicts == ("ev",)
    (r,) = _run(WriterConflictsCheck(), writer_conflicts=conflicts)
    assert (r.severity, r.params) == ("problem", {"entity": "ev"})
    assert _run(WriterConflictsCheck(), writer_conflicts=())[0].severity == "ok"
    assert _run(WriterConflictsCheck()) == []


def test_catalogue_confirmed_and_unconfirmed_terms():
    assert (
        _run(TariffCatalogueCheck(), uncertain_terms=(), registry_reason=None)[
            0
        ].severity
        == "ok"
    )
    (r,) = _run(TariffCatalogueCheck(), uncertain_terms=("b", "a"))
    assert (r.severity, r.params["terms"]) == ("problem", "a, b")


def test_catalogue_problem_reasons():
    for reason in ("override_unreadable", "override_invalid", "not_loaded"):
        (r,) = _run(TariffCatalogueCheck(), uncertain_terms=(), registry_reason=reason)
        assert (r.severity, r.params["reason"]) == ("problem", reason)
    # a missing override just means the bundled registry is in use
    ok = _run(
        TariffCatalogueCheck(), uncertain_terms=(), registry_reason="override_missing"
    )
    assert ok[0].severity == "ok"


def test_solver_stale_slow_and_fallback():
    c = SolverCheck()
    assert _run(c, solve=SolveSnapshot(60, 5.0, "lp_ok"))[0].severity == "ok"
    assert _run(c, solve=SolveSnapshot(None))[0].fix_key == "health.solve_stale"
    assert _run(c, solve=SolveSnapshot(SOLVE_MAX_AGE_S + 1))[0].severity == "problem"
    assert (
        _run(c, solve=SolveSnapshot(SOLVE_MAX_AGE_S, SOLVE_MAX_DURATION_S))[0].severity
        == "ok"
    )
    slow = _run(c, solve=SolveSnapshot(1, SOLVE_MAX_DURATION_S + 1))
    assert slow[0].fix_key == "health.solve_slow"
    (fb,) = _run(c, solve=SolveSnapshot(1, 1.0, "lp_timeout"))
    assert (fb.severity, fb.params["reason"]) == ("warning", "lp_timeout")
    assert _run(c, solve=SolveSnapshot(1, 1.0, "steering_own"))[0].severity == "ok"
    assert _run(c) == []


def test_safety_provisions_each_reported():
    c = SafetyProvisionsCheck()
    assert _run(c, safety=SafetySnapshot(True, True, True, True))[0].severity == "ok"
    out = _run(c, safety=SafetySnapshot(False, True, False, True))
    assert [r.params["provision"] for r in out] == ["write_gates", "outage_detection"]
