"""System health checks (pure): writer conflicts, tariff catalogue, solver, safety.

Inputs are plain summaries read from ``HealthInputs.values``; the Home Assistant
layer fills them from the existing detectors (``execution.ownership.decide``,
``execution.external_writes.ExternalWriteTracker``, ``ev.conflict``). Nothing
here detects a conflict itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..execution.ownership import Decision
from ..planner.fallback import FallbackReason
from .types import (
    CATALOGUE_PROBLEM_REASONS,
    GROUP_SYSTEM,
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SEVERITY_WARNING,
    SOLVE_MAX_AGE_S,
    SOLVE_MAX_DURATION_S,
    CheckResult,
    HealthInputs,
)

CONFLICTS_KEY = "writer_conflicts"
UNCERTAIN_TERMS_KEY = "uncertain_terms"
REGISTRY_REASON_KEY = "registry_reason"
SOLVE_KEY = "solve"
SAFETY_KEY = "safety"

#: Fallback reasons that are normal operation, not a fallback.
_NOT_A_FALLBACK = frozenset({FallbackReason.LP_OK, FallbackReason.STEERING_OWN})


def conflicts_from_decisions(decisions: Mapping[str, Decision]) -> tuple[str, ...]:
    """Entities (keyed by role) where ``ownership.decide`` says YIELD."""
    return tuple(sorted(k for k, d in decisions.items() if d is Decision.YIELD))


@dataclass(frozen=True)
class SolveSnapshot:
    """Last optimizer run; ``age_s``/``duration_s`` None when it never ran."""

    age_s: float | None
    duration_s: float | None = None
    fallback_reason: str | None = None


@dataclass(frozen=True)
class SafetySnapshot:
    """Whether each safety provision is available."""

    write_gates: bool
    protected_entities: bool
    outage_detection: bool
    reserve: bool


def _result(
    check_id: str, severity: str, fix_key: str, **params: object
) -> CheckResult:
    return CheckResult(check_id, GROUP_SYSTEM, severity, fix_key, params)


class WriterConflictsCheck:
    """No foreign automation writes the entities the EMS controls."""

    check_id = "writer_conflicts"
    group = GROUP_SYSTEM

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        conflicts = inputs.values.get(CONFLICTS_KEY)
        if conflicts is None:
            return []
        out = [
            _result(self.check_id, SEVERITY_PROBLEM, "health.writer_conflict", entity=e)
            for e in sorted(conflicts)  # type: ignore[arg-type]
        ]
        return out or [_result(self.check_id, SEVERITY_OK, "health.writers_ok")]


class TariffCatalogueCheck:
    """The catalogue loaded and the supplier terms in use are confirmed."""

    check_id = "tariff_catalogue"
    group = GROUP_SYSTEM

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        if UNCERTAIN_TERMS_KEY not in inputs.values:
            return []
        reason = inputs.values.get(REGISTRY_REASON_KEY)
        out: list[CheckResult] = []
        if reason in CATALOGUE_PROBLEM_REASONS:
            out.append(
                _result(
                    self.check_id,
                    SEVERITY_PROBLEM,
                    "health.catalogue_unusable",
                    reason=reason,
                )
            )
        terms = tuple(inputs.values[UNCERTAIN_TERMS_KEY])  # type: ignore[arg-type]
        if terms:
            out.append(
                _result(
                    self.check_id,
                    SEVERITY_PROBLEM,
                    "health.terms_unconfirmed",
                    terms=", ".join(sorted(terms)),
                )
            )
        return out or [_result(self.check_id, SEVERITY_OK, "health.catalogue_ok")]


class SolverCheck:
    """The optimizer solved recently, in time, and did not fall back."""

    check_id = "solver"
    group = GROUP_SYSTEM

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        solve = inputs.values.get(SOLVE_KEY)
        if not isinstance(solve, SolveSnapshot):
            return []
        if solve.age_s is None or solve.age_s > SOLVE_MAX_AGE_S:
            return [_result(self.check_id, SEVERITY_PROBLEM, "health.solve_stale")]
        out: list[CheckResult] = []
        if solve.duration_s is not None and solve.duration_s > SOLVE_MAX_DURATION_S:
            out.append(
                _result(
                    self.check_id,
                    SEVERITY_PROBLEM,
                    "health.solve_slow",
                    duration_s=round(solve.duration_s, 1),
                )
            )
        if solve.fallback_reason and solve.fallback_reason not in _NOT_A_FALLBACK:
            out.append(
                _result(
                    self.check_id,
                    SEVERITY_WARNING,
                    "health.solve_fallback",
                    reason=solve.fallback_reason,
                )
            )
        return out or [_result(self.check_id, SEVERITY_OK, "health.solve_ok")]


class SafetyProvisionsCheck:
    """Write gates, protected entities, outage detection and reserve exist."""

    check_id = "safety_provisions"
    group = GROUP_SYSTEM

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        safety = inputs.values.get(SAFETY_KEY)
        if not isinstance(safety, SafetySnapshot):
            return []
        out = [
            _result(
                self.check_id, SEVERITY_PROBLEM, "health.safety_missing", provision=name
            )
            for name in (
                "write_gates",
                "protected_entities",
                "outage_detection",
                "reserve",
            )
            if not getattr(safety, name)
        ]
        return out or [_result(self.check_id, SEVERITY_OK, "health.safety_ok")]


CHECKS = (
    WriterConflictsCheck(),
    TariffCatalogueCheck(),
    SolverCheck(),
    SafetyProvisionsCheck(),
)
