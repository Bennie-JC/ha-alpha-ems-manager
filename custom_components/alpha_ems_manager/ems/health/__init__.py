"""Health check engine (pure): result model, registry and runner."""

from __future__ import annotations

from .engine import Registry, register, run_checks
from .types import (
    CHECK_FAILED_FIX_KEY,
    CHECK_FAILED_ID,
    GROUPS,
    SEVERITIES,
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SEVERITY_WARNING,
    Check,
    CheckResult,
    HealthInputs,
)

__all__ = [
    "CHECK_FAILED_FIX_KEY",
    "CHECK_FAILED_ID",
    "GROUPS",
    "SEVERITIES",
    "SEVERITY_OK",
    "SEVERITY_PROBLEM",
    "SEVERITY_WARNING",
    "Check",
    "CheckResult",
    "HealthInputs",
    "Registry",
    "register",
    "run_checks",
]
