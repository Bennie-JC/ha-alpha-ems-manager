"""Result model, inputs and check protocol of the health engine (pure)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

SEVERITY_OK = "ok"
SEVERITY_WARNING = "warning"
SEVERITY_PROBLEM = "problem"
SEVERITIES = (SEVERITY_OK, SEVERITY_WARNING, SEVERITY_PROBLEM)

#: Check groups. Later health issues add their group ids here.
GROUPS: tuple[str, ...] = ()

#: Reported when a check raises instead of returning results.
CHECK_FAILED_ID = "check_failed"
CHECK_FAILED_FIX_KEY = "health.check_failed"


@dataclass(frozen=True)
class CheckResult:
    """One outcome of a check.

    ``fix_key`` is a translation key for the plain-language advice; ``params``
    fill its placeholders. Never put raw error text or codes in either.
    """

    check_id: str
    group: str
    severity: str
    fix_key: str
    params: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class HealthInputs:
    """Plain values the checks read; no Home Assistant objects."""

    now: datetime | None = None
    values: Mapping[str, object] = field(default_factory=dict)


class Check(Protocol):
    """A health check: identified by ``check_id`` within a ``group``."""

    check_id: str
    group: str

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        """Return the results for these inputs."""
        ...
