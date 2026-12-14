"""Post-restart dashboard check: every dashboard entity exists and has a value.

Reuses ``scripts/verify_dashboard_entities.py`` (``classify``, ``build_result``)
on the states export taken after the restart. Only the class counts reach the
restart-cycle result: no entity id, no sensor key and no state value.
"""

from __future__ import annotations

import importlib
from typing import Any

from scripts.dashboard_e2e import token
from scripts.restart_cycle.result import RestartResult

CHECK_NAME = "dashboard_entities"
DEFAULT_PROFILE = "full"
DEFAULT_PREFIX = "alpha_ems_"


def fetch_states(base_url: str, access: str) -> list[dict[str, Any]]:
    """The states export of the running Home Assistant (``/api/states``)."""
    return token.api_get(base_url, access, "/api/states")


def check_dashboard(
    result: RestartResult,
    states: list[dict[str, Any]],
    profile: str = DEFAULT_PROFILE,
    prefix: str = DEFAULT_PREFIX,
) -> None:
    """Add the ``dashboard_entities`` check; the detail holds counts only."""
    vde = importlib.import_module("scripts.verify_dashboard_entities")
    keys, unmapped = vde.dashboard_entities(vde.build_profile(profile))
    outcome = vde.build_result(vde.classify(keys, states, prefix), unmapped)
    counts = ", ".join(f"{name}={n}" for name, n in outcome["counts"].items())
    result.add(CHECK_NAME, bool(outcome["passed"]), counts)
