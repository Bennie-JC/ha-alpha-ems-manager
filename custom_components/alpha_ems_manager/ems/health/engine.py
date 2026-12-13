"""Registry and runner of the health checks (pure)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .types import (
    CHECK_FAILED_FIX_KEY,
    CHECK_FAILED_ID,
    SEVERITY_PROBLEM,
    Check,
    CheckResult,
    HealthInputs,
)

#: Checks keyed by group id.
Registry = Mapping[str, Sequence[Check]]


def register(registry: dict[str, list[Check]], check: Check) -> None:
    """Add ``check`` to ``registry`` under its group."""
    registry.setdefault(check.group, []).append(check)


def run_checks(inputs: HealthInputs, registry: Registry) -> list[CheckResult]:
    """Run every registered check; sorted by group, then check id.

    A check that raises is reported as a ``check_failed`` problem result and
    never propagates; the other checks still run.
    """
    results: list[CheckResult] = []
    for group, checks in registry.items():
        for check in checks:
            try:
                results.extend(check.run(inputs))
            except Exception:  # isolate any check crash
                results.append(
                    CheckResult(
                        check_id=CHECK_FAILED_ID,
                        group=group,
                        severity=SEVERITY_PROBLEM,
                        fix_key=CHECK_FAILED_FIX_KEY,
                        params={"check": check.check_id},
                    )
                )
    return sorted(
        results,
        key=lambda r: (r.group, r.check_id, str(sorted(r.params.items(), key=str))),
    )
