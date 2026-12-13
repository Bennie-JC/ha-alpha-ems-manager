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

#: Check groups.
GROUP_INPUTS = "inputs"
GROUP_SYSTEM = "system"
GROUPS: tuple[str, ...] = (GROUP_INPUTS, GROUP_SYSTEM)

#: Input checks: a sensor not updated for longer than this is stale.
STALENESS_LIMIT_S = 900
#: Power sensors may sit at a constant value (0 at night) and not change; they
#: are stale only when not even reported for this long.
STALENESS_POWER_LIMIT_S = 86400
#: Sign check: samples needed in the window, magnitude below which a sample is
#: noise, and the share of significant samples that must point the wrong way.
SIGN_MIN_SAMPLES = 5
SIGN_NOISE_W = 50.0
SIGN_MISMATCH_SHARE = 0.8
#: Balance check: largest accepted per-quarter deviation, in kWh.
BALANCE_TOLERANCE_KWH = 0.05

#: System checks: the last solve counts as recent within this age, and as in
#: time when it took no longer than the duration limit.
SOLVE_MAX_AGE_S = 1800
SOLVE_MAX_DURATION_S = 60.0
#: ``RegistryState.reason`` codes that make the tariff catalogue a problem.
CATALOGUE_PROBLEM_REASONS = ("override_unreadable", "override_invalid", "not_loaded")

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
